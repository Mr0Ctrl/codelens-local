"""In-memory NetworkX MultiDiGraph builder from parsed AST files."""

from __future__ import annotations

from pathlib import Path

import networkx as nx

from codelens.ast_models import ImportRef, ParsedFile, Symbol


def _symbol_node_id(sym: Symbol) -> str:
    """Build a deterministic, collision-free node ID for a symbol."""
    qual = f"{sym.parent}::{sym.name}" if sym.parent else sym.name
    return f"sym:{sym.file_path}:{qual}:{sym.start_line}"


def _file_node_id(file_path: str) -> str:
    """Build a deterministic node ID for a source file."""
    return f"file:{file_path}"


def _resolve_include_target(target: str, known_files: set[str]) -> str:
    """Resolve an #include path to a known repository file if possible."""
    normalized = target.lstrip("./")
    if normalized in known_files:
        return _file_node_id(normalized)

    suffix = f"/{normalized}"
    matches = sorted(path for path in known_files if path.endswith(suffix))
    if matches:
        return _file_node_id(matches[0])

    return f"ext:header:{target}"


def _match_module_path(rel_mod: str, known_files: set[str]) -> str | None:
    """Match a slash-separated module path against known `.py` or `__init__.py` files."""
    if not rel_mod:
        return None
    candidates = (f"{rel_mod}.py", f"{rel_mod}/__init__.py")
    for candidate in candidates:
        if candidate in known_files:
            return _file_node_id(candidate)
        suffix = f"/{candidate}"
        matches = sorted(path for path in known_files if path.endswith(suffix))
        if matches:
            return _file_node_id(matches[0])
    return None


def _resolve_import_targets(imp: ImportRef, known_files: set[str]) -> list[str]:
    """Resolve a Python ImportRef (including relative and __init__.py re-exports)."""
    target = imp.target
    if target.startswith("."):
        dots = len(target) - len(target.lstrip("."))
        remainder = target[dots:].replace(".", "/")

        base_dir = Path(imp.file_path).parent
        for _ in range(dots - 1):
            base_dir = base_dir.parent

        base_prefix = "" if str(base_dir) == "." else base_dir.as_posix()
        rel_mod = f"{base_prefix}/{remainder}".strip("/") if remainder else base_prefix

        resolved: list[str] = []
        for name in imp.names:
            sub_mod = f"{rel_mod}/{name.replace('.', '/')}".strip("/")
            hit = _match_module_path(sub_mod, known_files)
            if hit:
                resolved.append(hit)

        if resolved:
            return list(dict.fromkeys(resolved))

        if rel_mod:
            hit = _match_module_path(rel_mod, known_files)
            if hit:
                return [hit]
        return [f"ext:module:{target}"]

    rel_mod = target.replace(".", "/")
    resolved = []
    for name in imp.names:
        sub_mod = f"{rel_mod}/{name.replace('.', '/')}"
        hit = _match_module_path(sub_mod, known_files)
        if hit:
            resolved.append(hit)

    if resolved and len(resolved) == len(imp.names):
        return list(dict.fromkeys(resolved))

    base_hit = _match_module_path(rel_mod, known_files)
    if base_hit:
        resolved.append(base_hit)

    if resolved:
        return list(dict.fromkeys(resolved))
    return [f"ext:module:{target}"]


def build_graph(parsed_files: list[ParsedFile]) -> nx.MultiDiGraph:
    """Construct an in-memory NetworkX MultiDiGraph from parsed AST files."""
    graph = nx.MultiDiGraph()
    known_files = {pf.file_path for pf in parsed_files}

    type_nodes_by_name: dict[str, list[str]] = {}
    callable_by_exact: dict[tuple[str, str, int], str] = {}
    callable_by_loc: dict[tuple[str, int], str] = {}
    callable_by_name: dict[str, list[str]] = {}
    scope_nodes: dict[tuple[str, str], str] = {}

    for pf in parsed_files:
        f_id = _file_node_id(pf.file_path)
        graph.add_node(
            f_id,
            kind="file",
            name=pf.file_path,
            language=pf.language,
            file_path=pf.file_path,
            start_line=1,
            end_line=None,
            start_byte=None,
            end_byte=None,
            parent=None,
            parameters=[],
            return_type=None,
            bases=[],
        )

        for sym in pf.symbols:
            s_id = _symbol_node_id(sym)
            graph.add_node(
                s_id,
                kind=sym.kind,
                name=sym.name,
                language=pf.language,
                file_path=sym.file_path,
                start_line=sym.start_line,
                end_line=sym.end_line,
                start_byte=sym.start_byte,
                end_byte=sym.end_byte,
                parent=sym.parent,
                parameters=list(sym.parameters),
                return_type=sym.return_type,
                bases=list(sym.bases),
            )
            qual = f"{sym.parent}::{sym.name}" if sym.parent else sym.name
            scope_nodes[(pf.file_path, qual)] = s_id
            if sym.kind in ("class", "struct"):
                type_nodes_by_name.setdefault(sym.name, []).append(s_id)
                type_nodes_by_name.setdefault(qual, []).append(s_id)
            if sym.kind in ("function", "method"):
                callable_by_exact[(pf.file_path, qual, sym.start_line)] = s_id
                callable_by_loc[(pf.file_path, sym.start_line)] = s_id
                callable_by_name.setdefault(sym.name, []).append(s_id)
                callable_by_name.setdefault(qual, []).append(s_id)

    for pf in parsed_files:
        f_id = _file_node_id(pf.file_path)

        for sym in pf.symbols:
            s_id = _symbol_node_id(sym)
            parent_id = (
                scope_nodes.get((pf.file_path, sym.parent))
                if sym.parent
                else None
            )
            container_id = parent_id or f_id
            graph.add_edge(
                container_id,
                s_id,
                kind="CONTAINS",
                file_path=pf.file_path,
                line=sym.start_line,
            )

            for base in sym.bases:
                base_clean = base.split("<", 1)[0].strip()
                targets = type_nodes_by_name.get(base_clean)
                if targets:
                    dst_id = targets[0]
                else:
                    dst_id = f"ext:type:{base_clean}"
                    if dst_id not in graph:
                        graph.add_node(
                            dst_id,
                            kind="external_type",
                            name=base_clean,
                            language=pf.language,
                            file_path=None,
                            start_line=None,
                            end_line=None,
                            start_byte=None,
                            end_byte=None,
                            parent=None,
                            parameters=[],
                            return_type=None,
                            bases=[],
                        )
                graph.add_edge(
                    s_id,
                    dst_id,
                    kind="INHERITS",
                    file_path=pf.file_path,
                    line=sym.start_line,
                )

        for imp in pf.imports:
            if imp.kind == "include":
                edge_kind = "INCLUDES"
                dst_ids = [_resolve_include_target(imp.target, known_files)]
                ext_kind = "external_header"
            else:
                edge_kind = "IMPORTS"
                dst_ids = _resolve_import_targets(imp, known_files)
                ext_kind = "external_module"

            for dst_id in dst_ids:
                if dst_id == f_id:
                    continue
                if dst_id not in graph:
                    graph.add_node(
                        dst_id,
                        kind=ext_kind,
                        name=imp.target,
                        language=pf.language,
                        file_path=None,
                        start_line=None,
                        end_line=None,
                        start_byte=None,
                        end_byte=None,
                        parent=None,
                        parameters=[],
                        return_type=None,
                        bases=[],
                    )
                graph.add_edge(
                    f_id,
                    dst_id,
                    kind=edge_kind,
                    file_path=imp.file_path,
                    line=imp.line,
                )

        imported_files = {
            graph.nodes[dst].get("file_path")
            for _, dst, attrs in graph.out_edges(f_id, data=True)
            if attrs.get("kind") in ("IMPORTS", "INCLUDES")
            and graph.nodes[dst].get("kind") == "file"
        }

        for call in pf.calls:
            caller_id = callable_by_exact.get(
                (call.file_path, call.caller_name, call.caller_line)
            )
            if caller_id is None:
                continue

            dst_id = None
            if call.callee_file is not None and call.callee_line is not None:
                dst_id = callable_by_loc.get((call.callee_file, call.callee_line))

            if dst_id is None:
                callee_simple = (
                    call.callee_name.rsplit(".", 1)[-1]
                    .rsplit("->", 1)[-1]
                    .rsplit("::", 1)[-1]
                )
                candidates = callable_by_name.get(call.callee_name) or callable_by_name.get(
                    callee_simple
                )
                if candidates:
                    unique_candidates = list(dict.fromkeys(candidates))
                    if len(unique_candidates) == 1:
                        dst_id = unique_candidates[0]
                    else:
                        same_file = [
                            cid
                            for cid in unique_candidates
                            if graph.nodes[cid].get("file_path") == pf.file_path
                        ]
                        if len(same_file) == 1:
                            dst_id = same_file[0]
                        elif not same_file:
                            from_imported = [
                                cid
                                for cid in unique_candidates
                                if graph.nodes[cid].get("file_path") in imported_files
                            ]
                            dst_id = (
                                from_imported[0]
                                if len(from_imported) == 1
                                else f"ext:func:{call.callee_name}"
                            )
                        else:
                            dst_id = f"ext:func:{call.callee_name}"
                else:
                    dst_id = f"ext:func:{call.callee_name}"

            if dst_id not in graph:
                graph.add_node(
                    dst_id,
                    kind="external_function",
                    name=call.callee_name,
                    language=pf.language,
                    file_path=None,
                    start_line=None,
                    end_line=None,
                    start_byte=None,
                    end_byte=None,
                    parent=None,
                    parameters=[],
                    return_type=None,
                    bases=[],
                )

            graph.add_edge(
                caller_id,
                dst_id,
                kind="CALLS",
                file_path=call.file_path,
                line=call.line,
            )

    return graph
