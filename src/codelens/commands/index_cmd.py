"""`codelens index` subcommand."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from codelens.commands import parse_repository
from codelens.graph_store import compute_file_hash, save_graph_db


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `index` subcommand."""
    parser = subparsers.add_parser(
        "index",
        help="Build and persist the AST + dependency graph in .codelens/graph.db.",
    )
    parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    parser.add_argument(
        "--include-tests",
        action="store_true",
        help="Include test directories (tests/, test/), which are ignored by default.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output graph summary statistics as JSON.",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens index` subcommand."""
    root = Path(args.repo_path).resolve()
    try:
        parsed_files = parse_repository(args.repo_path, include_tests=args.include_tests)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    file_metadata: dict[str, tuple[str, float]] = {}
    for pf in parsed_files:
        abs_path = (root / pf.file_path).resolve()
        if abs_path.is_file():
            file_metadata[pf.file_path] = (
                compute_file_hash(abs_path),
                abs_path.stat().st_mtime,
            )

    db_path = root / ".codelens" / "graph.db"
    stats = save_graph_db(db_path, parsed_files, file_metadata=file_metadata)

    if args.json:
        print(
            json.dumps(
                {
                    "db_path": str(stats.db_path),
                    "file_count": stats.file_count,
                    "node_count": stats.node_count,
                    "edge_count": stats.edge_count,
                    "edge_counts_by_kind": stats.edge_counts_by_kind,
                },
                indent=2,
            )
        )
        return 0

    print(f"Indexed {stats.file_count} file(s) -> {stats.db_path}")
    print(f"Nodes: {stats.node_count} | Edges: {stats.edge_count}")
    for kind, count in stats.edge_counts_by_kind.items():
        print(f"  {kind}: {count}")
    return 0
