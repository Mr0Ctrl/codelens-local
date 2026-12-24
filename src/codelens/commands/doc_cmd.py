"""`codelens doc` subcommand for dry-run Doxygen & Google-style docstring synthesis."""

from __future__ import annotations

import argparse
import json
import sys
import time

from codelens.commands import ensure_graph_db
from codelens.config import load_config
from codelens.docgen import generate_docs_for_repo


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `doc` subcommand."""
    parser = subparsers.add_parser(
        "doc",
        help="Generate Doxygen (C/C++) and Google-style (Python) docstrings as dry-run JSON + .patch.",
    )
    parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    parser.add_argument(
        "--file",
        "-f",
        dest="file_filter",
        default=None,
        help="Only generate docstrings for files whose path contains this substring.",
    )
    parser.add_argument(
        "--symbol",
        "-s",
        dest="symbol_filter",
        default=None,
        help="Only generate a docstring for the specified symbol name (or Parent.name).",
    )
    parser.add_argument(
        "--max-symbols",
        "-n",
        type=int,
        default=None,
        help="Maximum number of undocumented symbols to generate in this run.",
    )
    parser.add_argument(
        "--upgrade-incomplete",
        "-u",
        action="store_true",
        help="Also replace existing one-line/incomplete docstrings missing Args/Returns or @param/@return.",
    )
    parser.add_argument(
        "--include-documented",
        action="store_true",
        help="Regenerate and replace all existing docstrings or Doxygen comments.",
    )
    parser.add_argument(
        "--output-json",
        default=None,
        help="Custom output path for JSON metadata (default: <repo>/.codelens/docs.json).",
    )
    parser.add_argument(
        "--output-patch",
        default=None,
        help="Custom output path for unified diff patch (default: <repo>/.codelens/docs.patch).",
    )
    parser.add_argument(
        "--write",
        "-w",
        action="store_true",
        help="Apply generated docstrings in-place after syntax validation and timestamped backup.",
    )
    parser.add_argument(
        "--backup-dir",
        default=None,
        help="Custom root directory for timestamped backups when using --write (default: <repo>/.codelens/backups).",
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
        "--num-ctx",
        type=int,
        default=None,
        help="Explicit Ollama runtime context window (overrides CODELENS_LLM_NUM_CTX; default: 8192).",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=None,
        help="Sampling temperature for local SLM generation (default: 0.1).",
    )
    parser.add_argument(
        "--show-patch",
        "-p",
        action="store_true",
        help="Print the generated unified diff patch to stdout.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the full JSON summary to stdout.",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens doc` subcommand (dry-run by default; --write with backups)."""
    cfg = load_config(
        repo_root=args.repo_path,
        llm_backend=args.backend,
        llm_base_url=args.base_url,
        llm_model=args.model,
        llm_num_ctx=args.num_ctx,
        llm_temperature=args.temperature,
    )

    t0 = time.perf_counter()
    try:
        ensure_graph_db(args.repo_path)
        result = generate_docs_for_repo(
            args.repo_path,
            cfg=cfg,
            file_filter=args.file_filter,
            symbol_filter=args.symbol_filter,
            include_documented=args.include_documented,
            upgrade_incomplete=args.upgrade_incomplete,
            max_symbols=args.max_symbols,
            output_json=args.output_json,
            output_patch=args.output_patch,
            write=args.write,
            backup_dir=args.backup_dir,
            progress=not args.json,
        )
    except (FileNotFoundError, NotADirectoryError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
        return 0

    elapsed_s = time.perf_counter() - t0
    in_tok = sum(e.prompt_tokens or 0 for e in result.entries)
    out_tok = sum(e.completion_tokens or 0 for e in result.entries)
    tok_info = f" | tokens: in={in_tok}, out={out_tok}" if (in_tok or out_tok) else ""
    print(
        f"Generated {len(result.entries)} docstring(s) "
        f"(skipped {result.skipped_documented} already documented{tok_info} | {elapsed_s:.1f}s) "
        f"using {result.backend} / {result.model}"
    )
    print(f"JSON:  {result.docs_json_path}")
    print(f"Patch: {result.docs_patch_path}")
    if result.written_files:
        print(f"Wrote: {len(result.written_files)} file(s)")
        print(f"Backup: {result.backup_dir}")
    if args.show_patch and result.patch_text:
        print("\n" + result.patch_text.rstrip())
    return 0
