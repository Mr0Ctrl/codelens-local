"""NetworkX k-hop neighborhood and symbol lookup queries."""

from __future__ import annotations

from collections import deque
from typing import Any

import networkx as nx


def find_matching_nodes(graph: nx.MultiDiGraph, query: str) -> list[str]:
    """Find node IDs matching an exact ID, symbol name, or file path/basename."""
    if query in graph:
        return [query]

    normalized_query = query.lstrip("./")
    matches: list[str] = []
    for node_id, attrs in graph.nodes(data=True):
        kind = attrs.get("kind")
        name = attrs.get("name") or ""
        if kind == "file":
            file_path = attrs.get("file_path") or name
            if file_path == normalized_query or file_path.endswith(f"/{normalized_query}"):
                matches.append(node_id)
            continue

        parent = attrs.get("parent")
        qual = f"{parent}::{name}" if parent else name
        if query in (name, qual):
            matches.append(node_id)
    return sorted(matches)


def query_k_hop(
    graph: nx.MultiDiGraph,
    query: str,
    hops: int = 1,
    include_external: bool = False,
) -> dict[str, Any]:
    """Return the k-hop undirected neighborhood around matching nodes.

    External nodes (`external_module`, `external_header`, `external_type`,
    `external_function`) are omitted by default unless `include_external=True`.
    """
    if hops < 0:
        raise ValueError("hops must be >= 0")

    seeds = find_matching_nodes(graph, query)
    visited: set[str] = set(seeds)
    queue: deque[tuple[str, int]] = deque((seed, 0) for seed in seeds)

    while queue:
        current, depth = queue.popleft()
        if depth >= hops:
            continue
        neighbors = set(graph.successors(current)) | set(graph.predecessors(current))
        for nbr in sorted(neighbors):
            if nbr in visited:
                continue
            nbr_kind = graph.nodes[nbr].get("kind") or ""
            if not include_external and nbr_kind.startswith("external_"):
                continue
            visited.add(nbr)
            queue.append((nbr, depth + 1))

    nodes_payload = [
        {"id": nid, **graph.nodes[nid]}
        for nid in sorted(visited)
    ]
    edges_payload = [
        {
            "src": src,
            "dst": dst,
            "kind": attrs["kind"],
            "file_path": attrs.get("file_path"),
            "line": attrs.get("line"),
        }
        for src, dst, attrs in graph.edges(data=True)
        if src in visited and dst in visited
    ]

    return {
        "query": query,
        "hops": hops,
        "seeds": seeds,
        "nodes": nodes_payload,
        "edges": edges_payload,
    }
