"""Deterministic Mermaid diagram and JSON/Markdown exporter from graph.db."""

from __future__ import annotations

from collections import defaultdict, deque
import json
import re
from pathlib import Path
from typing import Any

import networkx as nx

from codelens.ast_models import FlowEdge, FunctionFlow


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
    internal_only: bool = True,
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


def generate_structure_diagram(
    graph: nx.MultiDiGraph,
    path_prefix: str | None = None,
    with_deps: bool = False,
) -> str:
    """Generate a folder/file/symbol structure Mermaid `flowchart LR`.

    Groups files into subgraphs by directory and lists top-level symbols
    inside each file node. Dependency arrows are omitted by default to keep
    the diagram readable; pass `with_deps=True` to overlay internal links.
    """
    lines: list[str] = ["flowchart LR"]
    norm_prefix = path_prefix.strip("/") if path_prefix else None

    file_nodes: list[tuple[str, dict[str, Any]]] = []
    for nid, attrs in graph.nodes(data=True):
        if attrs.get("kind") != "file":
            continue
        fpath = attrs.get("file_path") or attrs.get("name") or ""
        if norm_prefix and not (fpath == norm_prefix or fpath.startswith(f"{norm_prefix}/")):
            continue
        file_nodes.append((nid, attrs))

    file_nodes.sort(key=lambda item: item[1].get("file_path") or "")
    if not file_nodes:
        lines.append('    empty["No matching files found"]')
        return "\n".join(lines)

    by_folder: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    included_file_ids: set[str] = set()
    for nid, attrs in file_nodes:
        fpath = attrs.get("file_path") or ""
        folder = str(Path(fpath).parent)
        if folder == ".":
            folder = "(root)"
        by_folder[folder].append((nid, attrs))
        included_file_ids.add(nid)

    for folder in sorted(by_folder.keys()):
        sg_id = _sanitize_id(f"dir_{folder}")
        lines.append(f'    subgraph {sg_id}["{_escape_label(folder)}"]')
        for nid, attrs in by_folder[folder]:
            fpath = attrs.get("file_path") or ""
            fname = Path(fpath).name
            m_id = _sanitize_id(nid)

            # Gather top-level symbols directly contained by this file
            top_syms: list[tuple[int, str]] = []
            for _, child_id, edge_attrs in graph.out_edges(nid, data=True):
                if edge_attrs.get("kind") != "CONTAINS":
                    continue
                c_attrs = graph.nodes[child_id]
                kind = c_attrs.get("kind")
                name = c_attrs.get("name") or ""
                sline = c_attrs.get("start_line") or 0
                if kind in ("class", "struct", "namespace"):
                    top_syms.append((sline, f"{kind} {name}"))
                elif kind == "function":
                    top_syms.append((sline, f"{name}()"))

            top_syms.sort(key=lambda x: x[0])
            if top_syms:
                summary = "<br/>".join(_escape_label(label) for _, label in top_syms)
                node_label = f"<b>{_escape_label(fname)}</b><br/>{summary}"
            else:
                node_label = f"<b>{_escape_label(fname)}</b>"

            lines.append(f'        {m_id}["{node_label}"]')
        lines.append("    end")

    if with_deps:
        dep_edges: set[tuple[str, str, str]] = set()
        for src, dst, attrs in graph.edges(data=True):
            kind = attrs.get("kind")
            if kind not in ("INCLUDES", "IMPORTS"):
                continue
            if src in included_file_ids and dst in included_file_ids:
                dep_edges.add((src, dst, kind))
        for src, dst, kind in sorted(dep_edges):
            edge_label = "include" if kind == "INCLUDES" else "import"
            lines.append(
                f"    {_sanitize_id(src)} -->|{edge_label}| {_sanitize_id(dst)}"
            )

    return "\n".join(lines)


def _contract_edges_by_nesting(
    flow: FunctionFlow,
    max_nesting: int,
) -> tuple[set[int], list[FlowEdge]]:
    """Filter steps to `depth < max_nesting` and contract bypassed edges."""
    kept = {idx for idx, step in enumerate(flow.steps) if step.depth < max_nesting}
    kept.update({-1, -2})

    adj: dict[int, list[tuple[int, str]]] = defaultdict(list)
    for edge in flow.edges:
        adj[edge.src].append((edge.dst, edge.label))

    contracted: list[FlowEdge] = []
    seen: set[tuple[int, int, str]] = set()
    for src in sorted(kept):
        if src == -2:
            continue
        for first_dst, first_label in adj.get(src, []):
            if first_dst in kept:
                key = (src, first_dst, first_label)
                if key not in seen:
                    seen.add(key)
                    contracted.append(FlowEdge(src=src, dst=first_dst, label=first_label))
                continue

            # BFS through omitted nested steps to find the next kept node(s)
            visited_omitted = {first_dst}
            queue = deque([first_dst])
            while queue:
                cur = queue.popleft()
                for nxt, _ in adj.get(cur, []):
                    if nxt in kept:
                        key = (src, nxt, first_label)
                        if key not in seen:
                            seen.add(key)
                            contracted.append(FlowEdge(src=src, dst=nxt, label=first_label))
                    elif nxt not in visited_omitted:
                        visited_omitted.add(nxt)
                        queue.append(nxt)

    return kept, contracted


def _render_flow_body(
    flow: FunctionFlow,
    prefix: str,
    indent: str,
    max_nesting: int | None = None,
) -> list[str]:
    """Render nodes and edges for one FunctionFlow with a unique ID prefix."""
    lines: list[str] = []
    start_label = _escape_label(f"{flow.symbol_name} ({flow.file_path}:{flow.start_line})")
    lines.append(f'{indent}{prefix}start(["{start_label}"])')

    if max_nesting is not None and max_nesting > 0 and flow.edges:
        kept, edges_to_render = _contract_edges_by_nesting(flow, max_nesting)
    else:
        kept = set(range(len(flow.steps))) | {-1, -2}
        edges_to_render = list(flow.edges)

    for idx, step in enumerate(flow.steps):
        if idx not in kept:
            continue
        step_id = f"{prefix}s{idx}"
        label = _escape_label(f"L{step.line}: {step.label}")
        if step.kind in ("branch", "loop"):
            lines.append(f'{indent}{step_id}{{"{label}"}}')
        else:
            lines.append(f'{indent}{step_id}["{label}"]')

    lines.append(f'{indent}{prefix}done(["End"])')

    def _node_name(idx: int) -> str:
        if idx == -1:
            return f"{prefix}start"
        if idx == -2:
            return f"{prefix}done"
        return f"{prefix}s{idx}"

    if edges_to_render:
        seen: set[tuple[int, int, str]] = set()
        for edge in edges_to_render:
            key = (edge.src, edge.dst, edge.label)
            if key in seen:
                continue
            seen.add(key)
            src_id = _node_name(edge.src)
            dst_id = _node_name(edge.dst)
            if edge.label:
                lines.append(f"{indent}{src_id} -->|{edge.label}| {dst_id}")
            else:
                lines.append(f"{indent}{src_id} --> {dst_id}")
    else:
        prev_id = f"{prefix}start"
        for idx in sorted(i for i in kept if i >= 0):
            step_id = f"{prefix}s{idx}"
            lines.append(f"{indent}{prev_id} --> {step_id}")
            prev_id = step_id
        lines.append(f"{indent}{prev_id} --> {prefix}done")

    return lines


def generate_control_flow_diagram(
    flow: FunctionFlow,
    max_nesting: int | None = None,
) -> str:
    """Generate a deterministic Mermaid `flowchart TD` for a single FunctionFlow."""
    lines: list[str] = ["flowchart TD"]
    lines.extend(_render_flow_body(flow, prefix="", indent="    ", max_nesting=max_nesting))
    return "\n".join(lines)


def generate_expanded_flow_diagram(
    graph: nx.MultiDiGraph,
    flows_by_id: dict[str, FunctionFlow],
    root_flow: FunctionFlow,
    depth: int = 1,
) -> str:
    """Generate a `flowchart TD` expanding called internal functions up to `depth` hops."""
    if depth <= 0:
        return generate_control_flow_diagram(
            root_flow,
            max_nesting=abs(depth) if depth < 0 else None,
        )

    root_id = f"sym:{root_flow.file_path}:{root_flow.symbol_name}:{root_flow.start_line}"
    if root_id not in flows_by_id:
        return generate_control_flow_diagram(root_flow)

    lines: list[str] = ["flowchart TD"]
    visited: dict[str, str] = {root_id: "f0_"}
    queue: deque[tuple[str, int]] = deque([(root_id, 0)])
    call_links: list[tuple[str, str]] = []

    while queue:
        cur_id, cur_depth = queue.popleft()
        cur_prefix = visited[cur_id]
        cur_flow = flows_by_id[cur_id]

        sg_title = _escape_label(f"{cur_flow.symbol_name} ({cur_flow.file_path}:{cur_flow.start_line})")
        lines.append(f'    subgraph {cur_prefix}box["{sg_title}"]')
        lines.extend(_render_flow_body(cur_flow, prefix=cur_prefix, indent="        "))
        lines.append("    end")

        if cur_depth >= depth or cur_id not in graph:
            continue

        for _, dst_id, attrs in sorted(
            graph.out_edges(cur_id, data=True),
            key=lambda e: (e[2].get("line") or 0, e[1]),
        ):
            if attrs.get("kind") != "CALLS" or dst_id not in flows_by_id:
                continue
            if dst_id not in visited:
                visited[dst_id] = f"f{len(visited)}_"
                queue.append((dst_id, cur_depth + 1))

            callee_prefix = visited[dst_id]
            call_line = attrs.get("line")
            callee_name = graph.nodes[dst_id].get("name") or ""
            # Match the call step node at call_line if available
            matched_step = next(
                (
                    f"{cur_prefix}s{idx}"
                    for idx, step in enumerate(cur_flow.steps)
                    if step.kind == "call" and step.line == call_line and callee_name in step.label
                ),
                f"{cur_prefix}start",
            )
            call_links.append((matched_step, f"{callee_prefix}start"))

    for src_node, dst_node in sorted(set(call_links)):
        lines.append(f"    {src_node} -.->|calls| {dst_node}")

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
