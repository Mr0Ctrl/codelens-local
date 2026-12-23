"""Reproducible benchmark suite for CodeLens-Local (Task 3.4).

Measures:
1. Dependency resolution counts (#include / import edges, internal vs. external).
2. Token savings: `codelens context` vs. touched-files full read and full-repo read.
3. Indexing speed: graph build + cold vs. incremental vector embedding (non-destructive).
4. Hardware footprint: peak process RSS and optional GPU VRAM via `nvidia-smi`.
5. Optional `--with-llm` groundedness smoke check against a local loopback SLM.

Usage:
    .venv/bin/python benchmarks/run_benchmarks.py --local-files-only
    .venv/bin/python benchmarks/run_benchmarks.py --repo examples/sample_cpp_py --local-files-only
    .venv/bin/python benchmarks/run_benchmarks.py --local-files-only --with-llm --json
"""

from __future__ import annotations

import argparse
import json
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from codelens.commands import parse_repository
from codelens.config import load_config
from codelens.graph_store import compute_file_hash, load_graph_db, save_graph_db
from codelens.llm_client import CODE_QA_SYSTEM_PROMPT, generate_chat
from codelens.retriever import retrieve_hybrid_context
from codelens.vector_store import index_vectors

DEFAULT_CODELENS_QUERIES = [
    "How does it draw Mermaid diagrams?",
    "How does the llm prompt logic work in ask_cmd?",
    "How does retrieve_hybrid_context expand graph neighbors?",
    "How does scan_repository respect gitignore rules?",
]

DEFAULT_SAMPLE_QUERIES = [
    "How does run_pipeline work?",
    "What does TelemetryBuffer do?",
]


def _est_tokens(chars: int) -> int:
    """Estimate token count using the standard ~4 chars/token heuristic."""
    return max(1, round(chars / 4)) if chars > 0 else 0


def _pct_saved(baseline: int, optimized: int) -> float:
    """Compute percentage reduction from baseline to optimized."""
    if baseline <= 0:
        return 0.0
    return round((1.0 - (optimized / baseline)) * 100.0, 1)


def _gpu_vram_info() -> dict[str, Any] | None:
    """Query GPU VRAM via nvidia-smi if available."""
    if shutil.which("nvidia-smi") is None:
        return None
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=5,
        ).strip()
    except (subprocess.SubprocessError, OSError):
        return None
    if not out:
        return None
    first = out.splitlines()[0]
    parts = [p.strip() for p in first.split(",")]
    if len(parts) != 3:
        return None
    return {
        "name": parts[0],
        "used_mib": int(parts[1]),
        "total_mib": int(parts[2]),
    }


def benchmark_dependencies(repo_root: Path) -> dict[str, Any]:
    """Summarize INCLUDES and IMPORTS edge resolution from `.codelens/graph.db`."""
    db_path = repo_root / ".codelens" / "graph.db"
    graph = load_graph_db(db_path)

    stats: dict[str, dict[str, int]] = {
        "INCLUDES": {"total": 0, "internal": 0, "external": 0},
        "IMPORTS": {"total": 0, "internal": 0, "external": 0},
    }
    for _, dst, attrs in graph.edges(data=True):
        kind = attrs.get("kind")
        if kind not in stats:
            continue
        stats[kind]["total"] += 1
        if str(dst).startswith("ext:"):
            stats[kind]["external"] += 1
        else:
            stats[kind]["internal"] += 1

    return {
        "nodes": graph.number_of_nodes(),
        "edges": graph.number_of_edges(),
        "dependencies": stats,
    }


def benchmark_token_savings(
    repo_root: Path,
    queries: list[str],
    *,
    top_k: int,
    hops: int,
    max_chars: int,
    embed_model: str,
    cache_dir: str | None,
    local_files_only: bool,
) -> dict[str, Any]:
    """Compare `codelens context` size against touched-files and full-repo reads."""
    parsed_files = parse_repository(repo_root, include_tests=False)
    file_sizes: dict[str, int] = {}
    for pf in parsed_files:
        abs_path = repo_root / pf.file_path
        if abs_path.is_file():
            file_sizes[pf.file_path] = len(abs_path.read_text(encoding="utf-8", errors="replace"))
    full_repo_chars = sum(file_sizes.values())

    rows: list[dict[str, Any]] = []
    for query in queries:
        t0 = time.perf_counter()
        ctx = retrieve_hybrid_context(
            repo_root=repo_root,
            query=query,
            top_k=top_k,
            hops=hops,
            max_chars=max_chars,
            include_external=False,
            model_name=embed_model,
            cache_dir=cache_dir,
            local_files_only=local_files_only,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        prompt_chars = len(ctx.format_for_prompt())
        touched_files = sorted({s.file_path for s in ctx.snippets})
        touched_chars = sum(file_sizes.get(fp, 0) for fp in touched_files)

        rows.append(
            {
                "query": query,
                "elapsed_ms": elapsed_ms,
                "snippets": len(ctx.snippets),
                "touched_files": len(touched_files),
                "context_chars": prompt_chars,
                "context_est_tokens": _est_tokens(prompt_chars),
                "touched_files_chars": touched_chars,
                "touched_files_est_tokens": _est_tokens(touched_chars),
                "savings_vs_touched_pct": _pct_saved(touched_chars, prompt_chars),
                "savings_vs_full_repo_pct": _pct_saved(full_repo_chars, prompt_chars),
            }
        )

    avg_vs_touched = round(sum(r["savings_vs_touched_pct"] for r in rows) / len(rows), 1) if rows else 0.0
    avg_vs_repo = round(sum(r["savings_vs_full_repo_pct"] for r in rows) / len(rows), 1) if rows else 0.0
    return {
        "full_repo_files": len(file_sizes),
        "full_repo_chars": full_repo_chars,
        "full_repo_est_tokens": _est_tokens(full_repo_chars),
        "avg_savings_vs_touched_pct": avg_vs_touched,
        "avg_savings_vs_full_repo_pct": avg_vs_repo,
        "queries": rows,
    }


def benchmark_indexing_speed(
    repo_root: Path,
    *,
    embed_model: str,
    cache_dir: str | None,
    local_files_only: bool,
) -> dict[str, Any]:
    """Measure graph build + cold and incremental vector indexing in a temp copy."""
    with tempfile.TemporaryDirectory(prefix="codelens_bench_") as tmp_dir:
        sandbox = Path(tmp_dir)

        t0 = time.perf_counter()
        parsed_files = parse_repository(repo_root, include_tests=False)
        file_metadata: dict[str, tuple[str, float]] = {}
        for pf in parsed_files:
            src_abs = repo_root / pf.file_path
            dst_abs = sandbox / pf.file_path
            dst_abs.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_abs, dst_abs)
            file_metadata[pf.file_path] = (
                compute_file_hash(src_abs),
                src_abs.stat().st_mtime,
            )
        save_graph_db(sandbox / ".codelens" / "graph.db", parsed_files, file_metadata=file_metadata)
        graph_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        t1 = time.perf_counter()
        cold_stats = index_vectors(
            sandbox,
            model_name=embed_model,
            cache_dir=cache_dir,
            local_files_only=local_files_only,
        )
        cold_embed_ms = round((time.perf_counter() - t1) * 1000.0, 1)

        t2 = time.perf_counter()
        inc_stats = index_vectors(
            sandbox,
            model_name=embed_model,
            cache_dir=cache_dir,
            local_files_only=local_files_only,
        )
        inc_embed_ms = round((time.perf_counter() - t2) * 1000.0, 1)

    return {
        "files_indexed": len(parsed_files),
        "graph_build_ms": graph_ms,
        "cold_embed_ms": cold_embed_ms,
        "cold_embedded_symbols": cold_stats.embedded_count,
        "incremental_embed_ms": inc_embed_ms,
        "incremental_embedded_symbols": inc_stats.embedded_count,
        "incremental_skipped_symbols": inc_stats.skipped_count,
    }


def benchmark_llm_groundedness(
    repo_root: Path,
    *,
    top_k: int,
    hops: int,
    max_chars: int,
    cfg: Any,
) -> list[dict[str, Any]]:
    """Run a tiny smoke check verifying off-topic refusal with temperature=0.0."""
    cases = [
        ("off_topic_recipe", "give a recipe for carrot cake", True),
        ("off_topic_fib", "write a fibonacci function in cpp", True),
    ]
    results: list[dict[str, Any]] = []
    for name, question, expect_refusal in cases:
        ctx = retrieve_hybrid_context(
            repo_root=repo_root,
            query=question,
            top_k=top_k,
            hops=hops,
            max_chars=max_chars,
            include_external=False,
            model_name=cfg.embed_model,
            cache_dir=cfg.cache_dir,
            local_files_only=cfg.local_files_only,
        )
        user_prompt = (
            f"{ctx.format_for_prompt()}\n\n"
            f"## Question\n{question}\n\n"
            "Remember to cite exact `file:line` locations from the context above."
        )
        resp = generate_chat(
            backend=cfg.llm_backend,
            base_url=cfg.llm_base_url,
            model=cfg.llm_model,
            system_prompt=CODE_QA_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            num_ctx=cfg.llm_num_ctx,
            temperature=0.0,
            timeout=cfg.llm_timeout,
        )
        refused = "i do not know" in resp.content.lower()
        results.append(
            {
                "case": name,
                "question": question,
                "expect_refusal": expect_refusal,
                "refused": refused,
                "passed": (refused == expect_refusal),
                "prompt_tokens": resp.prompt_eval_count,
                "completion_tokens": resp.eval_count,
                "preview": resp.content[:120],
            }
        )
    return results


def _print_report(report: dict[str, Any]) -> None:
    """Print a concise human-readable Markdown summary."""
    print(f"# CodeLens-Local Benchmark Report (`{report['repo']}`)\n")

    dep = report["dependencies"]
    print(f"## 1. Graph & Dependencies ({dep['nodes']} nodes, {dep['edges']} edges)")
    for kind, counts in dep["dependencies"].items():
        print(
            f"- **{kind}:** total={counts['total']}, "
            f"internal={counts['internal']}, external={counts['external']}"
        )
    print()

    tok = report["token_savings"]
    print(
        f"## 2. Token Savings (full repo: {tok['full_repo_files']} files, "
        f"~{tok['full_repo_est_tokens']} tokens)"
    )
    print("| Query | Context (~tok) | Touched Files (~tok) | Saved vs Touched | Saved vs Full Repo | Time |")
    print("| --- | ---: | ---: | ---: | ---: | ---: |")
    for row in tok["queries"]:
        print(
            f"| {row['query']} | {row['context_est_tokens']} | "
            f"{row['touched_files_est_tokens']} ({row['touched_files']}f) | "
            f"{row['savings_vs_touched_pct']}% | {row['savings_vs_full_repo_pct']}% | "
            f"{row['elapsed_ms']} ms |"
        )
    print(
        f"\n- **Average savings:** **{tok['avg_savings_vs_touched_pct']}%** vs. touched full files | "
        f"**{tok['avg_savings_vs_full_repo_pct']}%** vs. full repo\n"
    )

    idx = report["indexing_speed"]
    print(f"## 3. Indexing Speed ({idx['files_indexed']} files)")
    print(f"- **Graph build:** {idx['graph_build_ms']} ms")
    print(f"- **Cold embed ({idx['cold_embedded_symbols']} symbols):** {idx['cold_embed_ms']} ms")
    print(
        f"- **Incremental embed ({idx['incremental_embedded_symbols']} embedded, "
        f"{idx['incremental_skipped_symbols']} skipped):** {idx['incremental_embed_ms']} ms\n"
    )

    hw = report["hardware"]
    print("## 4. Hardware Footprint")
    print(f"- **Peak process RSS:** {hw['peak_rss_mb']} MB")
    if hw.get("gpu"):
        g = hw["gpu"]
        print(f"- **GPU VRAM:** {g['name']} — {g['used_mib']} / {g['total_mib']} MiB")
    else:
        print("- **GPU VRAM:** unavailable (nvidia-smi not found)")

    if "llm_groundedness" in report:
        print("\n## 5. LLM Groundedness Smoke Check (temperature=0.0)")
        for item in report["llm_groundedness"]:
            status = "PASS" if item["passed"] else "FAIL"
            print(
                f"- **[{status}] {item['case']}:** refused={item['refused']} "
                f"(in={item['prompt_tokens']}, out={item['completion_tokens']}) -> {item['preview']!r}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run CodeLens-Local benchmarks.")
    parser.add_argument("--repo", default=".", help="Repository path (default: '.').")
    parser.add_argument("--top-k", "-k", type=int, default=3, help="Vector seed hits (default: 3).")
    parser.add_argument("--hops", type=int, default=1, help="Graph expansion hops (default: 1).")
    parser.add_argument("--max-chars", type=int, default=8000, help="Context char budget (default: 8000).")
    parser.add_argument("--query", action="append", default=None, help="Custom benchmark query (repeatable).")
    parser.add_argument("--local-files-only", action="store_true", help="Disable embedding model downloads.")
    parser.add_argument("--with-llm", action="store_true", help="Run optional local SLM refusal smoke check.")
    parser.add_argument("--json", action="store_true", help="Emit raw JSON report.")
    args = parser.parse_args()

    repo_root = Path(args.repo).resolve()
    if not (repo_root / ".codelens" / "graph.db").is_file():
        print(
            f"Error: {repo_root / '.codelens' / 'graph.db'} not found. Run `codelens index` first.",
            file=sys.stderr,
        )
        return 1

    cfg = load_config(repo_root=repo_root, local_files_only=args.local_files_only or None)
    queries = args.query or (
        DEFAULT_SAMPLE_QUERIES if "sample_cpp_py" in str(repo_root) else DEFAULT_CODELENS_QUERIES
    )

    report: dict[str, Any] = {
        "repo": str(repo_root),
        "dependencies": benchmark_dependencies(repo_root),
        "token_savings": benchmark_token_savings(
            repo_root,
            queries,
            top_k=args.top_k,
            hops=args.hops,
            max_chars=args.max_chars,
            embed_model=cfg.embed_model,
            cache_dir=cfg.cache_dir,
            local_files_only=cfg.local_files_only,
        ),
        "indexing_speed": benchmark_indexing_speed(
            repo_root,
            embed_model=cfg.embed_model,
            cache_dir=cfg.cache_dir,
            local_files_only=cfg.local_files_only,
        ),
    }

    if args.with_llm:
        report["llm_groundedness"] = benchmark_llm_groundedness(
            repo_root,
            top_k=args.top_k,
            hops=args.hops,
            max_chars=args.max_chars,
            cfg=cfg,
        )

    peak_rss_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)
    report["hardware"] = {
        "peak_rss_mb": peak_rss_mb,
        "gpu": _gpu_vram_info(),
    }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
