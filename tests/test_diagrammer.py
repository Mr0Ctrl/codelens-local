"""Tests for deterministic Mermaid, Markdown, and JSON diagram export."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codelens.cli import main
from codelens.diagrammer import (
    generate_class_diagram,
    generate_control_flow_diagram,
    generate_dependency_flowchart,
    generate_structure_diagram,
)
from codelens.graph_store import build_graph
from codelens.parsers.c_cpp_parser import parse_c_cpp_source
from codelens.parsers.python_parser import parse_python_source


def test_generate_class_diagram_with_struct_and_inheritance() -> None:
    """Generates Mermaid classDiagram with structs, methods, and inheritance."""
    parsed = [
        parse_c_cpp_source(
            "struct Packet { int id; };\n"
            "class Base { public: virtual int size() const = 0; };\n"
            "class Telemetry : public Base {\n"
            "public:\n"
            "    int size() const { return 64; }\n"
            "};\n",
            language="cpp",
            file_path="telemetry.hpp",
        )
    ]
    graph = build_graph(parsed)
    mmd = generate_class_diagram(graph)

    assert mmd.startswith("classDiagram")
    assert "<<struct>>" in mmd
    assert "class Telemetry {" in mmd
    assert "+size() int" in mmd
    assert "Base <|-- Telemetry" in mmd


def test_generate_dependency_flowchart_internal_and_all() -> None:
    """Generates Mermaid flowchart LR for #include/import edges."""
    parsed = [
        parse_c_cpp_source("", language="cpp", file_path="include/core.hpp"),
        parse_c_cpp_source(
            '#include "core.hpp"\n#include <vector>\n',
            language="cpp",
            file_path="src/main.cpp",
        ),
    ]
    graph = build_graph(parsed)

    mmd_all = generate_dependency_flowchart(graph, internal_only=False)
    assert mmd_all.startswith("flowchart LR")
    assert "-->|include|" in mmd_all
    assert "vector" in mmd_all

    mmd_internal = generate_dependency_flowchart(graph, internal_only=True)
    assert "vector" not in mmd_internal
    assert "include/core.hpp" in mmd_internal


def test_generate_control_flow_diagram() -> None:
    """Generates Mermaid flowchart TD with True/False branches for if/else."""
    parsed = parse_python_source(
        "def check(x: int) -> int:\n"
        "    if x > 0:\n"
        "        return x\n"
        "    else:\n"
        "        return -x\n",
        file_path="check.py",
    )
    mmd = generate_control_flow_diagram(parsed.flows[0])
    assert mmd.startswith("flowchart TD")
    assert '{"L2: if x > 0"}' in mmd
    assert '["L3: return x"]' in mmd
    assert '["L5: return -x"]' in mmd
    assert "start --> s0" in mmd
    assert "s0 -->|True| s1" in mmd
    assert "s0 -->|False| s2" in mmd
    assert "s1 --> done" in mmd
    assert "s2 --> done" in mmd


def test_cli_diagram_formats_and_file_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`codelens diagram` exports mermaid, md, and json formats and writes --out."""
    (tmp_path / "app.py").write_text(
        "class Worker:\n"
        "    def run(self, n: int) -> int:\n"
        "        if n > 0:\n"
        "            return n\n"
        "        return 0\n",
        encoding="utf-8",
    )
    assert main(["index", str(tmp_path)]) == 0
    capsys.readouterr()

    # 1. Class diagram as Markdown written to --out
    out_md = tmp_path / ".codelens" / "class.md"
    assert (
        main(["diagram", str(tmp_path), "--type", "class", "--format", "md", "--out", str(out_md)])
        == 0
    )
    capsys.readouterr()
    md_text = out_md.read_text(encoding="utf-8")
    assert "# UML Class Diagram" in md_text
    assert "```mermaid\nclassDiagram" in md_text

    # 2. Control-flow diagram as JSON
    assert (
        main(["diagram", str(tmp_path), "--type", "flow", "--symbol", "run", "--format", "json"])
        == 0
    )
    flow_json = json.loads(capsys.readouterr().out)
    assert flow_json["diagram_type"] == "flow"
    assert flow_json["mermaid"].startswith("flowchart TD")
    assert flow_json["metadata"]["symbol"] == "Worker::run"

    # 3. Missing --symbol for flow returns 1
    assert main(["diagram", str(tmp_path), "--type", "flow"]) == 1
    assert "Error:" in capsys.readouterr().err


def test_generate_structure_diagram_with_and_without_deps(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Generates folder/file/symbol structure diagram cleanly, with optional --with-deps."""
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "pkg" / "core.py").write_text(
        "def helper() -> int:\n    return 1\n", encoding="utf-8"
    )
    (tmp_path / "src" / "app.py").write_text(
        "from pkg.core import helper\n\ndef run() -> int:\n    return helper()\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "test_app.py").write_text(
        "def test_ok() -> None:\n    pass\n", encoding="utf-8"
    )

    assert main(["index", str(tmp_path)]) == 0
    capsys.readouterr()

    # Filtered to src without dependency arrows
    assert main(["diagram", str(tmp_path), "--type", "structure", "--path", "src"]) == 0
    out_clean = capsys.readouterr().out
    assert "subgraph " in out_clean
    assert "src/pkg" in out_clean
    assert "core.py" in out_clean
    assert "helper()" in out_clean
    assert "test_app.py" not in out_clean
    assert "-->|import|" not in out_clean

    # With --with-deps overlays internal import arrow
    assert main(
        [
            "diagram",
            str(tmp_path),
            "--type",
            "structure",
            "--path",
            "src",
            "--with-deps",
        ]
    ) == 0
    out_deps = capsys.readouterr().out
    assert "-->|import|" in out_deps


def test_flow_diagram_positive_and_negative_depth(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--depth > 0 expands called functions; --depth < 0 caps nesting depth."""
    (tmp_path / "pipeline.py").write_text(
        "def leaf(v: int) -> int:\n"
        "    return v + 1\n\n"
        "def outer(flag: bool, x: int) -> int:\n"
        "    if flag:\n"
        "        if x > 0:\n"
        "            return leaf(x)\n"
        "    return 0\n",
        encoding="utf-8",
    )
    assert main(["index", str(tmp_path)]) == 0
    capsys.readouterr()

    # Positive depth=1 expands leaf() inside its own subgraph
    assert (
        main(["diagram", str(tmp_path), "--type", "flow", "--symbol", "outer", "--depth", "1"])
        == 0
    )
    out_pos = capsys.readouterr().out
    assert "subgraph f0_box" in out_pos
    assert "subgraph f1_box" in out_pos
    assert "-.->|calls| f1_start" in out_pos

    # Negative depth=-1 keeps only depth 0 (outer `if flag` and `return 0`), collapsing inner `if x > 0`
    assert (
        main(["diagram", str(tmp_path), "--type", "flow", "--symbol", "outer", "--depth", "-1"])
        == 0
    )
    out_neg = capsys.readouterr().out
    assert "if flag" in out_neg
    assert "if x > 0" not in out_neg
    assert "return 0" in out_neg


def test_diagram_auto_init_default_structure_and_auto_output_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`codelens diagram` auto-indexes, defaults to structure, and `-o` builds default filename."""
    (tmp_path / "mod.py").write_text(
        "def run() -> int:\n    return 42\n", encoding="utf-8"
    )

    # Fresh repo without prior `codelens index`: defaults to structure and saves to .codelens/diagrams/structure.mmd
    assert main(["diagram", str(tmp_path), "-o"]) == 0
    captured = capsys.readouterr()
    assert "Auto-indexing" in captured.err
    auto_struct = tmp_path / ".codelens" / "diagrams" / "structure.mmd"
    assert auto_struct.is_file()
    assert "mod.py" in auto_struct.read_text(encoding="utf-8")

    # Flow diagram with -F md and bare -o writes .codelens/diagrams/flow_run.md
    assert main(["diagram", str(tmp_path), "-t", "flow", "-s", "run", "-F", "md", "-o"]) == 0
    auto_flow = tmp_path / ".codelens" / "diagrams" / "flow_run.md"
    assert auto_flow.is_file()
    assert "```mermaid" in auto_flow.read_text(encoding="utf-8")
