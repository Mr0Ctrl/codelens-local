"""`codelens embed` subcommand for local vector indexing."""

from __future__ import annotations

import argparse
import json
import sys

from codelens.commands import ensure_graph_db
from codelens.vector_store import DEFAULT_EMBEDDING_MODEL, index_vectors


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `embed` subcommand."""
    parser = subparsers.add_parser(
        "embed",
        help="Incrementally embed AST-isolated symbols into .codelens/vectors/.",
    )
    parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    parser.add_argument(
        "--model-name",
        default=DEFAULT_EMBEDDING_MODEL,
        help=f"fastembed ONNX model name (default: {DEFAULT_EMBEDDING_MODEL}).",
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="Local directory holding cached ONNX embedding model files.",
    )
    parser.add_argument(
        "--local-files-only",
        action="store_true",
        help="Strictly disable downloading model files (air-gapped mode).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output indexing statistics as JSON.",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens embed` subcommand."""
    try:
        ensure_graph_db(args.repo_path)
        stats = index_vectors(
            repo_root=args.repo_path,
            model_name=args.model_name,
            cache_dir=args.cache_dir,
            local_files_only=args.local_files_only,
        )
    except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(stats.to_dict(), indent=2))
        return 0

    print(f"Vector store updated -> {stats.vector_dir}")
    print(f"Model: {stats.model_name}")
    print(
        f"Total: {stats.total_symbols} | Embedded: {stats.embedded_count} | "
        f"Skipped (unchanged): {stats.skipped_count} | Deleted: {stats.deleted_count}"
    )
    return 0
