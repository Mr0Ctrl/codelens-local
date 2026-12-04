"""Tests for call-graph (CALLS) and control-flow extraction."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codelens.cli import main
from codelens.graph_store import load_flows_db, load_graph_db, query_k_hop, save_graph_db
from codelens.parsers.c_cpp_parser import parse_c_cpp_source
from codelens.parsers.python_parser import parse_python_source


def test_python_calls_and_control_flow_extraction() -> None:
    """Extracts Python function calls and ordered control-flow steps."""
    source = """\
def validate(x: int) -> bool:
    return x > 0

def process(items: list[int]) -> int:
    total = 0
    for item in items:
        if validate(item):
            total += item
    return total
"""
    parsed = parse_python_source(source, file_path="app.py")

    assert [(c.caller_name, c.callee_name, c.line) for c in parsed.calls] == [
        ("process", "validate", 7),
    ]

    process_flow = next(f for f in parsed.flows if f.symbol_name == "process")
    assert [(s.kind, s.line) for s in process_flow.steps] == [
        ("loop", 6),
        ("branch", 7),
        ("call", 7),
        ("return", 9),
    ]
    assert process_flow.steps[0].label == "for item in items"
    assert process_flow.steps[2].label == "call validate()"


def test_cpp_calls_and_control_flow_extraction() -> None:
    """Extracts C++ method/function calls and ordered control-flow steps."""
    source = """\
int checksum(int v) { return v ^ 0xFF; }

class Pipeline {
public:
    int run(int n) {
        if (n <= 0) {
            return 0;
        }
        for (int i = 0; i < n; ++i) {
            checksum(i);
        }
        return n;
    }
};
"""
    parsed = parse_c_cpp_source(source, language="cpp", file_path="pipe.cpp")

    assert [(c.caller_name, c.callee_name, c.line) for c in parsed.calls] == [
        ("Pipeline::run", "checksum", 10),
    ]

    run_flow = next(f for f in parsed.flows if f.symbol_name == "Pipeline::run")
    assert [s.kind for s in run_flow.steps] == [
        "branch",
        "return",
        "loop",
        "call",
        "return",
    ]


def test_graph_store_persists_calls_edges_and_flows(tmp_path: Path) -> None:
    """Graph store resolves CALLS edges and persists control-flow sequences."""
    py_file = parse_python_source(
        "def leaf() -> int:\n    return 1\n\ndef root() -> int:\n    return leaf()\n",
        file_path="mod.py",
    )
    db_path = tmp_path / ".codelens" / "graph.db"
    stats = save_graph_db(db_path, [py_file])

    assert stats.edge_counts_by_kind["CALLS"] == 1

    graph = load_graph_db(db_path)
    res = query_k_hop(graph, "leaf", hops=1)
    assert any(
        e["src"] == "sym:mod.py:root:4"
        and e["dst"] == "sym:mod.py:leaf:1"
        and e["kind"] == "CALLS"
        for e in res["edges"]
    )

    flows = load_flows_db(db_path, symbol_name="root")
    assert len(flows) == 1
    assert flows[0].steps[0].kind == "return"
    assert flows[0].steps[1].label == "call leaf()"


def test_cli_index_and_flow_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`codelens index` + `codelens flow` end-to-end on a C and Python repo."""
    (tmp_path / "calc.c").write_text(
        "int helper(int x) { return x + 1; }\n"
        "int compute(int v) {\n"
        "    if (v > 0) { return helper(v); }\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )

    rc_index = main(["index", str(tmp_path), "--json"])
    idx_out = json.loads(capsys.readouterr().out)
    assert rc_index == 0
    assert idx_out["edge_counts_by_kind"]["CALLS"] == 1

    rc_flow = main(["flow", str(tmp_path), "--symbol", "compute", "--json"])
    flow_out = json.loads(capsys.readouterr().out)
    assert rc_flow == 0
    assert len(flow_out) == 1
    assert flow_out[0]["symbol_name"] == "compute"
    assert [s["kind"] for s in flow_out[0]["steps"]] == [
        "branch",
        "return",
        "call",
        "return",
    ]
