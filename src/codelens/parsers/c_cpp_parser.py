"""Tree-Sitter AST extractor for C and C++ source/header files."""

from __future__ import annotations

from pathlib import Path

import tree_sitter
import tree_sitter_c
import tree_sitter_cpp

from codelens.ast_models import (
    CallRef,
    ControlFlowStep,
    FlowEdge,
    FunctionFlow,
    ImportRef,
    ParsedFile,
    Symbol,
)
from codelens.parsers._cfg import CFGBuilder, END_NODE, START_NODE

_C_LANGUAGE = tree_sitter.Language(tree_sitter_c.language())
_CPP_LANGUAGE = tree_sitter.Language(tree_sitter_cpp.language())


def _node_text(node: tree_sitter.Node, source: bytes) -> str:
    """Decode the exact source slice for a Tree-Sitter node."""
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _compact_label(text: str, max_len: int = 60) -> str:
    """Collapse whitespace and bound label length for readable flow steps."""
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 3] + "..."


def _find_descendant(node: tree_sitter.Node, node_type: str) -> tree_sitter.Node | None:
    """Find the first descendant node of a given type (breadth-first)."""
    queue = list(node.children)
    while queue:
        current = queue.pop(0)
        if current.type == node_type:
            return current
        queue.extend(current.children)
    return None


def _extract_parameters(func_decl: tree_sitter.Node, source: bytes) -> list[str]:
    """Extract parameter declarations from a function_declarator node."""
    param_list = func_decl.child_by_field_name("parameters")
    if param_list is None:
        param_list = _find_descendant(func_decl, "parameter_list")
    if param_list is None:
        return []

    params: list[str] = []
    for child in param_list.children:
        if child.type in ("(", ")", ","):
            continue
        text = _node_text(child, source).strip()
        if text:
            params.append(text)
    return params


def _extract_func_name_and_parent(
    func_decl: tree_sitter.Node,
    source: bytes,
    enclosing_parent: str | None,
) -> tuple[str | None, str | None]:
    """Extract function name and optional parent scope from a function_declarator."""
    declarator = func_decl.child_by_field_name("declarator")
    if declarator is None:
        return None, enclosing_parent

    if declarator.type == "qualified_identifier":
        scope_node = declarator.child_by_field_name("scope")
        name_node = declarator.child_by_field_name("name")
        name = _node_text(name_node, source) if name_node is not None else _node_text(declarator, source)
        scope = _node_text(scope_node, source) if scope_node is not None else None
        if scope and enclosing_parent:
            parent = f"{enclosing_parent}::{scope}"
        else:
            parent = scope or enclosing_parent
        return name, parent

    return _node_text(declarator, source), enclosing_parent


def _extract_return_type(
    decl_node: tree_sitter.Node,
    func_decl: tree_sitter.Node,
    source: bytes,
) -> str | None:
    """Extract the return type prefix from a function definition or declaration."""
    if func_decl.start_byte <= decl_node.start_byte:
        return None
    raw = source[decl_node.start_byte : func_decl.start_byte].decode(
        "utf-8", errors="replace"
    )
    ret = " ".join(raw.split())
    return ret or None


def _extract_bases(class_node: tree_sitter.Node, source: bytes) -> list[str]:
    """Extract base class names from a C++ class_specifier or struct_specifier."""
    base_clause = None
    for child in class_node.children:
        if child.type == "base_class_clause":
            base_clause = child
            break
    if base_clause is None:
        return []

    bases: list[str] = []
    for child in base_clause.children:
        if child.type in ("type_identifier", "qualified_identifier", "template_type"):
            bases.append(_node_text(child, source))
    return bases


def _extract_include(
    node: tree_sitter.Node,
    source: bytes,
    file_path: str,
    imports: list[ImportRef],
) -> None:
    """Extract an #include target from a preproc_include node."""
    path_node = node.child_by_field_name("path")
    if path_node is None:
        return
    raw = _node_text(path_node, source).strip()
    if len(raw) >= 2 and ((raw[0] == '"' and raw[-1] == '"') or (raw[0] == "<" and raw[-1] == ">")):
        target = raw[1:-1]
    else:
        target = raw
    imports.append(
        ImportRef(
            target=target,
            kind="include",
            file_path=file_path,
            line=node.start_point.row + 1,
        )
    )


def _qualify_parent(current_parent: str | None, name: str) -> str:
    """Join an enclosing namespace/class scope with a child scope name."""
    return f"{current_parent}::{name}" if current_parent else name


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
    """Collect call_expression nodes within a non-control-flow statement."""
    if node.type in ("function_definition", "class_specifier", "struct_specifier"):
        return exits
    if node.type == "call_expression":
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
) -> tuple[list[ControlFlowStep], list[FlowEdge]]:
    """Walk a C/C++ compound_statement to extract calls and a structured CFG."""
    cfg = CFGBuilder()

    def walk_node(
        node: tree_sitter.Node, exits: list[tuple[int, str]], depth: int
    ) -> list[tuple[int, str]]:
        if node.type in ("function_definition", "class_specifier", "struct_specifier"):
            return exits

        line = node.start_point.row + 1
        if node.type == "compound_statement":
            cur = exits
            for child in node.children:
                cur = walk_node(child, cur, depth)
            return cur

        if node.type == "if_statement":
            cond = node.child_by_field_name("condition")
            label = f"if {_compact_label(_node_text(cond, source))}" if cond else "if"
            branch_idx = cfg.add_step("branch", label, line, depth=depth)
            cfg.connect(exits, branch_idx)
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

            alternative = node.child_by_field_name("alternative")
            if alternative is None:
                return then_exits + [(branch_idx, "False")]
            # In tree-sitter-c/cpp, `else` wraps `else_clause` whose child is a statement or another if_statement.
            alt_stmt = (
                alternative.children[1]
                if alternative.type == "else_clause" and len(alternative.children) > 1
                else alternative
            )
            alt_depth = depth if alt_stmt.type == "if_statement" else depth + 1
            else_exits = walk_node(alt_stmt, [(branch_idx, "False")], alt_depth)
            return then_exits + else_exits

        if node.type == "switch_statement":
            cond = node.child_by_field_name("condition")
            label = f"switch {_compact_label(_node_text(cond, source))}" if cond else "switch"
            sw_idx = cfg.add_step("branch", label, line, depth=depth)
            cfg.connect(exits, sw_idx)
            body = node.child_by_field_name("body")
            if body is not None:
                return walk_node(body, [(sw_idx, "")], depth + 1)
            return [(sw_idx, "")]

        if node.type in ("for_statement", "for_range_loop", "while_statement", "do_statement"):
            if node.type in ("for_statement", "for_range_loop"):
                label = "for"
            else:
                cond = node.child_by_field_name("condition")
                prefix = "do-while" if node.type == "do_statement" else "while"
                label = f"{prefix} {_compact_label(_node_text(cond, source))}" if cond else prefix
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
            body = node.child_by_field_name("body")
            if body is not None:
                return walk_node(body, [(try_idx, "")], depth + 1)
            return [(try_idx, "")]

        if node.type == "return_statement":
            cur = _collect_calls(
                node, source, file_path, caller_name, caller_line, calls, cfg, exits, depth=depth
            )
            ret_idx = cfg.add_step(
                "return", _compact_label(_node_text(node, source).rstrip(";")), line, depth=depth
            )
            cfg.connect(cur, ret_idx)
            cfg.edges.append(FlowEdge(src=ret_idx, dst=END_NODE, label=""))
            return []

        return _collect_calls(
            node, source, file_path, caller_name, caller_line, calls, cfg, exits, depth=depth
        )

    final_exits = walk_node(body_node, [(START_NODE, "")], 0)
    cfg.finish(final_exits)
    return cfg.steps, cfg.edges


def _walk_nodes(
    node: tree_sitter.Node,
    source: bytes,
    file_path: str,
    symbols: list[Symbol],
    imports: list[ImportRef],
    calls: list[CallRef],
    flows: list[FunctionFlow],
    parent_scope: str | None = None,
    in_class_or_struct: bool = False,
) -> None:
    """Recursively extract C/C++ symbols, #includes, calls, and control flow."""
    for child in node.children:
        if child.type == "preproc_include":
            _extract_include(child, source, file_path, imports)
            continue

        if child.type == "namespace_definition":
            name_node = child.child_by_field_name("name")
            ns_name = _node_text(name_node, source) if name_node is not None else "<anonymous>"
            symbols.append(
                Symbol(
                    name=ns_name,
                    kind="namespace",
                    file_path=file_path,
                    start_line=child.start_point.row + 1,
                    end_line=child.end_point.row + 1,
                    start_byte=child.start_byte,
                    end_byte=child.end_byte,
                    parent=parent_scope,
                )
            )
            body = child.child_by_field_name("body")
            if body is not None:
                _walk_nodes(
                    body,
                    source,
                    file_path,
                    symbols,
                    imports,
                    calls,
                    flows,
                    parent_scope=_qualify_parent(parent_scope, ns_name),
                    in_class_or_struct=False,
                )
            continue

        if child.type in ("class_specifier", "struct_specifier"):
            name_node = child.child_by_field_name("name")
            body = child.child_by_field_name("body")
            if name_node is None or body is None:
                continue
            type_name = _node_text(name_node, source)
            kind = "class" if child.type == "class_specifier" else "struct"
            symbols.append(
                Symbol(
                    name=type_name,
                    kind=kind,
                    file_path=file_path,
                    start_line=child.start_point.row + 1,
                    end_line=child.end_point.row + 1,
                    start_byte=child.start_byte,
                    end_byte=child.end_byte,
                    parent=parent_scope,
                    bases=_extract_bases(child, source),
                )
            )
            _walk_nodes(
                body,
                source,
                file_path,
                symbols,
                imports,
                calls,
                flows,
                parent_scope=_qualify_parent(parent_scope, type_name),
                in_class_or_struct=True,
            )
            continue

        if child.type == "template_declaration":
            _walk_nodes(
                child,
                source,
                file_path,
                symbols,
                imports,
                calls,
                flows,
                parent_scope=parent_scope,
                in_class_or_struct=in_class_or_struct,
            )
            continue

        if child.type in ("function_definition", "declaration", "field_declaration"):
            func_decl = _find_descendant(child, "function_declarator")
            if func_decl is None:
                continue
            name, resolved_parent = _extract_func_name_and_parent(
                func_decl, source, parent_scope
            )
            if not name:
                continue
            is_method = in_class_or_struct or (
                resolved_parent is not None and resolved_parent != parent_scope
            )
            kind = "method" if is_method else "function"
            start_line = child.start_point.row + 1
            symbols.append(
                Symbol(
                    name=name,
                    kind=kind,
                    file_path=file_path,
                    start_line=start_line,
                    end_line=child.end_point.row + 1,
                    start_byte=child.start_byte,
                    end_byte=child.end_byte,
                    parameters=_extract_parameters(func_decl, source),
                    return_type=_extract_return_type(child, func_decl, source),
                    parent=resolved_parent,
                )
            )
            if child.type == "function_definition":
                body = child.child_by_field_name("body")
                if body is not None:
                    qual_name = f"{resolved_parent}::{name}" if resolved_parent else name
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


def parse_c_cpp_source(
    source: bytes | str,
    language: str = "cpp",
    file_path: str = "<memory>",
) -> ParsedFile:
    """Parse C or C++ source code into symbols, #includes, calls, and flows."""
    if language not in ("c", "cpp"):
        raise ValueError(f"Unsupported C/C++ language tag: {language!r}")

    raw = source.encode("utf-8") if isinstance(source, str) else source
    ts_lang = _C_LANGUAGE if language == "c" else _CPP_LANGUAGE
    parser = tree_sitter.Parser(ts_lang)
    tree = parser.parse(raw)

    symbols: list[Symbol] = []
    imports: list[ImportRef] = []
    calls: list[CallRef] = []
    flows: list[FunctionFlow] = []
    _walk_nodes(tree.root_node, raw, file_path, symbols, imports, calls, flows)

    return ParsedFile(
        file_path=file_path,
        language=language,
        symbols=symbols,
        imports=imports,
        calls=calls,
        flows=flows,
    )


def parse_c_cpp_file(
    path: Path,
    language: str = "cpp",
    display_path: str | None = None,
) -> ParsedFile:
    """Read and parse a C or C++ file from disk."""
    raw = path.read_bytes()
    return parse_c_cpp_source(
        raw,
        language=language,
        file_path=display_path or path.as_posix(),
    )
