"""Tests for SQLite + NetworkX graph persistence and k-hop queries."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codelens.cli import main
from codelens.graph_store import load_graph_db, query_k_hop, save_graph_db
from codelens.parsers.c_cpp_parser import parse_c_cpp_source
from codelens.parsers.python_parser import parse_python_source


def test_save_and_load_graph_db_with_contains_includes_imports_and_inherits(
    tmp_path: Path,
) -> None:
    """Graph store persists files, symbols, and all structural edge types."""
    cpp_header = parse_c_cpp_source(
        "class BasePacket { public: virtual int size() const = 0; };\n",
        language="cpp",
        file_path="include/base.hpp",
    )
    cpp_impl = parse_c_cpp_source(
        '#include "base.hpp"\n'
        '#include <vector>\n'
        "class TelemetryPacket : public BasePacket {\n"
        "public:\n"
        "    int size() const { return 64; }\n"
        "};\n",
        language="cpp",
        file_path="src/telemetry.cpp",
    )
    py_mod = parse_python_source(
        "import os\n\nclass Runner:\n    def run(self) -> None:\n        pass\n",
        file_path="scripts/runner.py",
    )

    db_path = tmp_path / ".codelens" / "graph.db"
    stats = save_graph_db(db_path, [cpp_header, cpp_impl, py_mod])

    assert db_path.is_file()
    assert stats.file_count == 3
    assert stats.edge_counts_by_kind["CONTAINS"] >= 5
    assert stats.edge_counts_by_kind["INCLUDES"] == 2
    assert stats.edge_counts_by_kind["IMPORTS"] == 1
    assert stats.edge_counts_by_kind["INHERITS"] == 1

    loaded = load_graph_db(db_path)
    assert loaded.number_of_nodes() == stats.node_count
    assert loaded.number_of_edges() == stats.edge_count

    # Verify internal include resolved to file:include/base.hpp and external to ext:header:vector
    out_edges = [
        (dst, attrs["kind"])
        for _, dst, attrs in loaded.out_edges("file:src/telemetry.cpp", data=True)
    ]
    assert ("file:include/base.hpp", "INCLUDES") in out_edges
    assert ("ext:header:vector", "INCLUDES") in out_edges


def test_query_k_hop_finds_inheritance_and_file_neighbors(tmp_path: Path) -> None:
    """k-hop query expands neighbors across CONTAINS and INHERITS edges."""
    parsed = [
        parse_c_cpp_source(
            "class Base {};\nclass Derived : public Base { public: void work() {} };\n",
            language="cpp",
            file_path="app.cpp",
        )
    ]
    db_path = tmp_path / ".codelens" / "graph.db"
    save_graph_db(db_path, parsed)
    graph = load_graph_db(db_path)

    res = query_k_hop(graph, "Derived", hops=1)
    assert len(res["seeds"]) == 1
    node_names = {n["name"] for n in res["nodes"]}
    assert {"app.cpp", "Derived", "Base", "work"} <= node_names
    edge_kinds = {e["kind"] for e in res["edges"]}
    assert {"CONTAINS", "INHERITS"} <= edge_kinds


def test_cli_index_and_graph_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`codelens index` creates .codelens/graph.db and `codelens graph` queries it."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "core.py").write_text(
        "class Engine:\n    def start(self) -> None:\n        pass\n",
        encoding="utf-8",
    )
    (tmp_path / "app.py").write_text(
        "from pkg.core import Engine\n\ndef main() -> None:\n    pass\n",
        encoding="utf-8",
    )

    rc_index = main(["index", str(tmp_path), "--json"])
    out_index = json.loads(capsys.readouterr().out)
    assert rc_index == 0
    assert out_index["file_count"] == 2
    assert (tmp_path / ".codelens" / "graph.db").is_file()

    rc_graph = main(["graph", str(tmp_path), "--query", "core.py", "--hops", "1", "--json"])
    out_graph = json.loads(capsys.readouterr().out)
    assert rc_graph == 0
    assert out_graph["seeds"] == ["file:pkg/core.py"]
    assert any(
        e["src"] == "file:app.py" and e["dst"] == "file:pkg/core.py" and e["kind"] == "IMPORTS"
        for e in out_graph["edges"]
    )


def test_cli_graph_missing_db_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`codelens graph` returns 1 when .codelens/graph.db does not exist."""
    rc = main(["graph", str(tmp_path)])
    err = capsys.readouterr().err
    assert rc == 1
    assert "Error:" in err


def test_cli_graph_and_diagram_exclude_external_by_default(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`graph` and `diagram --type deps` omit external nodes unless `--include-external`."""
    (tmp_path / "lib.py").write_text("def helper() -> None:\n    pass\n", encoding="utf-8")
    (tmp_path / "app.py").write_text(
        "import json\nfrom lib import helper\n\ndef run() -> None:\n    helper()\n",
        encoding="utf-8",
    )
    assert main(["index", str(tmp_path)]) == 0
    capsys.readouterr()

    # Default graph query omits ext:module:json
    assert main(["graph", str(tmp_path), "--query", "app.py", "--hops", "1", "--json"]) == 0
    g_default = json.loads(capsys.readouterr().out)
    assert all(not n["id"].startswith("ext:") for n in g_default["nodes"])

    # --include-external includes ext:module:json
    assert (
        main(
            [
                "graph",
                str(tmp_path),
                "--query",
                "app.py",
                "--hops",
                "1",
                "--include-external",
                "--json",
            ]
        )
        == 0
    )
    g_ext = json.loads(capsys.readouterr().out)
    assert any(n["id"] == "ext:module:json" for n in g_ext["nodes"])

    # Default diagram --type deps omits ext:module:json
    assert main(["diagram", str(tmp_path), "--type", "deps"]) == 0
    d_default = capsys.readouterr().out
    assert "json" not in d_default
    assert "lib.py" in d_default

    # --include-external includes ext:module:json
    assert main(["diagram", str(tmp_path), "--type", "deps", "--include-external"]) == 0
    d_ext = capsys.readouterr().out
    assert "json" in d_ext


def test_init_py_relative_and_submodule_imports_resolve(tmp_path: Path) -> None:
    """Resolves `from . import submod`, `from .core import X`, `from .. import Y`, and `from pkg import submod`."""
    (tmp_path / "pkg" / "sub").mkdir(parents=True)
    (tmp_path / "pkg" / "core.py").write_text("class Engine:\n    pass\n", encoding="utf-8")
    (tmp_path / "pkg" / "utils.py").write_text("def util() -> None:\n    pass\n", encoding="utf-8")
    (tmp_path / "pkg" / "__init__.py").write_text(
        "from .core import Engine\nfrom . import utils\n",
        encoding="utf-8",
    )
    (tmp_path / "pkg" / "sub" / "worker.py").write_text(
        "from ..utils import util\n",
        encoding="utf-8",
    )
    (tmp_path / "app.py").write_text(
        "from pkg import utils, Engine\n",
        encoding="utf-8",
    )

    assert main(["index", str(tmp_path)]) == 0
    graph = load_graph_db(tmp_path / ".codelens" / "graph.db")

    init_edges = {
        dst
        for _, dst, attrs in graph.out_edges("file:pkg/__init__.py", data=True)
        if attrs["kind"] == "IMPORTS"
    }
    assert init_edges == {"file:pkg/core.py", "file:pkg/utils.py"}

    worker_edges = {
        dst
        for _, dst, attrs in graph.out_edges("file:pkg/sub/worker.py", data=True)
        if attrs["kind"] == "IMPORTS"
    }
    assert worker_edges == {"file:pkg/utils.py"}

    app_edges = {
        dst
        for _, dst, attrs in graph.out_edges("file:app.py", data=True)
        if attrs["kind"] == "IMPORTS"
    }
    assert app_edges == {"file:pkg/utils.py", "file:pkg/__init__.py"}
