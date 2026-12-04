"""Graph construction, SQLite persistence, and k-hop query modules."""

from codelens.graph.builder import build_graph
from codelens.graph.queries import find_matching_nodes, query_k_hop
from codelens.graph.sqlite_store import (
    GraphStats,
    load_flows_db,
    load_graph_db,
    save_graph_db,
)

__all__ = [
    "GraphStats",
    "build_graph",
    "find_matching_nodes",
    "load_flows_db",
    "load_graph_db",
    "query_k_hop",
    "save_graph_db",
]
