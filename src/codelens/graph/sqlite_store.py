"""SQLite persistence for CodeLens code graphs and function control flows."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import networkx as nx

from codelens.ast_models import ControlFlowStep, FlowEdge, FunctionFlow, ParsedFile
from codelens.graph.builder import build_graph


@dataclass(frozen=True)
class GraphStats:
    """Summary counts for a persisted code graph."""

    db_path: Path
    file_count: int
    node_count: int
    edge_count: int
    edge_counts_by_kind: dict[str, int]


def compute_file_hash(path: Path) -> str:
    """Compute the SHA-256 hex digest of a file's raw bytes."""
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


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
            language TEXT NOT NULL,
            content_hash TEXT,
            mtime REAL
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


def save_graph_db(
    db_path: Path,
    parsed_files: list[ParsedFile],
    file_metadata: dict[str, tuple[str, float]] | None = None,
) -> GraphStats:
    """Build and persist the AST + dependency graph into SQLite.

    When `file_metadata` is provided (`{relative_path: (sha256, mtime)}`),
    hashes and modification timestamps are stored in the `files` table for
    incremental indexing and vector cache invalidation.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    graph = build_graph(parsed_files)

    edge_counts: Counter[str] = Counter()
    with sqlite3.connect(db_path) as conn:
        _init_schema(conn)

        meta = file_metadata or {}
        conn.executemany(
            "INSERT INTO files (path, language, content_hash, mtime) VALUES (?, ?, ?, ?)",
            [
                (
                    pf.file_path,
                    pf.language,
                    meta.get(pf.file_path, (None, None))[0],
                    meta.get(pf.file_path, (None, None))[1],
                )
                for pf in parsed_files
            ],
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


def load_file_hashes_db(db_path: Path) -> dict[str, str]:
    """Load stored `{file_path: content_hash}` entries from SQLite."""
    if not db_path.is_file():
        return {}
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT path, content_hash FROM files")
        return {path: h for path, h in rows if h is not None}
