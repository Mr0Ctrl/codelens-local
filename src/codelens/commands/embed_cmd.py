"""`codelens embed` subcommand for local vector indexing."""

from __future__ import annotations

import argparse
import json
import sys

from codelens.commands import ensure_graph_db
from codelens.config import load_config
from codelens.vector_store import index_vectors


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
        "--embed-model",
        default=None,
        help="fastembed ONNX model name (overrides CODELENS_EMBED_MODEL / .env).",
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="Local directory holding cached ONNX embedding model files (overrides CODELENS_CACHE_DIR).",
    )
    parser.add_argument(
        "--local-files-only",
        "-l",
        action="store_true",
        default=None,
        help="Strictly disable downloading model files (overrides CODELENS_LOCAL_FILES_ONLY).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output indexing statistics as JSON.",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens embed` subcommand."""
    cfg = load_config(
        repo_root=args.repo_path,
        embed_model=args.embed_model,
        cache_dir=args.cache_dir,
        local_files_only=args.local_files_only,
    )
    try:
        ensure_graph_db(args.repo_path)
        stats = index_vectors(
            repo_root=args.repo_path,
            model_name=cfg.embed_model,
            cache_dir=cfg.cache_dir,
            local_files_only=cfg.local_files_only,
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
