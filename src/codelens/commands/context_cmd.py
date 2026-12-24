"""`codelens context` subcommand to inspect Hybrid RAG retrieved context."""

from __future__ import annotations

import argparse
import json
import sys

from codelens.commands import ensure_vector_index
from codelens.config import load_config
from codelens.retriever import retrieve_hybrid_context


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `context` subcommand."""
    parser = subparsers.add_parser(
        "context",
        help="Retrieve Hybrid RAG context (vector hits + graph neighbors).",
    )
    parser.add_argument(
        "query",
        help="Natural-language question or topic to retrieve context for.",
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
        default=3,
        help="Number of vector seed hits to retrieve (default: 3).",
    )
    parser.add_argument(
        "--hops",
        type=int,
        default=1,
        help="Number of graph neighbor hops to expand around seeds (default: 1).",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        default=8000,
        help="Maximum character budget for the assembled context packet (default: 8000).",
    )
    parser.add_argument(
        "--include-external",
        action="store_true",
        help="Include external stdlib/third-party graph nodes (omitted by default).",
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
        help="Output retrieved context packet as JSON.",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens context` subcommand."""
    cfg = load_config(
        repo_root=args.repo_path,
        embed_model=args.embed_model,
        cache_dir=args.cache_dir,
        local_files_only=args.local_files_only,
    )
    try:
        ensure_vector_index(
            args.repo_path,
            model_name=cfg.embed_model,
            cache_dir=cfg.cache_dir,
            local_files_only=cfg.local_files_only,
        )
        ctx = retrieve_hybrid_context(
            repo_root=args.repo_path,
            query=args.query,
            top_k=args.top_k,
            hops=args.hops,
            max_chars=args.max_chars,
            include_external=args.include_external,
            model_name=cfg.embed_model,
            cache_dir=cfg.cache_dir,
            local_files_only=cfg.local_files_only,
        )
    except (FileNotFoundError, NotADirectoryError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(ctx.to_dict(), indent=2))
        return 0

    print(
        f"Hybrid Context: {len(ctx.snippets)} snippet(s), {len(ctx.edges)} edge(s), "
        f"{ctx.total_chars}/{ctx.max_chars} chars"
        + (" [truncated]" if ctx.truncated else "")
    )
    print()
    print(ctx.format_for_prompt())
    return 0
