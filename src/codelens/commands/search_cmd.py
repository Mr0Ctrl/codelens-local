"""`codelens search` subcommand for local semantic symbol search."""

from __future__ import annotations

import argparse
import json
import sys

from codelens.commands import ensure_vector_index
from codelens.vector_store import DEFAULT_EMBEDDING_MODEL, search_vectors


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `search` subcommand."""
    parser = subparsers.add_parser(
        "search",
        help="Run local semantic similarity search over .codelens/vectors/.",
    )
    parser.add_argument(
        "query",
        help="Natural-language query describing the code you want to find.",
    )
    parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    parser.add_argument(
        "--top-k",
        "-k",
        type=int,
        default=5,
        help="Maximum number of matching symbols to return (default: 5).",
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
        help="Output search results as JSON.",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens search` subcommand."""
    try:
        ensure_vector_index(
            args.repo_path,
            model_name=args.model_name,
            cache_dir=args.cache_dir,
            local_files_only=args.local_files_only,
        )
        hits = search_vectors(
            repo_root=args.repo_path,
            query=args.query,
            top_k=args.top_k,
            model_name=args.model_name,
            cache_dir=args.cache_dir,
            local_files_only=args.local_files_only,
        )
    except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps([h.to_dict() for h in hits], indent=2))
        return 0

    if not hits:
        print("No matching symbols found.")
        return 0

    for rank, hit in enumerate(hits, start=1):
        owner = f"{hit.parent}." if hit.parent else ""
        print(
            f"{rank}. [{hit.kind}] {owner}{hit.name} "
            f"({hit.file_path}:{hit.start_line}-{hit.end_line}) "
            f"[dist={hit.distance:.4f}]"
        )
    return 0
