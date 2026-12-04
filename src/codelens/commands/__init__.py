"""CLI subcommand modules and shared repository parsing helper."""

from __future__ import annotations

from pathlib import Path

from codelens.ast_models import ParsedFile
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
