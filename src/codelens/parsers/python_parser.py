"""Tree-Sitter AST extractor for Python source files."""

from __future__ import annotations

from pathlib import Path

import tree_sitter
import tree_sitter_python

from codelens.ast_models import (
    CallRef,
    ControlFlowStep,
    FunctionFlow,
    ImportRef,
    ParsedFile,
    Symbol,
)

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
        imports.append(
            ImportRef(
                target=target,
                kind="from_import",
                file_path=file_path,
                line=line,
            )
        )


def _extract_body_calls_and_flow(
    body_node: tree_sitter.Node,
    source: bytes,
    file_path: str,
    caller_name: str,
    caller_line: int,
    calls: list[CallRef],
    steps: list[ControlFlowStep],
) -> None:
    """Walk a Python function body to extract calls and control-flow steps."""

    def visit(node: tree_sitter.Node) -> None:
        if node.type in ("function_definition", "class_definition", "decorated_definition"):
            return

        line = node.start_point.row + 1
        if node.type == "if_statement":
            cond = node.child_by_field_name("condition")
            label = f"if {_compact_label(_node_text(cond, source))}" if cond else "if"
            steps.append(ControlFlowStep(kind="branch", label=label, line=line))
        elif node.type == "elif_clause":
            cond = node.child_by_field_name("condition")
            label = f"elif {_compact_label(_node_text(cond, source))}" if cond else "elif"
            steps.append(ControlFlowStep(kind="branch", label=label, line=line))
        elif node.type == "else_clause":
            steps.append(ControlFlowStep(kind="branch", label="else", line=line))
        elif node.type == "for_statement":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left and right:
                label = f"for {_compact_label(_node_text(left, source))} in {_compact_label(_node_text(right, source))}"
            else:
                label = "for"
            steps.append(ControlFlowStep(kind="loop", label=_compact_label(label), line=line))
        elif node.type == "while_statement":
            cond = node.child_by_field_name("condition")
            label = f"while {_compact_label(_node_text(cond, source))}" if cond else "while"
            steps.append(ControlFlowStep(kind="loop", label=label, line=line))
        elif node.type == "try_statement":
            steps.append(ControlFlowStep(kind="try", label="try", line=line))
        elif node.type == "return_statement":
            steps.append(
                ControlFlowStep(
                    kind="return",
                    label=_compact_label(_node_text(node, source)),
                    line=line,
                )
            )
        elif node.type == "call":
            fn_node = node.child_by_field_name("function")
            if fn_node is not None:
                callee = _compact_label(_node_text(fn_node, source), max_len=80)
                calls.append(
                    CallRef(
                        caller_name=caller_name,
                        caller_line=caller_line,
                        callee_name=callee,
                        file_path=file_path,
                        line=line,
                    )
                )
                steps.append(
                    ControlFlowStep(
                        kind="call",
                        label=f"call {callee}()",
                        line=line,
                    )
                )

        for child in node.children:
            visit(child)

    for child in body_node.children:
        visit(child)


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
                steps: list[ControlFlowStep] = []
                _extract_body_calls_and_flow(
                    body,
                    source,
                    file_path,
                    caller_name=qual_name,
                    caller_line=start_line,
                    calls=calls,
                    steps=steps,
                )
                flows.append(
                    FunctionFlow(
                        symbol_name=qual_name,
                        file_path=file_path,
                        start_line=start_line,
                        steps=steps,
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
