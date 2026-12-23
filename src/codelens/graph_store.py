"""Backward-compatible facade re-exporting `codelens.graph` APIs."""

from codelens.graph import (
    GraphStats,
    build_graph,
    compute_file_hash,
    find_matching_nodes,
    load_file_hashes_db,
    load_flows_db,
    load_graph_db,
    query_k_hop,
    save_graph_db,
)

__all__ = [
    "GraphStats",
    "build_graph",
    "compute_file_hash",
    "find_matching_nodes",
    "load_file_hashes_db",
    "load_flows_db",
    "load_graph_db",
    "query_k_hop",
    "save_graph_db",
]
