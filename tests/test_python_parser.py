"""Tests for the Tree-Sitter Python AST extractor and `codelens symbols`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codelens.cli import main
from codelens.parsers.python_parser import parse_python_source


def test_parse_python_functions_classes_methods_and_imports() -> None:
    """Extracts imports, classes, bases, methods, functions, params, and spans."""
    source = """\
import os, sys as system
from pathlib import Path
from . import helper

class BaseEngine:
    pass

@dataclass
class CodeEngine(BaseEngine):
    def run(self, target: str, limit: int = 10) -> bool:
        return True

async def fetch_data(url: str) -> bytes:
    return b""
"""
    parsed = parse_python_source(source, file_path="engine.py")

    assert parsed.language == "python"
    assert [(i.kind, i.target, i.line) for i in parsed.imports] == [
        ("import", "os", 1),
        ("import", "sys", 1),
        ("from_import", "pathlib", 2),
        ("from_import", ".", 3),
    ]

    by_name = {(s.parent, s.name): s for s in parsed.symbols}
    assert set(by_name.keys()) == {
        (None, "BaseEngine"),
        (None, "CodeEngine"),
        ("CodeEngine", "run"),
        (None, "fetch_data"),
    }

    code_engine = by_name[(None, "CodeEngine")]
    assert code_engine.kind == "class"
    assert code_engine.bases == ["BaseEngine"]
    assert code_engine.start_line == 8
    assert code_engine.end_line == 11

    run_method = by_name[("CodeEngine", "run")]
    assert run_method.kind == "method"
    assert run_method.parameters == ["self", "target: str", "limit: int = 10"]
    assert run_method.return_type == "bool"
    assert run_method.start_line == 10
    assert run_method.end_line == 11

    fetch_fn = by_name[(None, "fetch_data")]
    assert fetch_fn.kind == "function"
    assert fetch_fn.parameters == ["url: str"]
    assert fetch_fn.return_type == "bytes"
    assert fetch_fn.start_byte < fetch_fn.end_byte


def test_cli_symbols_text_and_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`codelens symbols` extracts Python symbols in text and JSON modes."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import json\n\nclass Greeter:\n    def greet(self, name: str) -> str:\n        return name\n",
        encoding="utf-8",
    )

    exit_code = main(["symbols", str(tmp_path)])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "sample.py (python)" in out
    assert "[class] Greeter (sample.py:3-5)" in out
    assert "[method] Greeter.greet(self, name: str) -> str (sample.py:4-5)" in out

    exit_code_json = main(["symbols", str(tmp_path), "--json"])
    out_json = capsys.readouterr().out
    assert exit_code_json == 0
    data = json.loads(out_json)
    assert len(data) == 1
    assert data[0]["file_path"] == "sample.py"
    assert len(data[0]["symbols"]) == 2


def test_parse_python_nested_function_tracks_parent_scope() -> None:
    """Nested helper functions record their enclosing function as `parent`."""
    source = """\
def outer(x: int) -> int:
    def inner(y: int) -> int:
        return y + 1
    return inner(x)
"""
    parsed = parse_python_source(source, file_path="nested.py")
    by_name = {s.name: s for s in parsed.symbols}
    assert by_name["outer"].parent is None
    assert by_name["outer"].kind == "function"
    assert by_name["inner"].parent == "outer"
    assert by_name["inner"].kind == "function"
