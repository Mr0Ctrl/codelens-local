"""Deterministic Mermaid diagram and JSON/Markdown exporter from graph.db."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import networkx as nx

from codelens.ast_models import FunctionFlow


def _sanitize_id(raw: str) -> str:
    """Convert an arbitrary node ID or path into a valid Mermaid identifier."""
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", raw)
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"n_{cleaned}"
    return cleaned


def _escape_label(text: str) -> str:
    """Escape characters that break Mermaid node labels."""
    return text.replace('"', "'").replace("\n", " ").strip()


def generate_class_diagram(graph: nx.MultiDiGraph) -> str:
    """Generate a deterministic Mermaid `classDiagram` from class/struct nodes."""
    lines: list[str] = ["classDiagram"]

    type_nodes = sorted(
        (
            (nid, attrs)
            for nid, attrs in graph.nodes(data=True)
            if attrs.get("kind") in ("class", "struct")
        ),
        key=lambda item: (item[1].get("file_path") or "", item[1].get("start_line") or 0),
    )

    if not type_nodes:
        lines.append('    note "No classes or structs found"')
        return "\n".join(lines)

    id_to_mermaid: dict[str, str] = {}
    used_names: dict[str, int] = {}

    for nid, attrs in type_nodes:
        base_name = _sanitize_id(attrs.get("name") or nid)
        count = used_names.get(base_name, 0)
        used_names[base_name] = count + 1
        m_name = base_name if count == 0 else f"{base_name}_{count}"
        id_to_mermaid[nid] = m_name

        lines.append(f"    class {m_name} {{")
        if attrs.get("kind") == "struct":
            lines.append("        <<struct>>")

        # Contained methods sorted by start_line
        methods: list[tuple[int, dict[str, Any]]] = []
        for _, child_id, edge_attrs in graph.out_edges(nid, data=True):
            if edge_attrs.get("kind") != "CONTAINS":
                continue
            child_attrs = graph.nodes[child_id]
            if child_attrs.get("kind") == "method":
                methods.append((child_attrs.get("start_line") or 0, child_attrs))

        for _, m_attrs in sorted(methods, key=lambda x: x[0]):
            params = ", ".join(m_attrs.get("parameters") or [])
            ret = f" {m_attrs['return_type']}" if m_attrs.get("return_type") else ""
            lines.append(f"        +{m_attrs['name']}({params}){ret}")

        lines.append("    }")

    # Inheritance edges
    inherit_edges: list[tuple[str, str]] = []
    for src, dst, attrs in graph.edges(data=True):
        if attrs.get("kind") != "INHERITS":
            continue
        src_name = id_to_mermaid.get(src)
        if src_name is None:
            continue
        if dst in id_to_mermaid:
            dst_name = id_to_mermaid[dst]
        else:
            dst_name = _sanitize_id(graph.nodes[dst].get("name") or dst)
        inherit_edges.append((dst_name, src_name))

    for parent_name, child_name in sorted(set(inherit_edges)):
        lines.append(f"    {parent_name} <|-- {child_name}")

    return "\n".join(lines)


def generate_dependency_flowchart(
    graph: nx.MultiDiGraph,
    internal_only: bool = False,
) -> str:
    """Generate a deterministic Mermaid `flowchart LR` for #include/import edges."""
    lines: list[str] = ["flowchart LR"]

    dep_edges: list[tuple[str, str, str]] = []
    nodes_used: set[str] = set()

    for src, dst, attrs in graph.edges(data=True):
        kind = attrs.get("kind")
        if kind not in ("INCLUDES", "IMPORTS"):
            continue
        dst_kind = graph.nodes[dst].get("kind")
        if internal_only and dst_kind != "file":
            continue
        dep_edges.append((src, dst, kind))
        nodes_used.add(src)
        nodes_used.add(dst)

    if not dep_edges:
        lines.append('    empty["No dependency edges found"]')
        return "\n".join(lines)

    for nid in sorted(nodes_used):
        attrs = graph.nodes[nid]
        m_id = _sanitize_id(nid)
        label = _escape_label(attrs.get("name") or nid)
        if attrs.get("kind") == "file":
            lines.append(f'    {m_id}["{label}"]')
        else:
            lines.append(f'    {m_id}(["{label}"])')

    for src, dst, kind in sorted(set(dep_edges)):
        src_id = _sanitize_id(src)
        dst_id = _sanitize_id(dst)
        edge_label = "include" if kind == "INCLUDES" else "import"
        lines.append(f"    {src_id} -->|{edge_label}| {dst_id}")

    return "\n".join(lines)


def generate_control_flow_diagram(flow: FunctionFlow) -> str:
    """Generate a deterministic Mermaid `flowchart TD` for a single FunctionFlow."""
    lines: list[str] = ["flowchart TD"]
    start_label = _escape_label(f"{flow.symbol_name} ({flow.file_path}:{flow.start_line})")
    lines.append(f'    start(["{start_label}"])')

    for idx, step in enumerate(flow.steps):
        step_id = f"s{idx}"
        label = _escape_label(f"L{step.line}: {step.label}")
        if step.kind in ("branch", "loop"):
            lines.append(f'    {step_id}{{"{label}"}}')
        else:
            lines.append(f'    {step_id}["{label}"]')

    lines.append('    done(["End"])')

    def _node_name(idx: int) -> str:
        if idx == -1:
            return "start"
        if idx == -2:
            return "done"
        return f"s{idx}"

    if flow.edges:
        seen: set[tuple[int, int, str]] = set()
        for edge in flow.edges:
            key = (edge.src, edge.dst, edge.label)
            if key in seen:
                continue
            seen.add(key)
            src_id = _node_name(edge.src)
            dst_id = _node_name(edge.dst)
            if edge.label:
                lines.append(f"    {src_id} -->|{edge.label}| {dst_id}")
            else:
                lines.append(f"    {src_id} --> {dst_id}")
    else:
        prev_id = "start"
        for idx in range(len(flow.steps)):
            step_id = f"s{idx}"
            lines.append(f"    {prev_id} --> {step_id}")
            prev_id = step_id
        lines.append(f"    {prev_id} --> done")

    return "\n".join(lines)


def format_diagram_output(
    diagram_type: str,
    mermaid_text: str,
    output_format: str = "mermaid",
    title: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> str:
    """Format a Mermaid diagram as raw Mermaid, Markdown, or JSON."""
    if output_format == "mermaid":
        return mermaid_text

    if output_format == "md":
        heading = title or f"CodeLens Diagram ({diagram_type})"
        return f"# {heading}\n\n```mermaid\n{mermaid_text}\n```\n"

    if output_format == "json":
        payload: dict[str, Any] = {
            "diagram_type": diagram_type,
            "mermaid": mermaid_text,
        }
        if metadata:
            payload["metadata"] = metadata
        return json.dumps(payload, indent=2)

    raise ValueError(f"Unsupported output format: {output_format!r}")
