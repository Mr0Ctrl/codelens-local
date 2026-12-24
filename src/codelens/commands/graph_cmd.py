"""`codelens graph` subcommand."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from codelens.commands import ensure_graph_db
from codelens.graph_store import load_graph_db, query_k_hop


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `graph` subcommand."""
    parser = subparsers.add_parser(
        "graph",
        help="Query nodes and k-hop neighbors from .codelens/graph.db.",
    )
    parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    parser.add_argument(
        "--query",
        "-q",
        default=None,
        help="Symbol name, qualified name, file path, or node ID to inspect.",
    )
    parser.add_argument(
        "--hops",
        type=int,
        default=1,
        help="Number of k-hop neighbor steps to expand (default: 1).",
    )
    parser.add_argument(
        "--include-external",
        action="store_true",
        help="Include external stdlib/third-party nodes (omitted by default).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output graph query results as JSON.",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens graph` subcommand."""
    try:
        db_path = ensure_graph_db(args.repo_path)
        graph = load_graph_db(db_path)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.query is None:
        summary = {
            "db_path": str(db_path),
            "node_count": graph.number_of_nodes(),
            "edge_count": graph.number_of_edges(),
        }
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(f"Graph: {db_path}")
            print(f"Nodes: {summary['node_count']} | Edges: {summary['edge_count']}")
        return 0

    try:
        result = query_k_hop(
            graph,
            query=args.query,
            hops=args.hops,
            include_external=args.include_external,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2))
        return 0

    if not result["seeds"]:
        print(f"No matching nodes found for {args.query!r}.")
        return 0

    print(f"Query: {args.query!r} (hops={args.hops}) -> {len(result['seeds'])} seed(s)")
    print("Nodes:")
    for node in result["nodes"]:
        loc = f" ({node['file_path']}:{node['start_line']})" if node.get("file_path") else ""
        print(f"  [{node['kind']}] {node['id']}{loc}")
    print("Edges:")
    for edge in result["edges"]:
        print(f"  {edge['src']} --[{edge['kind']}]--> {edge['dst']}")
    return 0
