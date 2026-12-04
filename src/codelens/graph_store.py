"""SQLite + NetworkX graph store for AST symbols and dependency edges."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import networkx as nx

from codelens.ast_models import ControlFlowStep, FlowEdge, FunctionFlow, ImportRef, ParsedFile, Symbol


@dataclass(frozen=True)
class GraphStats:
    """Summary counts for a persisted code graph."""

    db_path: Path
    file_count: int
    node_count: int
    edge_count: int
    edge_counts_by_kind: dict[str, int]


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
    if len(matches) == 1:
        return _file_node_id(matches[0])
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
        # Check `from . import submod` or `from .pkg import submod`
        for name in imp.names:
            sub_mod = f"{rel_mod}/{name.replace('.', '/')}".strip("/")
            hit = _match_module_path(sub_mod, known_files)
            if hit:
                resolved.append(hit)

        if resolved:
            return list(dict.fromkeys(resolved))

        # Otherwise resolve the module itself (e.g., `from .core import Engine` -> core.py)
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

    # Index class/struct symbols by name and qualified name for INHERITS resolution,
    # and callable symbols (function/method) for CALLS resolution.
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

        # CONTAINS edges (file -> top-level symbol, or parent scope -> child symbol)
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

            # INHERITS edges (class/struct -> base class/struct)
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

        # IMPORTS / INCLUDES edges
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

        # CALLS edges (caller function/method -> callee function/method or ext:func)
        for call in pf.calls:
            caller_id = callable_by_exact.get(
                (call.file_path, call.caller_name, call.caller_line)
            )
            if caller_id is None:
                continue

            dst_id: str | None = None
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
                    same_file = [
                        cid for cid in candidates if graph.nodes[cid].get("file_path") == pf.file_path
                    ]
                    dst_id = same_file[0] if same_file else candidates[0]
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


def _init_schema(conn: sqlite3.Connection) -> None:
    """Create SQLite tables for the code graph."""
    conn.executescript(
        """
        DROP TABLE IF EXISTS flows;
        DROP TABLE IF EXISTS edges;
        DROP TABLE IF EXISTS nodes;
        DROP TABLE IF EXISTS files;

        CREATE TABLE files (
            path TEXT PRIMARY KEY,
            language TEXT NOT NULL
        );

        CREATE TABLE nodes (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            language TEXT,
            file_path TEXT,
            start_line INTEGER,
            end_line INTEGER,
            start_byte INTEGER,
            end_byte INTEGER,
            parent TEXT,
            parameters TEXT NOT NULL,
            return_type TEXT,
            bases TEXT NOT NULL
        );

        CREATE TABLE edges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            src TEXT NOT NULL,
            dst TEXT NOT NULL,
            kind TEXT NOT NULL,
            file_path TEXT,
            line INTEGER,
            FOREIGN KEY (src) REFERENCES nodes(id),
            FOREIGN KEY (dst) REFERENCES nodes(id)
        );

        CREATE INDEX idx_edges_src ON edges(src);
        CREATE INDEX idx_edges_dst ON edges(dst);
        CREATE INDEX idx_edges_kind ON edges(kind);
        CREATE INDEX idx_nodes_name ON nodes(name);

        CREATE TABLE flows (
            symbol_id TEXT PRIMARY KEY,
            symbol_name TEXT NOT NULL,
            file_path TEXT NOT NULL,
            start_line INTEGER NOT NULL,
            steps_json TEXT NOT NULL,
            edges_json TEXT NOT NULL,
            FOREIGN KEY (symbol_id) REFERENCES nodes(id)
        );
        CREATE INDEX idx_flows_name ON flows(symbol_name);
        """
    )


def save_graph_db(db_path: Path, parsed_files: list[ParsedFile]) -> GraphStats:
    """Build and persist the AST + dependency graph into SQLite."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    graph = build_graph(parsed_files)

    edge_counts: Counter[str] = Counter()
    with sqlite3.connect(db_path) as conn:
        _init_schema(conn)

        conn.executemany(
            "INSERT INTO files (path, language) VALUES (?, ?)",
            [(pf.file_path, pf.language) for pf in parsed_files],
        )

        node_rows = [
            (
                node_id,
                attrs.get("kind"),
                attrs.get("name"),
                attrs.get("language"),
                attrs.get("file_path"),
                attrs.get("start_line"),
                attrs.get("end_line"),
                attrs.get("start_byte"),
                attrs.get("end_byte"),
                attrs.get("parent"),
                json.dumps(attrs.get("parameters", [])),
                attrs.get("return_type"),
                json.dumps(attrs.get("bases", [])),
            )
            for node_id, attrs in graph.nodes(data=True)
        ]
        conn.executemany(
            """
            INSERT INTO nodes (
                id, kind, name, language, file_path,
                start_line, end_line, start_byte, end_byte,
                parent, parameters, return_type, bases
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            node_rows,
        )

        edge_rows = []
        for src, dst, attrs in graph.edges(data=True):
            kind = attrs["kind"]
            edge_counts[kind] += 1
            edge_rows.append((src, dst, kind, attrs.get("file_path"), attrs.get("line")))

        conn.executemany(
            "INSERT INTO edges (src, dst, kind, file_path, line) VALUES (?, ?, ?, ?, ?)",
            edge_rows,
        )

        flow_rows = [
            (
                f"sym:{flow.file_path}:{flow.symbol_name}:{flow.start_line}",
                flow.symbol_name,
                flow.file_path,
                flow.start_line,
                json.dumps([step.to_dict() for step in flow.steps]),
                json.dumps([edge.to_dict() for edge in flow.edges]),
            )
            for pf in parsed_files
            for flow in pf.flows
        ]
        conn.executemany(
            """
            INSERT INTO flows (symbol_id, symbol_name, file_path, start_line, steps_json, edges_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            flow_rows,
        )
        conn.commit()

    return GraphStats(
        db_path=db_path,
        file_count=len(parsed_files),
        node_count=graph.number_of_nodes(),
        edge_count=graph.number_of_edges(),
        edge_counts_by_kind=dict(sorted(edge_counts.items())),
    )


def load_graph_db(db_path: Path) -> nx.MultiDiGraph:
    """Load a persisted SQLite code graph into a NetworkX MultiDiGraph."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Graph database not found: {db_path}")

    graph = nx.MultiDiGraph()
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        for row in conn.execute("SELECT * FROM nodes"):
            graph.add_node(
                row["id"],
                kind=row["kind"],
                name=row["name"],
                language=row["language"],
                file_path=row["file_path"],
                start_line=row["start_line"],
                end_line=row["end_line"],
                start_byte=row["start_byte"],
                end_byte=row["end_byte"],
                parent=row["parent"],
                parameters=json.loads(row["parameters"]),
                return_type=row["return_type"],
                bases=json.loads(row["bases"]),
            )

        for row in conn.execute("SELECT src, dst, kind, file_path, line FROM edges"):
            graph.add_edge(
                row["src"],
                row["dst"],
                kind=row["kind"],
                file_path=row["file_path"],
                line=row["line"],
            )

    return graph


def load_flows_db(
    db_path: Path,
    symbol_name: str | None = None,
) -> list[FunctionFlow]:
    """Load persisted function control-flow sequences from SQLite."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Graph database not found: {db_path}")

    flows: list[FunctionFlow] = []
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        if symbol_name is None:
            rows = conn.execute(
                "SELECT symbol_name, file_path, start_line, steps_json, edges_json "
                "FROM flows ORDER BY file_path, start_line"
            )
        else:
            rows = conn.execute(
                "SELECT symbol_name, file_path, start_line, steps_json, edges_json "
                "FROM flows WHERE symbol_name = ? OR symbol_name LIKE ? "
                "ORDER BY file_path, start_line",
                (symbol_name, f"%::{symbol_name}"),
            )
        for row in rows:
            raw_steps = json.loads(row["steps_json"])
            raw_edges = json.loads(row["edges_json"])
            steps = [
                ControlFlowStep(
                    kind=item["kind"],
                    label=item["label"],
                    line=item["line"],
                    depth=item.get("depth", 0),
                )
                for item in raw_steps
            ]
            edges = [
                FlowEdge(
                    src=item["src"],
                    dst=item["dst"],
                    label=item.get("label", ""),
                )
                for item in raw_edges
            ]
            flows.append(
                FunctionFlow(
                    symbol_name=row["symbol_name"],
                    file_path=row["file_path"],
                    start_line=row["start_line"],
                    steps=steps,
                    edges=edges,
                )
            )
    return flows


def find_matching_nodes(graph: nx.MultiDiGraph, query: str) -> list[str]:
    """Find node IDs matching an exact ID, symbol name, or file path/basename."""
    if query in graph:
        return [query]

    normalized_query = query.lstrip("./")
    matches: list[str] = []
    for node_id, attrs in graph.nodes(data=True):
        kind = attrs.get("kind")
        name = attrs.get("name") or ""
        if kind == "file":
            file_path = attrs.get("file_path") or name
            if file_path == normalized_query or file_path.endswith(f"/{normalized_query}"):
                matches.append(node_id)
            continue

        parent = attrs.get("parent")
        qual = f"{parent}::{name}" if parent else name
        if query in (name, qual):
            matches.append(node_id)
    return sorted(matches)


def query_k_hop(
    graph: nx.MultiDiGraph,
    query: str,
    hops: int = 1,
    include_external: bool = False,
) -> dict[str, Any]:
    """Return the k-hop undirected neighborhood around matching nodes.

    External nodes (`external_module`, `external_header`, `external_type`,
    `external_function`) are omitted by default unless `include_external=True`.
    """
    if hops < 0:
        raise ValueError("hops must be >= 0")

    seeds = find_matching_nodes(graph, query)
    visited: set[str] = set(seeds)
    queue: deque[tuple[str, int]] = deque((seed, 0) for seed in seeds)

    while queue:
        current, depth = queue.popleft()
        if depth >= hops:
            continue
        neighbors = set(graph.successors(current)) | set(graph.predecessors(current))
        for nbr in sorted(neighbors):
            if nbr in visited:
                continue
            nbr_kind = graph.nodes[nbr].get("kind") or ""
            if not include_external and nbr_kind.startswith("external_"):
                continue
            visited.add(nbr)
            queue.append((nbr, depth + 1))

    nodes_payload = [
        {"id": nid, **graph.nodes[nid]}
        for nid in sorted(visited)
    ]
    edges_payload = [
        {
            "src": src,
            "dst": dst,
            "kind": attrs["kind"],
            "file_path": attrs.get("file_path"),
            "line": attrs.get("line"),
        }
        for src, dst, attrs in graph.edges(data=True)
        if src in visited and dst in visited
    ]

    return {
        "query": query,
        "hops": hops,
        "seeds": seeds,
        "nodes": nodes_payload,
        "edges": edges_payload,
    }
