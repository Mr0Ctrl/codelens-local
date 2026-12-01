"""Tree-Sitter AST extractor for Python source files."""

from __future__ import annotations

from pathlib import Path

import tree_sitter
import tree_sitter_python

from codelens.ast_models import ImportRef, ParsedFile, Symbol

_PY_LANGUAGE = tree_sitter.Language(tree_sitter_python.language())


def _node_text(node: tree_sitter.Node, source: bytes) -> str:
    """Decode the exact source slice for a Tree-Sitter node."""
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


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
            # Handle relative imports like `from . import foo`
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


def _walk_block(
    node: tree_sitter.Node,
    source: bytes,
    file_path: str,
    symbols: list[Symbol],
    imports: list[ImportRef],
    parent_class: str | None = None,
) -> None:
    """Recursively extract symbols and imports from a Python AST block."""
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

            symbols.append(
                Symbol(
                    name=name,
                    kind=kind,
                    file_path=file_path,
                    start_line=span_node.start_point.row + 1,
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
                _walk_block(body, source, file_path, symbols, imports, parent_class=None)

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
                    parent_class=class_name,
                )

        elif target.type in ("import_statement", "import_from_statement"):
            _extract_imports(target, source, file_path, imports)


def parse_python_source(source: bytes | str, file_path: str = "<memory>") -> ParsedFile:
    """Parse Python source code into symbols and import references."""
    raw = source.encode("utf-8") if isinstance(source, str) else source
    parser = tree_sitter.Parser(_PY_LANGUAGE)
    tree = parser.parse(raw)

    symbols: list[Symbol] = []
    imports: list[ImportRef] = []
    _walk_block(tree.root_node, raw, file_path, symbols, imports)

    return ParsedFile(
        file_path=file_path,
        language="python",
        symbols=symbols,
        imports=imports,
    )


def parse_python_file(path: Path, display_path: str | None = None) -> ParsedFile:
    """Read and parse a Python file from disk."""
    raw = path.read_bytes()
    return parse_python_source(raw, file_path=display_path or path.as_posix())
