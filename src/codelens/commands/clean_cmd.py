"""`codelens clean` subcommand to safely remove `.codelens/` artifacts."""

from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path

_PRESERVED_BY_DEFAULT = frozenset({"backups", ".env"})
_SKIP_WALK_DIRS = frozenset({".git", ".venv", "venv", "node_modules", "__pycache__"})


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `clean` subcommand."""
    parser = subparsers.add_parser(
        "clean",
        help="Remove generated `.codelens/` index, vector, and doc artifacts.",
    )
    parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    parser.add_argument(
        "--backups",
        action="store_true",
        help="Also remove `.codelens/backups/` snapshots.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Remove the entire `.codelens/` directory (including backups and `.env`).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List what would be removed without deleting anything.",
    )
    parser.add_argument(
        "--recursive",
        "-r",
        action="store_true",
        help="Also clean `.codelens/` directories found inside subdirectories.",
    )
    parser.set_defaults(handler=run)


def _find_codelens_dirs(root: Path, recursive: bool) -> list[Path]:
    """Locate `.codelens/` directories under `root`."""
    if not recursive:
        target = root / ".codelens"
        return [target] if target.exists() else []

    found: list[Path] = []
    for dirpath, dirnames, _ in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_WALK_DIRS)
        if ".codelens" in dirnames:
            found.append(Path(dirpath) / ".codelens")
            dirnames.remove(".codelens")
    return found


def _clean_single_dir(
    codelens_dir: Path,
    *,
    remove_all: bool,
    remove_backups: bool,
    dry_run: bool,
) -> int:
    """Clean one `.codelens/` directory and return the number of removed targets."""
    if remove_all:
        targets = [codelens_dir]
    else:
        preserved = set(_PRESERVED_BY_DEFAULT)
        if remove_backups:
            preserved.discard("backups")
        targets = sorted(
            child for child in codelens_dir.iterdir() if child.name not in preserved
        )

    if not targets:
        print(f"Nothing to clean in {codelens_dir}.")
        return 0

    action = "Would remove" if dry_run else "Removed"
    for target in targets:
        if not dry_run:
            _remove_path(target)
        suffix = "/" if target.is_dir() or (target == codelens_dir and remove_all) else ""
        print(f"{action}: {target}{suffix}")

    if not remove_all and not dry_run:
        kept = sorted(
            child.name
            for child in codelens_dir.iterdir()
            if child.name in _PRESERVED_BY_DEFAULT
        )
        if kept:
            print(f"Preserved: {', '.join(kept)} (use --backups or --all to remove)")
    return len(targets)


def _remove_path(path: Path) -> None:
    """Delete a file/symlink or directory tree."""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens clean` subcommand."""
    root = Path(args.repo_path).resolve()
    dirs = _find_codelens_dirs(root, recursive=args.recursive)
    if not dirs:
        print(f"Nothing to clean: no .codelens directory found under {root}.")
        return 0

    for codelens_dir in dirs:
        _clean_single_dir(
            codelens_dir,
            remove_all=args.all,
            remove_backups=args.backups,
            dry_run=args.dry_run,
        )
    return 0
