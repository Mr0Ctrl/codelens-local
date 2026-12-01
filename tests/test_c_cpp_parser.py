"""Tests for the Tree-Sitter C/C++ AST extractor and `codelens symbols`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codelens.cli import main
from codelens.parsers.c_cpp_parser import parse_c_cpp_source


def test_parse_c_functions_structs_and_includes() -> None:
    """Extracts C #include directives, structs, declarations, and definitions."""
    source = """\
#include <stdio.h>
#include "buffer.h"

struct RingBuffer {
    int head;
    int tail;
};

int init_buffer(struct RingBuffer *buf, int size);

const char *buffer_name(void) {
    return "ring";
}
"""
    parsed = parse_c_cpp_source(source, language="c", file_path="buffer.c")

    assert parsed.language == "c"
    assert [(i.kind, i.target, i.line) for i in parsed.imports] == [
        ("include", "stdio.h", 1),
        ("include", "buffer.h", 2),
    ]

    by_name = {s.name: s for s in parsed.symbols}
    assert set(by_name.keys()) == {"RingBuffer", "init_buffer", "buffer_name"}

    rb = by_name["RingBuffer"]
    assert rb.kind == "struct"
    assert rb.start_line == 4
    assert rb.end_line == 7

    init_fn = by_name["init_buffer"]
    assert init_fn.kind == "function"
    assert init_fn.return_type == "int"
    assert init_fn.parameters == ["struct RingBuffer *buf", "int size"]

    name_fn = by_name["buffer_name"]
    assert name_fn.kind == "function"
    assert name_fn.return_type == "const char *"
    assert name_fn.parameters == ["void"]


def test_parse_cpp_namespaces_classes_methods_and_bases() -> None:
    """Extracts C++ namespaces, classes, bases, inline and out-of-line methods."""
    source = """\
#include <vector>
#include "handler.hpp"

namespace net {
class Handler : public BaseHandler, private Mixin {
public:
    void process(const Packet& p);
    int status(int code) const { return code; }
};

void Handler::process(const Packet& p) {}
}

int helper(int a, int b) { return a + b; }
"""
    parsed = parse_c_cpp_source(source, language="cpp", file_path="handler.cpp")

    assert [(i.kind, i.target, i.line) for i in parsed.imports] == [
        ("include", "vector", 1),
        ("include", "handler.hpp", 2),
    ]

    symbols = [(s.kind, s.parent, s.name) for s in parsed.symbols]
    assert ("namespace", None, "net") in symbols
    assert ("class", "net", "Handler") in symbols
    assert ("method", "net::Handler", "process") in symbols
    assert ("method", "net::Handler", "status") in symbols
    assert ("function", None, "helper") in symbols

    handler_cls = next(s for s in parsed.symbols if s.name == "Handler")
    assert handler_cls.bases == ["BaseHandler", "Mixin"]


def test_cli_symbols_with_c_and_cpp_repo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`codelens symbols` extracts C, C++, and Python files together."""
    (tmp_path / "main.c").write_text(
        '#include <stdint.h>\nint add(int x, int y) { return x + y; }\n',
        encoding="utf-8",
    )
    (tmp_path / "engine.hpp").write_text(
        "class Engine { public: void start(); };\n",
        encoding="utf-8",
    )

    exit_code = main(["symbols", str(tmp_path), "--json"])
    out = capsys.readouterr().out
    assert exit_code == 0

    data = json.loads(out)
    by_file = {item["file_path"]: item for item in data}
    assert set(by_file.keys()) == {"engine.hpp", "main.c"}
    assert by_file["main.c"]["language"] == "c"
    assert by_file["main.c"]["symbols"][0]["name"] == "add"
    assert by_file["engine.hpp"]["language"] == "cpp"
    assert [s["name"] for s in by_file["engine.hpp"]["symbols"]] == ["Engine", "start"]
