"""Hybrid RAG retriever combining LanceDB vector search with NetworkX graph expansion."""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from codelens.graph_store import load_graph_db
from codelens.vector_store import (
    DEFAULT_EMBEDDING_MODEL,
    VectorSearchHit,
    search_vectors,
)

# Edge kinds that carry strong architectural/execution context for LLM grounding.
_PRIORITY_EDGE_KINDS = ("CALLS", "INHERITS", "INCLUDES", "IMPORTS", "CONTAINS")


@dataclass(frozen=True)
class ContextSnippet:
    """Single grounded code snippet packed into a HybridContext."""

    symbol_id: str
    role: str  # "seed" or f"hop_{n}"
    hop_distance: int
    kind: str
    name: str
    parent: str | None
    file_path: str
    start_line: int
    end_line: int
    score: float | None  # vector distance for seeds, None for graph-only neighbors
    code: str

    def citation(self) -> str:
        """Return exact file:line-line citation string."""
        if self.end_line and self.end_line != self.start_line:
            return f"{self.file_path}:{self.start_line}-{self.end_line}"
        return f"{self.file_path}:{self.start_line}"

    def to_dict(self) -> dict[str, Any]:
        """Serialize snippet to a JSON-compatible dictionary."""
        data = asdict(self)
        data["citation"] = self.citation()
        return data


@dataclass(frozen=True)
class ContextEdge:
    """Structural relationship connecting retrieved snippets."""

    src: str
    dst: str
    kind: str
    file_path: str | None
    line: int | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize edge to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class HybridContext:
    """Complete deduplicated, budget-bounded Hybrid RAG context packet."""

    query: str
    top_k: int
    hops: int
    max_chars: int
    total_chars: int
    truncated: bool
    snippets: list[ContextSnippet] = field(default_factory=list)
    edges: list[ContextEdge] = field(default_factory=list)

    def format_for_prompt(self) -> str:
        """Render the context packet as a grounded Markdown prompt block."""
        sections: list[str] = []

        if self.edges:
            edge_lines = ["## Structural Relationships"]
            for edge in self.edges:
                edge_lines.append(f"- `{edge.src}` --[{edge.kind}]--> `{edge.dst}`")
            sections.append("\n".join(edge_lines))

        code_lines = ["## Grounded Code Context"]
        for idx, snippet in enumerate(self.snippets, start=1):
            owner = f"{snippet.parent}." if snippet.parent else ""
            score_info = f", dist={snippet.score:.4f}" if snippet.score is not None else ""
            code_lines.append(
                f"\n### [{idx}] {snippet.kind} `{owner}{snippet.name}` "
                f"({snippet.citation()}, {snippet.role}{score_info})"
            )
            if snippet.code:
                code_lines.append(f"```\n{snippet.code.rstrip()}\n```")
        sections.append("\n".join(code_lines))

        return "\n\n".join(sections)

    def to_dict(self) -> dict[str, Any]:
        """Serialize full HybridContext to a JSON-compatible dictionary."""
        return {
            "query": self.query,
            "top_k": self.top_k,
            "hops": self.hops,
            "max_chars": self.max_chars,
            "total_chars": self.total_chars,
            "truncated": self.truncated,
            "snippets": [s.to_dict() for s in self.snippets],
            "edges": [e.to_dict() for e in self.edges],
        }


def _slice_symbol_code(
    root: Path,
    attrs: dict[str, Any],
    bytes_cache: dict[str, bytes],
    max_snippet_chars: int = 2500,
) -> str:
    """Slice exact source code for a graph node using its AST byte offsets."""
    rel_path = attrs.get("file_path")
    if not rel_path:
        return ""
    if rel_path not in bytes_cache:
        abs_path = (root / rel_path).resolve()
        bytes_cache[rel_path] = abs_path.read_bytes() if abs_path.is_file() else b""

    raw = bytes_cache[rel_path]
    s_byte = attrs.get("start_byte")
    e_byte = attrs.get("end_byte")
    if s_byte is None or e_byte is None or not (0 <= s_byte < e_byte <= len(raw)):
        return ""

    text = raw[s_byte:e_byte].decode("utf-8", errors="replace").strip()
    if len(text) > max_snippet_chars:
        return text[: max_snippet_chars - 3] + "..."
    return text


def retrieve_hybrid_context(
    repo_root: Path | str,
    query: str,
    top_k: int = 3,
    hops: int = 1,
    max_chars: int = 12000,
    include_external: bool = False,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    cache_dir: str | None = None,
    local_files_only: bool = False,
) -> HybridContext:
    """Retrieve vector seed hits and expand k-hop structural graph neighbors.

    Ordering & budget strategy:
    1. Seed hits from LanceDB are added first (highest relevance to query).
    2. Graph neighbors discovered via BFS are added in hop order (1-hop, then 2-hop),
       prioritizing `CALLS`, `INHERITS`, `INCLUDES`/`IMPORTS` before `CONTAINS`.
    3. Packing stops when `max_chars` is reached so downstream SLMs never overflow.
    """
    if top_k < 1:
        raise ValueError("top_k must be >= 1")
    if hops < 0:
        raise ValueError("hops must be >= 0")
    if max_chars < 1:
        raise ValueError("max_chars must be >= 1")

    root = Path(repo_root).resolve()
    db_path = root / ".codelens" / "graph.db"
    graph = load_graph_db(db_path)

    hits: list[VectorSearchHit] = search_vectors(
        repo_root=root,
        query=query,
        top_k=top_k,
        model_name=model_name,
        cache_dir=cache_dir,
        local_files_only=local_files_only,
    )

    # Track hop distance and vector distance for every discovered node.
    seed_scores: dict[str, float] = {h.symbol_id: h.distance for h in hits}
    discovered_hops: dict[str, int] = {}
    queue: deque[tuple[str, int]] = deque()
    ordered_ids: list[str] = []

    for hit in hits:
        if hit.symbol_id not in discovered_hops:
            discovered_hops[hit.symbol_id] = 0
            ordered_ids.append(hit.symbol_id)
            if hit.symbol_id in graph:
                queue.append((hit.symbol_id, 0))

    # BFS graph expansion over structural edges.
    while queue:
        current, depth = queue.popleft()
        if depth >= hops:
            continue

        candidates: list[tuple[int, str]] = []
        for _, dst, attrs in graph.out_edges(current, data=True):
            kind = attrs.get("kind") or ""
            prio = _PRIORITY_EDGE_KINDS.index(kind) if kind in _PRIORITY_EDGE_KINDS else 99
            candidates.append((prio, dst))
        for src, _, attrs in graph.in_edges(current, data=True):
            kind = attrs.get("kind") or ""
            prio = _PRIORITY_EDGE_KINDS.index(kind) if kind in _PRIORITY_EDGE_KINDS else 99
            candidates.append((prio, src))

        for _, nbr_id in sorted(candidates):
            if nbr_id in discovered_hops:
                continue
            nbr_kind = graph.nodes[nbr_id].get("kind") or ""
            if not include_external and nbr_kind.startswith("external_"):
                continue
            if nbr_kind == "file":
                continue
            discovered_hops[nbr_id] = depth + 1
            ordered_ids.append(nbr_id)
            queue.append((nbr_id, depth + 1))

    # Pack snippets within the character budget (seeds first, then hop 1, hop 2...).
    bytes_cache: dict[str, bytes] = {}
    snippets: list[ContextSnippet] = []
    included_ids: set[str] = set()
    total_chars = 0
    truncated = False

    for nid in ordered_ids:
        attrs = graph.nodes[nid] if nid in graph else None
        if attrs is None:
            continue
        code = _slice_symbol_code(root, attrs, bytes_cache)
        entry_cost = len(code) + 120  # small overhead for header/citation/markdown fences
        if snippets and (total_chars + entry_cost > max_chars):
            truncated = True
            break

        hop = discovered_hops[nid]
        snippets.append(
            ContextSnippet(
                symbol_id=nid,
                role="seed" if hop == 0 else f"hop_{hop}",
                hop_distance=hop,
                kind=attrs.get("kind") or "symbol",
                name=attrs.get("name") or nid,
                parent=attrs.get("parent"),
                file_path=attrs.get("file_path") or "",
                start_line=attrs.get("start_line") or 0,
                end_line=attrs.get("end_line") or (attrs.get("start_line") or 0),
                score=seed_scores.get(nid),
                code=code,
            )
        )
        included_ids.add(nid)
        total_chars += entry_cost

    # Collect edges connecting the included snippets so the LLM sees explicit relationships.
    edges: list[ContextEdge] = []
    seen_edges: set[tuple[str, str, str]] = set()
    for src, dst, attrs in graph.edges(data=True):
        if src in included_ids and dst in included_ids:
            kind = attrs.get("kind") or ""
            key = (src, dst, kind)
            if key in seen_edges:
                continue
            seen_edges.add(key)
            edges.append(
                ContextEdge(
                    src=src,
                    dst=dst,
                    kind=kind,
                    file_path=attrs.get("file_path"),
                    line=attrs.get("line"),
                )
            )

    return HybridContext(
        query=query,
        top_k=top_k,
        hops=hops,
        max_chars=max_chars,
        total_chars=total_chars,
        truncated=truncated,
        snippets=snippets,
        edges=edges,
    )
