"""Command-line entrypoint for CodeLens-Local."""

from __future__ import annotations

import argparse
from typing import Sequence

from codelens import __version__
from codelens.commands import (
    ask_cmd,
    clean_cmd,
    context_cmd,
    diagram_cmd,
    doc_cmd,
    embed_cmd,
    flow_cmd,
    graph_cmd,
    index_cmd,
    scan_cmd,
    search_cmd,
    symbols_cmd,
)


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="codelens",
        description=(
            "CodeLens-Local: Air-gapped codebase understanding and documentation "
            "engine for C, C++, and Python."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command")
    for mod in (
        scan_cmd,
        symbols_cmd,
        index_cmd,
        graph_cmd,
        flow_cmd,
        diagram_cmd,
        embed_cmd,
        search_cmd,
        context_cmd,
        ask_cmd,
        doc_cmd,
        clean_cmd,
    ):
        mod.register(subparsers)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CodeLens-Local CLI and return an exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is not None:
        return int(handler(args))

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
