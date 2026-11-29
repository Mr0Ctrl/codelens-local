"""Command-line entrypoint for CodeLens-Local."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from codelens import __version__
from codelens.scanner import scan_repository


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

    scan_parser = subparsers.add_parser(
        "scan",
        help="Scan a repository for C, C++, and Python source files.",
    )
    scan_parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    scan_parser.add_argument(
        "--json",
        action="store_true",
        help="Output discovered files as JSON.",
    )

    return parser


def _cmd_scan(repo_path: str, as_json: bool) -> int:
    """Execute the `codelens scan` subcommand."""
    try:
        files = scan_repository(Path(repo_path))
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if as_json:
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


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CodeLens-Local CLI and return an exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "scan":
        return _cmd_scan(args.repo_path, args.json)

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
