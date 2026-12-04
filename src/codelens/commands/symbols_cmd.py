"""`codelens symbols` subcommand."""

from __future__ import annotations

import argparse
import json
import sys

from codelens.commands import parse_repository


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `symbols` subcommand."""
    parser = subparsers.add_parser(
        "symbols",
        help="Extract AST symbols and imports from supported source files.",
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
        help="Output extracted symbols as JSON.",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens symbols` subcommand."""
    try:
        parsed_files = parse_repository(args.repo_path, include_tests=args.include_tests)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps([pf.to_dict() for pf in parsed_files], indent=2))
        return 0

    total_symbols = 0
    for pf in parsed_files:
        print(f"{pf.file_path} ({pf.language})")
        for imp in pf.imports:
            print(f"  import {imp.target} ({pf.file_path}:{imp.line})")
        for sym in pf.symbols:
            total_symbols += 1
            owner = f"{sym.parent}." if sym.parent else ""
            params = (
                f"({', '.join(sym.parameters)})"
                if sym.kind in ("function", "method")
                else ""
            )
            ret = f" -> {sym.return_type}" if sym.return_type else ""
            print(
                f"  [{sym.kind}] {owner}{sym.name}{params}{ret} "
                f"({sym.file_path}:{sym.start_line}-{sym.end_line})"
            )

    print(f"\nTotal: {total_symbols} symbol(s) across {len(parsed_files)} file(s)")
    return 0
