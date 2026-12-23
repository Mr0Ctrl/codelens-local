"""Tests for Hybrid RAG retrieval (vector search + NetworkX graph expansion)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codelens.cli import main
from codelens.retriever import retrieve_hybrid_context
from codelens.vector_store import index_vectors


def _has_rag_backends() -> bool:
    try:
        import fastembed  # noqa: F401
        import lancedb  # noqa: F401
    except ImportError:
        return False
    return True


def test_hybrid_retriever_expands_callers_and_callees(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Vector top-k=1 finds the seed; 1-hop graph expansion adds caller & callee."""
    if not _has_rag_backends():
        pytest.skip("optional [rag] dependencies (lancedb, fastembed) not installed")

    src = tmp_path / "pipeline.py"
    src.write_text(
        "def low_level_crc(raw: int) -> int:\n"
        "    '''Compute checksum byte.'''\n"
        "    return raw & 0xFF\n\n"
        "def validate_packet_header(header_id: int) -> bool:\n"
        "    '''Verify incoming telemetry packet header validity.'''\n"
        "    return low_level_crc(header_id) > 0\n\n"
        "def handle_stream(pkt_id: int) -> bool:\n"
        "    '''Entrypoint that dispatches incoming stream items.'''\n"
        "    return validate_packet_header(pkt_id)\n",
        encoding="utf-8",
    )

    assert main(["index", str(tmp_path)]) == 0
    capsys.readouterr()
    index_vectors(tmp_path, local_files_only=True)

    # Without graph expansion (hops=0), top_k=1 returns only the seed symbol.
    ctx_seed_only = retrieve_hybrid_context(
        tmp_path,
        query="verify telemetry packet header validity",
        top_k=1,
        hops=0,
        local_files_only=True,
    )
    assert len(ctx_seed_only.snippets) == 1
    assert ctx_seed_only.snippets[0].name == "validate_packet_header"
    assert ctx_seed_only.snippets[0].role == "seed"

    # With hops=1, graph expansion pulls in both caller (handle_stream) and callee (low_level_crc).
    ctx_expanded = retrieve_hybrid_context(
        tmp_path,
        query="verify telemetry packet header validity",
        top_k=1,
        hops=1,
        local_files_only=True,
    )
    names = {s.name for s in ctx_expanded.snippets}
    assert {"validate_packet_header", "low_level_crc", "handle_stream"} <= names
    edge_kinds = {e.kind for e in ctx_expanded.edges}
    assert "CALLS" in edge_kinds

    # Verify prompt formatting includes exact file:line citations.
    prompt_block = ctx_expanded.format_for_prompt()
    assert "## Structural Relationships" in prompt_block
    assert "## Grounded Code Context" in prompt_block
    assert "pipeline.py:" in prompt_block

    # Budget truncation kicks in cleanly when max_chars is tight.
    ctx_budget = retrieve_hybrid_context(
        tmp_path,
        query="verify telemetry packet header validity",
        top_k=1,
        hops=1,
        max_chars=300,
        local_files_only=True,
    )
    assert len(ctx_budget.snippets) == 1
    assert ctx_budget.truncated is True

    # CLI `codelens context --json` works end-to-end.
    rc = main(
        [
            "context",
            "verify telemetry packet header validity",
            str(tmp_path),
            "-k",
            "1",
            "--hops",
            "1",
            "--local-files-only",
            "--json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["top_k"] == 1
    assert payload["hops"] == 1
    assert len(payload["snippets"]) >= 3
