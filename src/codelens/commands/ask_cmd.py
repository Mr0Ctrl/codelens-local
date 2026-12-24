"""`codelens ask` subcommand for grounded Hybrid RAG Q&A via local SLMs."""

from __future__ import annotations

import argparse
import json
import sys

from codelens.commands import ensure_vector_index
from codelens.config import load_config
from codelens.llm_client import CODE_QA_SYSTEM_PROMPT, generate_chat
from codelens.retriever import retrieve_hybrid_context


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `ask` subcommand."""
    parser = subparsers.add_parser(
        "ask",
        help="Ask a grounded architectural question using Hybrid RAG + local SLM.",
    )
    parser.add_argument(
        "question",
        help="Natural-language question about the repository.",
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
        help="Number of graph neighbor hops to expand (default: 1).",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        default=8000,
        help="Maximum context character budget sent to the local SLM (default: 8000).",
    )
    parser.add_argument(
        "--num-ctx",
        type=int,
        default=None,
        help="Explicit Ollama runtime context window (overrides CODELENS_LLM_NUM_CTX; default: 8192).",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=None,
        help="Sampling temperature for local SLM generation (overrides CODELENS_LLM_TEMPERATURE; default: 0.1).",
    )
    parser.add_argument(
        "--include-external",
        action="store_true",
        help="Include external stdlib/third-party graph nodes (omitted by default).",
    )
    parser.add_argument(
        "--backend",
        choices=["ollama", "openai"],
        default=None,
        help="Local LLM backend (overrides CODELENS_LLM_BACKEND / .env).",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="Loopback LLM server URL (overrides CODELENS_LLM_BASE_URL / .env).",
    )
    parser.add_argument(
        "--model",
        "-m",
        default=None,
        help="Local SLM model name (overrides CODELENS_LLM_MODEL / .env).",
    )
    parser.add_argument(
        "--embed-model",
        default=None,
        help="fastembed ONNX model name (overrides CODELENS_EMBED_MODEL / .env).",
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="Local directory holding cached ONNX embedding model files.",
    )
    parser.add_argument(
        "--local-files-only",
        "-l",
        action="store_true",
        default=None,
        help="Strictly disable downloading embedding model files (overrides CODELENS_LOCAL_FILES_ONLY).",
    )
    parser.add_argument(
        "--show-context",
        action="store_true",
        help="Print the retrieved context packet alongside the answer.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output answer, citations, token counts, and metadata as JSON.",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens ask` subcommand."""
    cfg = load_config(
        repo_root=args.repo_path,
        llm_backend=args.backend,
        llm_base_url=args.base_url,
        llm_model=args.model,
        llm_num_ctx=args.num_ctx,
        llm_temperature=args.temperature,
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
            query=args.question,
            top_k=args.top_k,
            hops=args.hops,
            max_chars=args.max_chars,
            include_external=args.include_external,
            model_name=cfg.embed_model,
            cache_dir=cfg.cache_dir,
            local_files_only=cfg.local_files_only,
        )
        user_prompt = (
            f"{ctx.format_for_prompt()}\n\n"
            f"## Question\n{args.question}\n\n"
            "Remember to cite exact `file:line` locations from the context above."
        )
        llm_resp = generate_chat(
            backend=cfg.llm_backend,
            base_url=cfg.llm_base_url,
            model=cfg.llm_model,
            system_prompt=CODE_QA_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            num_ctx=cfg.llm_num_ctx,
            temperature=cfg.llm_temperature,
            timeout=cfg.llm_timeout,
        )
    except (FileNotFoundError, NotADirectoryError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    citations = [s.citation() for s in ctx.snippets]
    if args.json:
        payload = {
            "question": args.question,
            "answer": llm_resp.content,
            "citations": citations,
            "backend": llm_resp.backend,
            "model": llm_resp.model,
            "base_url": llm_resp.base_url,
            "prompt_tokens": llm_resp.prompt_eval_count,
            "completion_tokens": llm_resp.eval_count,
            "context_chars": ctx.total_chars,
            "context_truncated": ctx.truncated,
        }
        if args.show_context:
            payload["context"] = ctx.to_dict()
        print(json.dumps(payload, indent=2))
        return 0

    if args.show_context:
        print(ctx.format_for_prompt())
        print("\n" + "=" * 60 + "\n")

    print(llm_resp.content)
    print()
    token_info = ""
    if llm_resp.prompt_eval_count is not None or llm_resp.eval_count is not None:
        token_info = (
            f" | tokens: in={llm_resp.prompt_eval_count}, out={llm_resp.eval_count}"
        )
    print(
        f"[{llm_resp.backend} / {llm_resp.model}{token_info} | "
        f"sources: {', '.join(citations)}]"
    )
    return 0
