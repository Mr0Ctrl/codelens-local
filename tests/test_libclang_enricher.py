"""Tests for optional libclang enrichment using compile_commands.json."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codelens.graph_store import build_graph
from codelens.parsers.c_cpp_parser import parse_c_cpp_file
from codelens.parsers.libclang_enricher import (
    _ensure_libclang_loaded,
    enrich_parsed_files,
)


def test_libclang_enrichment_without_compile_commands_falls_back(tmp_path: Path) -> None:
    """When compile_commands.json is absent, enrich_parsed_files returns inputs unchanged."""
    src = tmp_path / "main.cpp"
    src.write_text("int add(int a, int b) { return a + b; }\n", encoding="utf-8")
    parsed = [parse_c_cpp_file(src, language="cpp", display_path="main.cpp")]

    enriched, used = enrich_parsed_files(tmp_path, parsed)
    assert used is False
    assert enriched == parsed


def test_libclang_resolves_overloads_macros_and_include_paths(tmp_path: Path) -> None:
    """Real libclang resolves -I includes, C++ overloads, and macro-generated functions."""
    if _ensure_libclang_loaded() is None:
        pytest.skip("libclang is not installed in this environment")
    inc_dir = tmp_path / "include" / "sub"
    inc_dir.mkdir(parents=True)
    header = inc_dir / "math_ops.hpp"
    header.write_text(
        "#pragma once\n"
        "inline int scale(int x) { return x * 2; }\n"
        "inline double scale(double x) { return x * 2.5; }\n",
        encoding="utf-8",
    )

    src = tmp_path / "main.cpp"
    src.write_text(
        '#include "sub/math_ops.hpp"\n'
        "#define MAKE_HANDLER(name) int handle_##name() { return 1; }\n"
        "MAKE_HANDLER(telemetry)\n"
        "double run() {\n"
        "    return scale(3.5);\n"
        "}\n",
        encoding="utf-8",
    )

    compile_commands = [
        {
            "directory": str(tmp_path),
            "command": f"clang++ -std=c++17 -Iinclude -c {src} -o main.o",
            "file": str(src),
        }
    ]
    (tmp_path / "compile_commands.json").write_text(
        json.dumps(compile_commands), encoding="utf-8"
    )

    parsed = [
        parse_c_cpp_file(header, language="cpp", display_path="include/sub/math_ops.hpp"),
        parse_c_cpp_file(src, language="cpp", display_path="main.cpp"),
    ]
    enriched, used = enrich_parsed_files(tmp_path, parsed)
    assert used is True

    main_pf = next(pf for pf in enriched if pf.file_path == "main.cpp")

    # 1. Include path resolved via -Iinclude to exact repo-relative path
    assert main_pf.imports[0].target == "include/sub/math_ops.hpp"

    # 2. Macro-expanded function discovered by libclang
    sym_names = {s.name for s in main_pf.symbols}
    assert "handle_telemetry" in sym_names

    # 3. Overloaded scale(3.5) resolved specifically to double scale(double) on line 3
    scale_call = next(c for c in main_pf.calls if c.callee_name == "scale")
    assert scale_call.callee_file == "include/sub/math_ops.hpp"
    assert scale_call.callee_line == 3

    # 4. Graph CALLS edge points to the exact overload node (line 3, not line 2)
    graph = build_graph(enriched)
    assert graph.has_edge(
        "sym:main.cpp:run:4",
        "sym:include/sub/math_ops.hpp:scale:3",
    )
    assert not graph.has_edge(
        "sym:main.cpp:run:4",
        "sym:include/sub/math_ops.hpp:scale:2",
    )
