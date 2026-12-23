"""Tests for incremental file hashing and local LanceDB + fastembed vector store."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codelens.cli import main
from codelens.graph_store import load_file_hashes_db
from codelens.vector_store import build_symbol_documents, index_vectors, search_vectors


def _has_rag_backends() -> bool:
    try:
        import lancedb  # noqa: F401
        import fastembed  # noqa: F401
    except ImportError:
        return False
    return True


def test_build_symbol_documents_and_file_hashes(tmp_path: Path) -> None:
    """`codelens index` records SHA-256 hashes and builds AST-isolated chunks."""
    src = tmp_path / "sensor.py"
    src.write_text(
        "class Sensor:\n"
        "    def calibrate(self, offset: float) -> float:\n"
        "        return offset * 2.0\n",
        encoding="utf-8",
    )

    assert main(["index", str(tmp_path)]) == 0
    db_path = tmp_path / ".codelens" / "graph.db"
    hashes = load_file_hashes_db(db_path)
    assert "sensor.py" in hashes
    assert len(hashes["sensor.py"]) == 64

    docs = build_symbol_documents(tmp_path, db_path)
    by_name = {d.name: d for d in docs}
    assert {"Sensor", "calibrate"} == set(by_name.keys())
    cal = by_name["calibrate"]
    assert cal.content_hash == hashes["sensor.py"]
    assert "file: sensor.py:2-3" in cal.text
    assert "parent: Sensor" in cal.text
    assert "signature: calibrate(self, offset: float) -> float" in cal.text
    assert "return offset * 2.0" in cal.text


def test_real_lancedb_fastembed_incremental_and_search(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Real fastembed + LanceDB indexes incrementally and returns semantic hits."""
    if not _has_rag_backends():
        pytest.skip("optional [rag] dependencies (lancedb, fastembed) not installed")

    f1 = tmp_path / "validator.py"
    f1.write_text(
        "def validate_frame_id(frame_id: int) -> bool:\n"
        "    '''Return True when a telemetry frame identifier is non-negative.'''\n"
        "    return frame_id >= 0\n",
        encoding="utf-8",
    )
    f2 = tmp_path / "billing.py"
    f2.write_text(
        "def compute_invoice_tax(amount: float, rate: float) -> float:\n"
        "    '''Calculate sales tax owed on a customer invoice.'''\n"
        "    return amount * rate\n",
        encoding="utf-8",
    )

    assert main(["index", str(tmp_path)]) == 0
    capsys.readouterr()

    # 1st embed: embeds both symbols
    stats1 = index_vectors(tmp_path)
    assert stats1.total_symbols == 2
    assert stats1.embedded_count == 2
    assert stats1.skipped_count == 0
    assert stats1.deleted_count == 0

    # 2nd embed with zero edits: skips both unchanged symbols
    stats2 = index_vectors(tmp_path)
    assert stats2.total_symbols == 2
    assert stats2.embedded_count == 0
    assert stats2.skipped_count == 2
    assert stats2.deleted_count == 0

    # Semantic search matches conceptually even with different wording
    hits = search_vectors(tmp_path, "check if a telemetry frame number is valid", top_k=2)
    assert len(hits) == 2
    assert hits[0].name == "validate_frame_id"
    assert hits[0].file_path == "validator.py"

    # Modify only billing.py -> incremental re-embed processes only billing.py
    f2.write_text(
        "def compute_invoice_tax(amount: float, rate: float) -> float:\n"
        "    '''Calculate total sales tax owed with zero-floor clamping.'''\n"
        "    return max(0.0, amount * rate)\n",
        encoding="utf-8",
    )
    assert main(["index", str(tmp_path)]) == 0
    capsys.readouterr()

    stats3 = index_vectors(tmp_path)
    assert stats3.total_symbols == 2
    assert stats3.embedded_count == 1
    assert stats3.skipped_count == 1
    assert stats3.deleted_count == 1

    # CLI search JSON works end-to-end
    assert main(["search", "sales tax calculation", str(tmp_path), "-k", "1", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out[0]["name"] == "compute_invoice_tax"
