"""Tests for the air-gapped repository file scanner and `codelens scan`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codelens.cli import main
from codelens.scanner import scan_repository


def _touch(path: Path, content: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_scan_discovers_c_cpp_and_python_files(tmp_path: Path) -> None:
    """Scanner discovers C, C++, and Python files and ignores other extensions."""
    _touch(tmp_path / "src" / "main.c", "int main(void) { return 0; }\n")
    _touch(tmp_path / "include" / "core.h", "#pragma once\n")
    _touch(tmp_path / "src" / "engine.cpp", "int run() { return 1; }\n")
    _touch(tmp_path / "include" / "engine.hpp", "#pragma once\n")
    _touch(tmp_path / "scripts" / "tool.py", "print('ok')\n")
    _touch(tmp_path / "README.md", "# Ignore me\n")
    _touch(tmp_path / "notes.txt", "ignore\n")

    results = scan_repository(tmp_path)
    mapped = {item.relative_path.as_posix(): item.language for item in results}

    assert mapped == {
        "include/core.h": "c",
        "include/engine.hpp": "cpp",
        "scripts/tool.py": "python",
        "src/engine.cpp": "cpp",
        "src/main.c": "c",
    }


def test_scan_respects_gitignore_and_default_ignored_dirs(tmp_path: Path) -> None:
    """Scanner respects .gitignore rules (wildcards, dirs, negation) and skips .git/.codelens."""
    _touch(
        tmp_path / ".gitignore",
        "# Ignore build outputs\n"
        "build/\n"
        "*.generated.cpp\n"
        "!important.generated.cpp\n"
        "/root_only.py\n",
    )
    _touch(tmp_path / "src" / "app.py")
    _touch(tmp_path / "src" / "root_only.py")
    _touch(tmp_path / "root_only.py")
    _touch(tmp_path / "build" / "out.c")
    _touch(tmp_path / "src" / "auto.generated.cpp")
    _touch(tmp_path / "src" / "important.generated.cpp")
    _touch(tmp_path / ".git" / "hooks" / "pre-commit.py")
    _touch(tmp_path / ".codelens" / "cache.py")
    _touch(tmp_path / "__pycache__" / "mod.py")

    results = scan_repository(tmp_path)
    rel_paths = [item.relative_path.as_posix() for item in results]

    assert rel_paths == [
        "src/app.py",
        "src/important.generated.cpp",
        "src/root_only.py",
    ]


def test_scan_missing_directory_raises(tmp_path: Path) -> None:
    """Scanning a non-existent path raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        scan_repository(tmp_path / "does_not_exist")


def test_cli_scan_text_and_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`codelens scan` outputs text or JSON and returns 0."""
    _touch(tmp_path / "main.cpp")
    _touch(tmp_path / "helper.py")

    exit_code = main(["scan", str(tmp_path)])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "[python] helper.py" in out
    assert "[cpp] main.cpp" in out
    assert "Total: 2 file(s)" in out

    exit_code_json = main(["scan", str(tmp_path), "--json"])
    out_json = capsys.readouterr().out
    assert exit_code_json == 0
    parsed = json.loads(out_json)
    assert parsed == [
        {"relative_path": "helper.py", "language": "python"},
        {"relative_path": "main.cpp", "language": "cpp"},
    ]


def test_scan_ignores_tests_by_default_and_includes_with_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`tests/` and `test/` are skipped by default unless `--include-tests` is passed."""
    _touch(tmp_path / "src" / "app.py")
    _touch(tmp_path / "tests" / "test_app.py")
    _touch(tmp_path / "test" / "unit.cpp")

    assert main(["scan", str(tmp_path)]) == 0
    out_default = capsys.readouterr().out
    assert "src/app.py" in out_default
    assert "test_app.py" not in out_default
    assert "unit.cpp" not in out_default

    assert main(["scan", str(tmp_path), "--include-tests"]) == 0
    out_all = capsys.readouterr().out
    assert "src/app.py" in out_all
    assert "tests/test_app.py" in out_all
    assert "test/unit.cpp" in out_all


def test_scan_respects_nested_gitignore(tmp_path: Path) -> None:
    """Nested .gitignore rules apply only within their own subtree."""
    _touch(tmp_path / "keep.py")
    _touch(tmp_path / "sub" / ".gitignore", "*.gen.py\n")
    _touch(tmp_path / "sub" / "ignored.gen.py")
    _touch(tmp_path / "sub" / "real.py")
    _touch(tmp_path / "other" / "also.gen.py")

    results = scan_repository(tmp_path)
    rel_paths = [item.relative_path.as_posix() for item in results]
    assert rel_paths == ["keep.py", "other/also.gen.py", "sub/real.py"]


def test_cli_scan_invalid_path_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`codelens scan` on a missing path prints error to stderr and returns 1."""
    exit_code = main(["scan", str(tmp_path / "missing")])
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "Error:" in captured.err
