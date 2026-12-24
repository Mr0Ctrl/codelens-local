"""CLI subcommand modules and shared repository parsing / auto-init helpers."""

from __future__ import annotations

import sys
from pathlib import Path

from codelens.ast_models import ParsedFile
from codelens.graph_store import compute_file_hash, save_graph_db
from codelens.parsers.c_cpp_parser import parse_c_cpp_file
from codelens.parsers.libclang_enricher import enrich_parsed_files
from codelens.parsers.python_parser import parse_python_file
from codelens.scanner import scan_repository


def parse_repository(repo_path: str, include_tests: bool = False) -> list[ParsedFile]:
    """Scan and parse all supported source files in a repository."""
    root = Path(repo_path).resolve()
    files = scan_repository(root, include_tests=include_tests)
    parsed_files: list[ParsedFile] = []
    for item in files:
        rel = item.relative_path.as_posix()
        if item.language == "python":
            parsed_files.append(parse_python_file(item.path, display_path=rel))
        elif item.language in ("c", "cpp"):
            parsed_files.append(
                parse_c_cpp_file(item.path, language=item.language, display_path=rel)
            )
    enriched, _ = enrich_parsed_files(root, parsed_files)
    return enriched


def ensure_graph_db(repo_path: str | Path, *, include_tests: bool = False) -> Path:
    """Return `<repo>/.codelens/graph.db`, auto-indexing the repo if missing."""
    root = Path(repo_path).resolve()
    db_path = root / ".codelens" / "graph.db"
    if db_path.is_file():
        return db_path

    print(f"[codelens] Auto-indexing {root} -> .codelens/graph.db ...", file=sys.stderr)
    parsed_files = parse_repository(str(root), include_tests=include_tests)
    file_metadata: dict[str, tuple[str, float]] = {}
    for pf in parsed_files:
        abs_path = (root / pf.file_path).resolve()
        if abs_path.is_file():
            file_metadata[pf.file_path] = (
                compute_file_hash(abs_path),
                abs_path.stat().st_mtime,
            )
    save_graph_db(db_path, parsed_files, file_metadata=file_metadata)
    return db_path


def ensure_vector_index(
    repo_path: str | Path,
    *,
    model_name: str,
    cache_dir: str | None = None,
    local_files_only: bool = False,
) -> Path:
    """Ensure both `graph.db` and `.codelens/vectors/` exist, auto-building if missing."""
    from codelens.vector_store import index_vectors

    root = Path(repo_path).resolve()
    ensure_graph_db(root)
    vector_dir = root / ".codelens" / "vectors"
    if vector_dir.is_dir() and any(vector_dir.iterdir()):
        return vector_dir

    print(f"[codelens] Auto-embedding symbols -> .codelens/vectors/ ...", file=sys.stderr)
    index_vectors(
        repo_root=root,
        model_name=model_name,
        cache_dir=cache_dir,
        local_files_only=local_files_only,
    )
    return vector_dir
