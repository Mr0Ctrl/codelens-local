"""Shared Tree-Sitter helper utilities for language parsers."""

from __future__ import annotations

import tree_sitter


def node_text(node: tree_sitter.Node, source: bytes) -> str:
    """Decode the exact source slice for a Tree-Sitter node."""
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def compact_label(text: str, max_len: int = 60) -> str:
    """Collapse whitespace and bound label length for readable flow steps."""
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 3] + "..."
