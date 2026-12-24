"""Tests for `codelens clean` artifact cleanup command."""

from __future__ import annotations

from pathlib import Path

import pytest

from codelens.cli import main


def _populate_codelens(root: Path) -> Path:
    cl = root / ".codelens"
    (cl / "vectors").mkdir(parents=True)
    (cl / "backups" / "20260101_000000").mkdir(parents=True)
    (cl / "graph.db").write_text("db", encoding="utf-8")
    (cl / "docs.json").write_text("{}", encoding="utf-8")
    (cl / "docs.patch").write_text("", encoding="utf-8")
    (cl / ".env").write_text("CODELENS_LLM_MODEL=qwen2.5-coder:3b\n", encoding="utf-8")
    (cl / "vectors" / "part.lance").write_text("vec", encoding="utf-8")
    (cl / "backups" / "20260101_000000" / "a.py").write_text("orig", encoding="utf-8")
    return cl


def test_clean_default_preserves_backups_and_env(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Default `codelens clean` clears caches/artifacts while keeping backups and .env."""
    cl = _populate_codelens(tmp_path)

    assert main(["clean", str(tmp_path), "--dry-run"]) == 0
    dry_out = capsys.readouterr().out
    assert "Would remove:" in dry_out
    assert (cl / "graph.db").is_file()

    assert main(["clean", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "Removed:" in out
    assert not (cl / "graph.db").exists()
    assert not (cl / "vectors").exists()
    assert not (cl / "docs.json").exists()
    assert not (cl / "docs.patch").exists()
    assert (cl / "backups").is_dir()
    assert (cl / ".env").is_file()


def test_clean_backups_and_all_flags(tmp_path: Path) -> None:
    """`--backups` removes backups; `--all` removes the entire `.codelens/` directory."""
    cl = _populate_codelens(tmp_path)

    assert main(["clean", str(tmp_path), "--backups"]) == 0
    assert not (cl / "backups").exists()
    assert (cl / ".env").is_file()

    assert main(["clean", str(tmp_path), "--all"]) == 0
    assert not cl.exists()


def test_clean_missing_dir_is_noop(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cleaning a repo without `.codelens/` exits 0 cleanly."""
    assert main(["clean", str(tmp_path)]) == 0
    assert "Nothing to clean" in capsys.readouterr().out


def test_clean_recursive_cleans_nested_codelens_dirs(tmp_path: Path) -> None:
    """`--recursive` cleans nested `.codelens/` dirs; default leaves them untouched."""
    root_cl = _populate_codelens(tmp_path)
    sub = tmp_path / "examples" / "subproj"
    sub.mkdir(parents=True)
    sub_cl = _populate_codelens(sub)

    assert main(["clean", str(tmp_path)]) == 0
    assert not (root_cl / "graph.db").exists()
    assert (sub_cl / "graph.db").exists()

    assert main(["clean", str(tmp_path), "--recursive", "--all"]) == 0
    assert not root_cl.exists()
    assert not sub_cl.exists()
