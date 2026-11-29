"""Command-line entrypoint for CodeLens-Local."""

from __future__ import annotations

import argparse
from typing import Sequence

from codelens import __version__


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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CodeLens-Local CLI and return an exit code."""
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
