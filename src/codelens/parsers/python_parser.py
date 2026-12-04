"""Tree-Sitter AST extractor for Python source files."""

from __future__ import annotations

from pathlib import Path

import tree_sitter
import tree_sitter_python

from codelens.ast_models import (
    CallRef,
    FlowEdge,
    FunctionFlow,
    ImportRef,
    ParsedFile,
    Symbol,
)
from codelens.parsers._cfg import CFGBuilder, END_NODE, START_NODE

_PY_LANGUAGE = tree_sitter.Language(tree_sitter_python.language())


def _node_text(node: tree_sitter.Node, source: bytes) -> str:
    """Decode the exact source slice for a Tree-Sitter node."""
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _compact_label(text: str, max_len: int = 60) -> str:
    """Collapse whitespace and bound label length for readable flow steps."""
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 3] + "..."


def _extract_parameters(func_node: tree_sitter.Node, source: bytes) -> list[str]:
    """Extract parameter strings from a Python function_definition node."""
    params_node = func_node.child_by_field_name("parameters")
    if params_node is None:
        return []

    params: list[str] = []
    for child in params_node.children:
        if child.type in ("(", ")", ","):
            continue
        params.append(_node_text(child, source))
    return params


def _extract_bases(class_node: tree_sitter.Node, source: bytes) -> list[str]:
    """Extract base class expressions from a Python class_definition node."""
    superclasses_node = class_node.child_by_field_name("superclasses")
    if superclasses_node is None:
        return []

    bases: list[str] = []
    for child in superclasses_node.children:
        if child.type in ("(", ")", ","):
            continue
        bases.append(_node_text(child, source))
    return bases


def _extract_imports(
    node: tree_sitter.Node,
    source: bytes,
    file_path: str,
    imports: list[ImportRef],
) -> None:
    """Extract Python import and import-from references."""
    line = node.start_point.row + 1
    if node.type == "import_statement":
        for child in node.children:
            if child.type == "dotted_name":
                imports.append(
                    ImportRef(
                        target=_node_text(child, source),
                        kind="import",
                        file_path=file_path,
                        line=line,
                    )
                )
            elif child.type == "aliased_import":
                name_node = child.child_by_field_name("name")
                if name_node is not None:
                    imports.append(
                        ImportRef(
                            target=_node_text(name_node, source),
                            kind="import",
                            file_path=file_path,
                            line=line,
                        )
                    )
    elif node.type == "import_from_statement":
        module_node = node.child_by_field_name("module_name")
        if module_node is not None:
            target = _node_text(module_node, source)
        else:
            dots = [
                _node_text(c, source)
                for c in node.children
                if c.type == "relative_import"
            ]
            target = dots[0] if dots else "."

        # Collect imported item names appearing after the `import` keyword
        imported_names: list[str] = []
        seen_import_kw = False
        for child in node.children:
            if child.type == "import":
                seen_import_kw = True
                continue
            if not seen_import_kw:
                continue
            if child.type == "dotted_name":
                imported_names.append(_node_text(child, source))
            elif child.type == "aliased_import":
                name_node = child.child_by_field_name("name")
                if name_node is not None:
                    imported_names.append(_node_text(name_node, source))

        imports.append(
            ImportRef(
                target=target,
                kind="from_import",
                file_path=file_path,
                line=line,
                names=imported_names,
            )
        )


def _collect_calls(
    node: tree_sitter.Node,
    source: bytes,
    file_path: str,
    caller_name: str,
    caller_line: int,
    calls: list[CallRef],
    cfg: CFGBuilder,
    exits: list[tuple[int, str]],
    depth: int = 0,
) -> list[tuple[int, str]]:
    """Collect call expressions within a non-control-flow statement."""
    if node.type in ("function_definition", "class_definition", "decorated_definition"):
        return exits
    if node.type == "call":
        fn_node = node.child_by_field_name("function")
        if fn_node is not None:
            callee = _compact_label(_node_text(fn_node, source), max_len=80)
            line = node.start_point.row + 1
            calls.append(
                CallRef(
                    caller_name=caller_name,
                    caller_line=caller_line,
                    callee_name=callee,
                    file_path=file_path,
                    line=line,
                )
            )
            step_idx = cfg.add_step("call", f"call {callee}()", line, depth=depth)
            cfg.connect(exits, step_idx)
            exits = [(step_idx, "")]
    for child in node.children:
        exits = _collect_calls(
            child, source, file_path, caller_name, caller_line, calls, cfg, exits, depth=depth
        )
    return exits


def _extract_body_calls_and_flow(
    body_node: tree_sitter.Node,
    source: bytes,
    file_path: str,
    caller_name: str,
    caller_line: int,
    calls: list[CallRef],
) -> tuple[list[ControlFlowStep], list[FlowEdge]]:  # type: ignore[name-defined]
    """Walk a Python function body to extract calls and a structured CFG."""
    cfg = CFGBuilder()

    def walk_if(
        node: tree_sitter.Node, exits: list[tuple[int, str]], depth: int
    ) -> list[tuple[int, str]]:
        line = node.start_point.row + 1
        cond = node.child_by_field_name("condition")
        prefix = "elif" if node.type == "elif_clause" else "if"
        label = f"{prefix} {_compact_label(_node_text(cond, source))}" if cond else prefix
        branch_idx = cfg.add_step("branch", label, line, depth=depth)
        cfg.connect(exits, branch_idx)

        # Extract calls inside the condition expression itself (e.g. `if validate(item):`)
        if cond is not None:
            _collect_calls(
                cond, source, file_path, caller_name, caller_line, calls, CFGBuilder(), [], depth=depth
            )

        consequence = node.child_by_field_name("consequence")
        then_exits = (
            walk_node(consequence, [(branch_idx, "True")], depth + 1)
            if consequence is not None
            else [(branch_idx, "True")]
        )

        # Collect elif/else alternatives
        alt_nodes = [
            c
            for c in node.children
            if c.type in ("elif_clause", "else_clause")
        ]
        if not alt_nodes:
            return then_exits + [(branch_idx, "False")]

        false_exits: list[tuple[int, str]] = [(branch_idx, "False")]
        for alt in alt_nodes:
            if alt.type == "elif_clause":
                false_exits = walk_if(alt, false_exits, depth)
            else:
                alt_body = alt.child_by_field_name("body")
                if alt_body is not None:
                    false_exits = walk_node(alt_body, false_exits, depth + 1)
        return then_exits + false_exits

    def walk_node(
        node: tree_sitter.Node, exits: list[tuple[int, str]], depth: int
    ) -> list[tuple[int, str]]:
        if node.type in ("function_definition", "class_definition", "decorated_definition"):
            return exits

        line = node.start_point.row + 1
        if node.type == "block":
            cur = exits
            for child in node.children:
                cur = walk_node(child, cur, depth)
            return cur

        if node.type == "if_statement":
            return walk_if(node, exits, depth)

        if node.type in ("for_statement", "while_statement"):
            if node.type == "for_statement":
                left = node.child_by_field_name("left")
                right = node.child_by_field_name("right")
                if left and right:
                    label = _compact_label(
                        f"for {_node_text(left, source)} in {_node_text(right, source)}"
                    )
                else:
                    label = "for"
            else:
                cond = node.child_by_field_name("condition")
                label = f"while {_compact_label(_node_text(cond, source))}" if cond else "while"

            loop_idx = cfg.add_step("loop", label, line, depth=depth)
            cfg.connect(exits, loop_idx)
            body = node.child_by_field_name("body")
            if body is not None:
                body_exits = walk_node(body, [(loop_idx, "loop")], depth + 1)
                cfg.connect(body_exits, loop_idx)
            return [(loop_idx, "exit")]

        if node.type == "try_statement":
            try_idx = cfg.add_step("try", "try", line, depth=depth)
            cfg.connect(exits, try_idx)
            cur = [(try_idx, "")]
            body = node.child_by_field_name("body")
            if body is not None:
                cur = walk_node(body, cur, depth + 1)
            return cur

        if node.type == "return_statement":
            cur = _collect_calls(
                node, source, file_path, caller_name, caller_line, calls, cfg, exits, depth=depth
            )
            ret_idx = cfg.add_step("return", _compact_label(_node_text(node, source)), line, depth=depth)
            cfg.connect(cur, ret_idx)
            cfg.edges.append(FlowEdge(src=ret_idx, dst=END_NODE, label=""))
            return []

        return _collect_calls(
            node, source, file_path, caller_name, caller_line, calls, cfg, exits, depth=depth
        )

    final_exits = walk_node(body_node, [(START_NODE, "")], 0)
    cfg.finish(final_exits)
    return cfg.steps, cfg.edges


def _walk_block(
    node: tree_sitter.Node,
    source: bytes,
    file_path: str,
    symbols: list[Symbol],
    imports: list[ImportRef],
    calls: list[CallRef],
    flows: list[FunctionFlow],
    parent_class: str | None = None,
) -> None:
    """Recursively extract symbols, imports, calls, and control flow from a Python block."""
    for child in node.children:
        target = child
        span_node = child
        if child.type == "decorated_definition":
            definition = child.child_by_field_name("definition")
            if definition is None:
                continue
            target = definition

        if target.type == "function_definition":
            name_node = target.child_by_field_name("name")
            if name_node is None:
                continue
            name = _node_text(name_node, source)
            return_node = target.child_by_field_name("return_type")
            return_type = _node_text(return_node, source) if return_node else None
            kind = "method" if parent_class is not None else "function"
            start_line = span_node.start_point.row + 1
            qual_name = f"{parent_class}::{name}" if parent_class else name

            symbols.append(
                Symbol(
                    name=name,
                    kind=kind,
                    file_path=file_path,
                    start_line=start_line,
                    end_line=span_node.end_point.row + 1,
                    start_byte=span_node.start_byte,
                    end_byte=span_node.end_byte,
                    parameters=_extract_parameters(target, source),
                    return_type=return_type,
                    parent=parent_class,
                )
            )
            body = target.child_by_field_name("body")
            if body is not None:
                steps, edges = _extract_body_calls_and_flow(
                    body,
                    source,
                    file_path,
                    caller_name=qual_name,
                    caller_line=start_line,
                    calls=calls,
                )
                flows.append(
                    FunctionFlow(
                        symbol_name=qual_name,
                        file_path=file_path,
                        start_line=start_line,
                        steps=steps,
                        edges=edges,
                    )
                )
                _walk_block(
                    body,
                    source,
                    file_path,
                    symbols,
                    imports,
                    calls,
                    flows,
                    parent_class=None,
                )

        elif target.type == "class_definition":
            name_node = target.child_by_field_name("name")
            if name_node is None:
                continue
            class_name = _node_text(name_node, source)
            symbols.append(
                Symbol(
                    name=class_name,
                    kind="class",
                    file_path=file_path,
                    start_line=span_node.start_point.row + 1,
                    end_line=span_node.end_point.row + 1,
                    start_byte=span_node.start_byte,
                    end_byte=span_node.end_byte,
                    parent=parent_class,
                    bases=_extract_bases(target, source),
                )
            )
            body = target.child_by_field_name("body")
            if body is not None:
                _walk_block(
                    body,
                    source,
                    file_path,
                    symbols,
                    imports,
                    calls,
                    flows,
                    parent_class=class_name,
                )

        elif target.type in ("import_statement", "import_from_statement"):
            _extract_imports(target, source, file_path, imports)


def parse_python_source(source: bytes | str, file_path: str = "<memory>") -> ParsedFile:
    """Parse Python source code into symbols, imports, calls, and control flows."""
    raw = source.encode("utf-8") if isinstance(source, str) else source
    parser = tree_sitter.Parser(_PY_LANGUAGE)
    tree = parser.parse(raw)

    symbols: list[Symbol] = []
    imports: list[ImportRef] = []
    calls: list[CallRef] = []
    flows: list[FunctionFlow] = []
    _walk_block(tree.root_node, raw, file_path, symbols, imports, calls, flows)

    return ParsedFile(
        file_path=file_path,
        language="python",
        symbols=symbols,
        imports=imports,
        calls=calls,
        flows=flows,
    )


def parse_python_file(path: Path, display_path: str | None = None) -> ParsedFile:
    """Read and parse a Python file from disk."""
    raw = path.read_bytes()
    return parse_python_source(raw, file_path=display_path or path.as_posix())
