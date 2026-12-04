"""`codelens scan` subcommand."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from codelens.scanner import scan_repository


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `scan` subcommand."""
    parser = subparsers.add_parser(
        "scan",
        help="Scan a repository for C, C++, and Python source files.",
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
        help="Output discovered files as JSON.",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens scan` subcommand."""
    try:
        files = scan_repository(Path(args.repo_path), include_tests=args.include_tests)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        payload = [
            {
                "relative_path": item.relative_path.as_posix(),
                "language": item.language,
            }
            for item in files
        ]
        print(json.dumps(payload, indent=2))
        return 0

    for item in files:
        print(f"[{item.language}] {item.relative_path.as_posix()}")
    print(f"\nTotal: {len(files)} file(s)")
    return 0
