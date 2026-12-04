"""Air-gapped repository file scanner for C, C++, and Python sources."""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

EXTENSION_TO_LANGUAGE: dict[str, str] = {
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hh": "cpp",
    ".hpp": "cpp",
    ".hxx": "cpp",
    ".py": "python",
}

DEFAULT_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".codelens",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        "node_modules",
    }
)

DEFAULT_TEST_DIRS: frozenset[str] = frozenset({"tests", "test"})


@dataclass(frozen=True)
class ScannedFile:
    """Represents a discovered source file and its detected language."""

    path: Path
    relative_path: Path
    language: str


@dataclass(frozen=True)
class _IgnoreRule:
    """Single parsed .gitignore rule."""

    pattern: str
    negated: bool
    dir_only: bool
    anchored: bool
    has_slash: bool


def _parse_gitignore(lines: Iterable[str]) -> list[_IgnoreRule]:
    """Parse raw .gitignore lines into structured ignore rules."""
    rules: list[_IgnoreRule] = []
    for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if not line or line.lstrip().startswith("#"):
            continue
        # Strip trailing unescaped spaces
        while line.endswith(" ") and not line.endswith("\\ "):
            line = line[:-1]
        if not line:
            continue

        negated = False
        if line.startswith("!"):
            negated = True
            line = line[1:]
        elif line.startswith("\\!") or line.startswith("\\#"):
            line = line[1:]

        dir_only = line.endswith("/")
        if dir_only:
            line = line.rstrip("/")
        if not line:
            continue

        anchored = line.startswith("/")
        if anchored:
            line = line.lstrip("/")

        has_slash = "/" in line
        rules.append(
            _IgnoreRule(
                pattern=line,
                negated=negated,
                dir_only=dir_only,
                anchored=anchored,
                has_slash=has_slash,
            )
        )
    return rules


def _match_rule(rel_posix: str, is_dir: bool, rule: _IgnoreRule) -> bool:
    """Check whether a relative POSIX path matches a parsed .gitignore rule."""
    if rule.dir_only and not is_dir:
        return False

    if rule.anchored or rule.has_slash:
        return fnmatch.fnmatch(rel_posix, rule.pattern)

    name = rel_posix.rsplit("/", 1)[-1]
    return fnmatch.fnmatch(name, rule.pattern)


def _is_ignored(rel_posix: str, is_dir: bool, rules: list[_IgnoreRule]) -> bool:
    """Evaluate .gitignore rules in order (last matching rule wins)."""
    ignored = False
    for rule in rules:
        if _match_rule(rel_posix, is_dir, rule):
            ignored = not rule.negated
    return ignored


def load_gitignore_rules(repo_root: Path) -> list[_IgnoreRule]:
    """Load .gitignore rules from the repository root if present."""
    gitignore_path = repo_root / ".gitignore"
    if not gitignore_path.is_file():
        return []
    content = gitignore_path.read_text(encoding="utf-8", errors="replace")
    return _parse_gitignore(content.splitlines())


def scan_repository(
    repo_path: Path | str,
    include_tests: bool = False,
) -> list[ScannedFile]:
    """Recursively scan a repository for C, C++, and Python files.

    Respects root `.gitignore` patterns and skips internal/hidden directories
    such as `.git`, `.codelens`, and `__pycache__`. Test directories (`tests/`,
    `test/`) are skipped by default unless `include_tests=True`.
    """
    root = Path(repo_path).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Repository path does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"Repository path is not a directory: {root}")

    rules = load_gitignore_rules(root)
    discovered: list[ScannedFile] = []

    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        rel_dir = current_dir.relative_to(root)

        # Prune ignored directories in-place so os.walk does not descend into them.
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            if dname in DEFAULT_IGNORED_DIRS:
                continue
            if not include_tests and dname in DEFAULT_TEST_DIRS:
                continue
            rel_dpath = (rel_dir / dname).as_posix() if rel_dir != Path(".") else dname
            if _is_ignored(rel_dpath, is_dir=True, rules=rules):
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            ext = Path(fname).suffix.lower()
            language = EXTENSION_TO_LANGUAGE.get(ext)
            if language is None:
                continue

            rel_fpath = rel_dir / fname if rel_dir != Path(".") else Path(fname)
            if _is_ignored(rel_fpath.as_posix(), is_dir=False, rules=rules):
                continue

            discovered.append(
                ScannedFile(
                    path=current_dir / fname,
                    relative_path=rel_fpath,
                    language=language,
                )
            )

    discovered.sort(key=lambda item: item.relative_path.as_posix())
    return discovered
