"""`codelens flow` subcommand."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from codelens.commands import ensure_graph_db
from codelens.graph_store import load_flows_db


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `flow` subcommand."""
    parser = subparsers.add_parser(
        "flow",
        help="Inspect extracted control-flow sequences from .codelens/graph.db.",
    )
    parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    parser.add_argument(
        "--symbol",
        "-s",
        default=None,
        help="Filter control-flow sequences by function or method name.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output control-flow sequences as JSON.",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens flow` subcommand."""
    try:
        db_path = ensure_graph_db(args.repo_path)
        flows = load_flows_db(db_path, symbol_name=args.symbol)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps([f.to_dict() for f in flows], indent=2))
        return 0

    if not flows:
        msg = (
            f"No control-flow entries found for {args.symbol!r}."
            if args.symbol
            else "No control-flow entries found."
        )
        print(msg)
        return 0

    for flow in flows:
        print(f"{flow.symbol_name} ({flow.file_path}:{flow.start_line})")
        if not flow.steps:
            print("  (empty body)")
            continue
        for step in flow.steps:
            print(f"  L{step.line}: [{step.kind}] {step.label}")
    return 0
