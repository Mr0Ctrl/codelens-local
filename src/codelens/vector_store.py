"""Local ONNX embeddings (fastembed) + embedded vector store (LanceDB)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_TABLE_NAME = "symbols"
_EMBEDDABLE_KINDS = ("function", "method", "class", "struct")
_MAX_CHUNK_CHARS = 6000


@dataclass(frozen=True)
class SymbolDocument:
    """AST-isolated symbol chunk prepared for embedding."""

    symbol_id: str
    file_path: str
    content_hash: str
    language: str
    kind: str
    name: str
    parent: str | None
    start_line: int
    end_line: int
    text: str


@dataclass(frozen=True)
class VectorIndexStats:
    """Summary counts from an incremental vector indexing run."""

    vector_dir: Path
    model_name: str
    total_symbols: int
    embedded_count: int
    skipped_count: int
    deleted_count: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize stats to a JSON-compatible dictionary."""
        return {
            "vector_dir": str(self.vector_dir),
            "model_name": self.model_name,
            "total_symbols": self.total_symbols,
            "embedded_count": self.embedded_count,
            "skipped_count": self.skipped_count,
            "deleted_count": self.deleted_count,
        }


@dataclass(frozen=True)
class VectorSearchHit:
    """Single semantic search hit returned from LanceDB."""

    symbol_id: str
    file_path: str
    start_line: int
    end_line: int
    kind: str
    name: str
    parent: str | None
    distance: float
    text: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize search hit to a JSON-compatible dictionary."""
        return asdict(self)


def _format_symbol_chunk(
    file_path: str,
    language: str,
    kind: str,
    name: str,
    parent: str | None,
    start_line: int,
    end_line: int,
    parameters: list[str],
    return_type: str | None,
    source_slice: str,
) -> str:
    """Build a context-enriched text chunk for embedding an AST symbol."""
    header_lines = [
        f"file: {file_path}:{start_line}-{end_line}",
        f"language: {language}",
        f"kind: {kind}",
    ]
    if parent:
        header_lines.append(f"parent: {parent}")

    if kind in ("function", "method"):
        params = ", ".join(parameters)
        ret = f" -> {return_type}" if return_type else ""
        header_lines.append(f"signature: {name}({params}){ret}")
    else:
        header_lines.append(f"name: {name}")

    header = "\n".join(header_lines)
    body = source_slice.strip()
    combined = f"{header}\n\n{body}" if body else header
    if len(combined) > _MAX_CHUNK_CHARS:
        return combined[: _MAX_CHUNK_CHARS - 3] + "..."
    return combined


def build_symbol_documents(repo_root: Path, db_path: Path) -> list[SymbolDocument]:
    """Build AST-isolated SymbolDocument chunks from SQLite + source files."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Graph database not found: {db_path}")

    root = repo_root.resolve()
    documents: list[SymbolDocument] = []
    file_bytes_cache: dict[str, bytes] = {}

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        file_hashes = {
            row["path"]: row["content_hash"] or ""
            for row in conn.execute("SELECT path, content_hash FROM files")
        }

        placeholders = ",".join("?" for _ in _EMBEDDABLE_KINDS)
        rows = conn.execute(
            f"""
            SELECT id, kind, name, language, file_path,
                   start_line, end_line, start_byte, end_byte,
                   parent, parameters, return_type
            FROM nodes
            WHERE kind IN ({placeholders})
            ORDER BY file_path, start_line
            """,
            _EMBEDDABLE_KINDS,
        )

        for row in rows:
            rel_path = row["file_path"]
            if not rel_path:
                continue
            if rel_path not in file_bytes_cache:
                abs_path = (root / rel_path).resolve()
                file_bytes_cache[rel_path] = abs_path.read_bytes() if abs_path.is_file() else b""

            raw = file_bytes_cache[rel_path]
            s_byte = row["start_byte"]
            e_byte = row["end_byte"]
            if s_byte is not None and e_byte is not None and 0 <= s_byte < e_byte <= len(raw):
                source_slice = raw[s_byte:e_byte].decode("utf-8", errors="replace")
            else:
                source_slice = ""

            start_line = row["start_line"] or 0
            end_line = row["end_line"] or start_line
            params = json.loads(row["parameters"]) if row["parameters"] else []
            text = _format_symbol_chunk(
                file_path=rel_path,
                language=row["language"] or "unknown",
                kind=row["kind"],
                name=row["name"],
                parent=row["parent"],
                start_line=start_line,
                end_line=end_line,
                parameters=params,
                return_type=row["return_type"],
                source_slice=source_slice,
            )
            documents.append(
                SymbolDocument(
                    symbol_id=row["id"],
                    file_path=rel_path,
                    content_hash=file_hashes.get(rel_path, ""),
                    language=row["language"] or "unknown",
                    kind=row["kind"],
                    name=row["name"],
                    parent=row["parent"],
                    start_line=start_line,
                    end_line=end_line,
                    text=text,
                )
            )

    return documents


def _import_rag_backends() -> tuple[Any, Any]:
    """Lazily import optional lancedb and fastembed dependencies."""
    try:
        import lancedb  # type: ignore[import-not-found]
        from fastembed import TextEmbedding  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Local vector search requires optional dependencies: "
            'install with `pip install -e ".[rag]"`.'
        ) from exc
    return lancedb, TextEmbedding


def _table_exists(db: Any, table_name: str) -> bool:
    """Check LanceDB table existence without triggering deprecation warnings."""
    if hasattr(db, "table_exists"):
        return bool(db.table_exists([table_name]))
    return table_name in set(db.table_names())


def _escape_sql_str(value: str) -> str:
    """Escape single quotes for LanceDB SQL filter expressions."""
    return value.replace("'", "''")


def index_vectors(
    repo_root: Path | str,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    cache_dir: str | None = None,
    local_files_only: bool = False,
) -> VectorIndexStats:
    """Incrementally embed AST-isolated symbols into `.codelens/vectors/`."""
    lancedb, TextEmbedding = _import_rag_backends()
    root = Path(repo_root).resolve()
    db_path = root / ".codelens" / "graph.db"
    vector_dir = root / ".codelens" / "vectors"

    docs = build_symbol_documents(root, db_path)
    vector_dir.mkdir(parents=True, exist_ok=True)
    db = lancedb.connect(str(vector_dir))

    existing_hashes: dict[str, str] = {}
    table = None

    if _table_exists(db, DEFAULT_TABLE_NAME):
        table = db.open_table(DEFAULT_TABLE_NAME)
        existing_rows = (
            table.search()
            .select(["symbol_id", "file_path", "content_hash"])
            .limit(max(table.count_rows(), 1))
            .to_list()
        )
        for row in existing_rows:
            existing_hashes[row["symbol_id"]] = row.get("content_hash") or ""

    current_by_id = {doc.symbol_id: doc for doc in docs}

    # 1. Remove symbols that were deleted or whose source file hash changed.
    to_delete = [
        sym_id
        for sym_id, old_hash in existing_hashes.items()
        if sym_id not in current_by_id
        or not old_hash
        or current_by_id[sym_id].content_hash != old_hash
    ]
    if table is not None and to_delete:
        id_list = ", ".join(f"'{_escape_sql_str(sid)}'" for sid in to_delete)
        table.delete(f"symbol_id IN ({id_list})")

    # 2. Embed only new or changed symbols.
    to_embed = [
        doc
        for doc in docs
        if doc.symbol_id not in existing_hashes
        or not existing_hashes[doc.symbol_id]
        or existing_hashes[doc.symbol_id] != doc.content_hash
    ]
    skipped_count = len(docs) - len(to_embed)

    if to_embed:
        embed_kwargs: dict[str, Any] = {"model_name": model_name}
        if cache_dir:
            embed_kwargs["cache_dir"] = cache_dir
        if local_files_only:
            embed_kwargs["local_files_only"] = True

        embedder = TextEmbedding(**embed_kwargs)
        vectors = [vec.tolist() for vec in embedder.embed([doc.text for doc in to_embed])]

        records = [
            {
                "symbol_id": doc.symbol_id,
                "file_path": doc.file_path,
                "content_hash": doc.content_hash,
                "language": doc.language,
                "kind": doc.kind,
                "name": doc.name,
                "parent": doc.parent or "",
                "start_line": doc.start_line,
                "end_line": doc.end_line,
                "text": doc.text,
                "vector": vec,
            }
            for doc, vec in zip(to_embed, vectors)
        ]

        if table is None:
            db.create_table(DEFAULT_TABLE_NAME, data=records)
        else:
            table.add(records)

    return VectorIndexStats(
        vector_dir=vector_dir,
        model_name=model_name,
        total_symbols=len(docs),
        embedded_count=len(to_embed),
        skipped_count=skipped_count,
        deleted_count=len(to_delete),
    )


def search_vectors(
    repo_root: Path | str,
    query: str,
    top_k: int = 5,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    cache_dir: str | None = None,
    local_files_only: bool = False,
) -> list[VectorSearchHit]:
    """Run semantic similarity search against `.codelens/vectors/`."""
    lancedb, TextEmbedding = _import_rag_backends()
    root = Path(repo_root).resolve()
    vector_dir = root / ".codelens" / "vectors"
    if not vector_dir.is_dir():
        raise FileNotFoundError(
            f"Vector store not found: {vector_dir}. Run `codelens embed` first."
        )

    db = lancedb.connect(str(vector_dir))
    if not _table_exists(db, DEFAULT_TABLE_NAME):
        raise FileNotFoundError(
            f"Vector table {DEFAULT_TABLE_NAME!r} not found in {vector_dir}. "
            "Run `codelens embed` first."
        )

    embed_kwargs: dict[str, Any] = {"model_name": model_name}
    if cache_dir:
        embed_kwargs["cache_dir"] = cache_dir
    if local_files_only:
        embed_kwargs["local_files_only"] = True

    embedder = TextEmbedding(**embed_kwargs)
    query_vec = next(embedder.embed([query])).tolist()

    table = db.open_table(DEFAULT_TABLE_NAME)
    rows = table.search(query_vec).limit(top_k).to_list()

    return [
        VectorSearchHit(
            symbol_id=row["symbol_id"],
            file_path=row["file_path"],
            start_line=row["start_line"],
            end_line=row["end_line"],
            kind=row["kind"],
            name=row["name"],
            parent=row["parent"] or None,
            distance=float(row.get("_distance", 0.0)),
            text=row["text"],
        )
        for row in rows
    ]
