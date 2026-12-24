"""Tests for non-destructive Doxygen & Google-style docstring synthesis."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codelens.cli import main
from codelens.config import load_config
from codelens.docgen import (
    DocEntry,
    _find_python_body_insert,
    _format_doxygen,
    _format_google_docstring,
    _has_c_cpp_doc_comment,
    apply_doc_entries,
    generate_docs_for_repo,
)
from codelens.llm_client import LLMResponse


def test_python_and_cpp_existing_doc_detection() -> None:
    """Existing Python docstrings and C/C++ Doxygen comments are detected accurately."""
    py_doc = [
        "def compute(",
        "    a: int,",
        "    b: int,",
        ") -> int:",
        '    """Add two integers."""',
        "    return a + b",
    ]
    insert_line, indent, has_doc = _find_python_body_insert(py_doc, start_line=1)
    assert insert_line == 5
    assert indent == "    "
    assert has_doc is True

    py_undoc = [
        "def compute(a: int, b: int) -> int:",
        "    return a + b",
    ]
    insert_line_u, indent_u, has_doc_u = _find_python_body_insert(py_undoc, start_line=1)
    assert insert_line_u == 2
    assert indent_u == "    "
    assert has_doc_u is False

    cpp_doc = [
        "/** @brief Adds values. */",
        "int add(int a, int b) { return a + b; }",
    ]
    assert _has_c_cpp_doc_comment(cpp_doc, start_line=2) is True
    assert _has_c_cpp_doc_comment(["/// triple slash", "int f();"], start_line=2) is True
    assert _has_c_cpp_doc_comment(["int f() { return 0; }"], start_line=1) is False


def test_formatters_strip_fences_and_indent() -> None:
    """Markdown code fences are stripped and docblocks match target indentation."""
    raw_doxy = "```cpp\n/**\n * @brief Computes sum.\n * @param a First.\n * @return Sum.\n */\n```"
    doxy = _format_doxygen(raw_doxy, indent="    ")
    assert doxy.startswith("    /**\n")
    assert doxy.endswith("    */")
    assert "```" not in doxy

    raw_py = '```python\n"""Compute sum.\n\nArgs:\n    a: First.\n"""\n```'
    gdoc = _format_google_docstring(raw_py, indent="    ")
    assert gdoc.startswith('    """Compute sum.')
    assert "    Args:" in gdoc
    assert "```" not in gdoc

    # Trailing echoed code after closing */ or """ is discarded cleanly.
    echoed_doxy = (
        "/**\n * @brief Packet header.\n */\n"
        "struct PacketHeader {\n    int id;\n};\n"
    )
    cleaned_doxy = _format_doxygen(echoed_doxy, indent="")
    assert cleaned_doxy == "/**\n * @brief Packet header.\n */"

    echoed_py = '"""Add two values."""\ndef add(a, b):\n    return a + b\n'
    cleaned_py = _format_google_docstring(echoed_py, indent="    ")
    assert cleaned_py == '    """Add two values."""'


def test_generate_docs_dry_run_creates_json_and_patch_without_modifying_source(
    tmp_path: Path,
) -> None:
    """Dry-run doc generation exports JSON + valid unified patch and leaves source untouched."""
    py_file = tmp_path / "math_ops.py"
    cpp_file = tmp_path / "ops.cpp"

    py_orig = (
        "def already_doc() -> None:\n"
        '    """Already documented."""\n'
        "    pass\n\n"
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n"
    )
    cpp_orig = (
        "/** @brief Existing doc. */\n"
        "void noop() {}\n\n"
        "int mul(int x, int y) {\n"
        "    return x * y;\n"
        "}\n"
    )
    py_file.write_text(py_orig, encoding="utf-8")
    cpp_file.write_text(cpp_orig, encoding="utf-8")

    assert main(["index", str(tmp_path)]) == 0

    def fake_llm(**kwargs: object) -> LLMResponse:
        user_prompt = str(kwargs["user_prompt"])
        if "Language: python" in user_prompt:
            content = '"""Add two integers.\n\nArgs:\n    a: First.\n    b: Second.\n\nReturns:\n    Sum.\n"""'
        else:
            content = "/**\n * @brief Multiply two integers.\n * @param x First.\n * @param y Second.\n * @return Product.\n */"
        return LLMResponse(
            content=content,
            backend="ollama",
            model="fake-3b",
            base_url="http://127.0.0.1:11434",
            prompt_eval_count=100,
            eval_count=30,
        )

    cfg = load_config(tmp_path, llm_model="fake-3b")
    res = generate_docs_for_repo(tmp_path, cfg=cfg, llm_fn=fake_llm)

    assert len(res.entries) == 2
    assert res.skipped_documented == 2
    assert res.docs_json_path.is_file()
    assert res.docs_patch_path.is_file()

    # Original source files must be completely untouched (dry-run).
    assert py_file.read_text(encoding="utf-8") == py_orig
    assert cpp_file.read_text(encoding="utf-8") == cpp_orig

    # Check JSON metadata and unified patch content.
    payload = json.loads(res.docs_json_path.read_text(encoding="utf-8"))
    assert payload["generated_count"] == 2
    assert payload["skipped_documented"] == 2
    styles = {e["name"]: e["style"] for e in payload["entries"]}
    assert styles == {"add": "google", "mul": "doxygen"}

    patch_text = res.docs_patch_path.read_text(encoding="utf-8")
    assert "--- a/math_ops.py" in patch_text
    assert "+++ b/math_ops.py" in patch_text
    assert "+    \"\"\"Add two integers." in patch_text
    assert "--- a/ops.cpp" in patch_text
    assert "+/**\n+ * @brief Multiply two integers." in patch_text


def test_cli_doc_missing_db_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`codelens doc` auto-indexes a fresh repo when graph.db does not exist yet."""
    rc = main(["doc", str(tmp_path)])
    captured = capsys.readouterr()
    assert rc == 0
    assert (tmp_path / ".codelens" / "graph.db").is_file()
    assert "Auto-indexing" in captured.err


def test_generate_docs_write_creates_timestamped_backup_and_applies_safely(
    tmp_path: Path,
) -> None:
    """`write=True` snapshots original files to a timestamped backup dir before modifying."""
    py_file = tmp_path / "calc.py"
    cpp_file = tmp_path / "calc.cpp"

    py_orig = "def square(x: int) -> int:\n    return x * x\n"
    cpp_orig = "int cube(int x) {\n    return x * x * x;\n}\n"
    py_file.write_text(py_orig, encoding="utf-8")
    cpp_file.write_text(cpp_orig, encoding="utf-8")

    assert main(["index", str(tmp_path)]) == 0

    def fake_llm(**kwargs: object) -> LLMResponse:
        user_prompt = str(kwargs["user_prompt"])
        if "Language: python" in user_prompt:
            content = '"""Return x squared."""'
        else:
            content = "/**\n * @brief Return x cubed.\n */"
        return LLMResponse(
            content=content,
            backend="ollama",
            model="fake-3b",
            base_url="http://127.0.0.1:11434",
            prompt_eval_count=80,
            eval_count=20,
        )

    cfg = load_config(tmp_path, llm_model="fake-3b")
    res = generate_docs_for_repo(tmp_path, cfg=cfg, write=True, llm_fn=fake_llm)

    assert sorted(res.written_files) == ["calc.cpp", "calc.py"]
    assert res.backup_dir is not None
    assert res.backup_dir.is_dir()

    # Backup directory holds byte-for-byte originals.
    assert (res.backup_dir / "calc.py").read_text(encoding="utf-8") == py_orig
    assert (res.backup_dir / "calc.cpp").read_text(encoding="utf-8") == cpp_orig

    # Target files now include the generated docstrings.
    py_new = py_file.read_text(encoding="utf-8")
    cpp_new = cpp_file.read_text(encoding="utf-8")
    assert '    """Return x squared."""\n' in py_new
    assert "/**\n * @brief Return x cubed.\n */\n" in cpp_new

    # JSON metadata records written files and backup location.
    payload = json.loads(res.docs_json_path.read_text(encoding="utf-8"))
    assert sorted(payload["written_files"]) == ["calc.cpp", "calc.py"]
    assert payload["backup_dir"] == str(res.backup_dir)


def test_upgrade_incomplete_replaces_existing_doc_instead_of_duplicating(
    tmp_path: Path,
) -> None:
    """`upgrade_incomplete=True` replaces minimal one-liner docs cleanly without duplicates."""
    py_file = tmp_path / "stream.py"
    py_file.write_text(
        "def validate_frame(frame_id: int) -> bool:\n"
        '    """Validate frame ID."""\n'
        "    return frame_id >= 0\n\n"
        "def complete_fn(x: int) -> int:\n"
        '    """Double x.\n\n'
        "    Args:\n"
        "        x: Input.\n\n"
        "    Returns:\n"
        "        Doubled value.\n"
        '    """\n'
        "    return x * 2\n",
        encoding="utf-8",
    )
    cpp_file = tmp_path / "hdr.cpp"
    cpp_file.write_text(
        "/** @brief Old short doc. */\n"
        "int scale(int v) {\n"
        "    return v * 2;\n"
        "}\n",
        encoding="utf-8",
    )
    assert main(["index", str(tmp_path)]) == 0

    def fake_llm(**kwargs: object) -> LLMResponse:
        up = str(kwargs["user_prompt"])
        if "Language: python" in up:
            content = (
                '"""Validate that frame_id is non-negative.\n\n'
                "Args:\n"
                "    frame_id: Frame identifier.\n\n"
                "Returns:\n"
                "    True if non-negative.\n"
                '"""'
            )
        else:
            content = (
                "/**\n"
                " * @brief Scale integer by 2.\n"
                " * @param v Input value.\n"
                " * @return Scaled value.\n"
                " */"
            )
        return LLMResponse(
            content=content,
            backend="ollama",
            model="fake-3b",
            base_url="http://127.0.0.1:11434",
        )

    cfg = load_config(tmp_path, llm_model="fake-3b")
    res = generate_docs_for_repo(
        tmp_path,
        cfg=cfg,
        upgrade_incomplete=True,
        write=True,
        llm_fn=fake_llm,
    )

    # Only incomplete symbols (validate_frame, scale) upgraded; complete_fn skipped.
    assert sorted(e.name for e in res.entries) == ["scale", "validate_frame"]
    assert res.skipped_documented == 1

    py_text = py_file.read_text(encoding="utf-8")
    assert "Validate frame ID." not in py_text
    assert py_text.count('"""Validate that frame_id is non-negative.') == 1

    cpp_text = cpp_file.read_text(encoding="utf-8")
    assert "Old short doc." not in cpp_text
    assert cpp_text.count("@param v") == 1


def test_write_aborts_on_invalid_python_syntax_without_touching_file(
    tmp_path: Path,
) -> None:
    """`apply_doc_entries` validates Python AST before writing so malformed output never damages code."""
    py_file = tmp_path / "safe.py"
    orig = "def ping() -> str:\n    return 'pong'\n"
    py_file.write_text(orig, encoding="utf-8")

    bad_entry = DocEntry(
        symbol_id="sym:safe.py:ping:1",
        file_path="safe.py",
        language="python",
        kind="function",
        name="ping",
        parent=None,
        start_line=1,
        end_line=2,
        style="google",
        insert_line=2,
        docstring='    """Broken """ quote here"""',
        has_existing_doc=False,
    )
    with pytest.raises(RuntimeError, match="Aborted --write"):
        apply_doc_entries(tmp_path, [bad_entry])

    # Original file must remain byte-for-byte intact.
    assert py_file.read_text(encoding="utf-8") == orig
