"""Optional libclang enrichment using compile_commands.json for C/C++ precision."""

from __future__ import annotations

import glob
import json
import shlex
from dataclasses import replace
from pathlib import Path
from typing import Any

from codelens.ast_models import CallRef, ImportRef, ParsedFile, Symbol

_LIBCLANG_CONFIGURED = False


def find_compile_commands(repo_root: Path) -> Path | None:
    """Locate compile_commands.json in standard repository paths."""
    for candidate in (
        repo_root / "compile_commands.json",
        repo_root / "build" / "compile_commands.json",
    ):
        if candidate.is_file():
            return candidate
    return None


def _ensure_libclang_loaded() -> Any | None:
    """Import clang.cindex and configure libclang shared library if available."""
    global _LIBCLANG_CONFIGURED
    try:
        import clang.cindex as ci  # type: ignore[import-not-found]
    except ImportError:
        return None

    if _LIBCLANG_CONFIGURED:
        return ci

    if not ci.Config.loaded:
        candidates = [
            "/lib/x86_64-linux-gnu/libclang-18.so.18",
            "/usr/lib/llvm-18/lib/libclang.so.1",
            "/usr/lib/x86_64-linux-gnu/libclang-18.so.1",
        ]
        candidates.extend(sorted(glob.glob("/usr/lib/llvm-*/lib/libclang*.so*")))
        candidates.extend(sorted(glob.glob("/usr/lib/x86_64-linux-gnu/libclang*.so*")))
        candidates.extend(sorted(glob.glob("/lib/x86_64-linux-gnu/libclang*.so*")))
        for lib_path in candidates:
            if Path(lib_path).is_file():
                ci.Config.set_library_file(lib_path)
                break

    try:
        ci.Index.create()
    except Exception:
        return None

    _LIBCLANG_CONFIGURED = True
    return ci


def _load_compile_args(compile_commands_path: Path) -> dict[Path, list[str]]:
    """Parse compile_commands.json into a mapping of resolved file path -> clang args."""
    raw = json.loads(compile_commands_path.read_text(encoding="utf-8"))
    args_by_file: dict[Path, list[str]] = {}

    for entry in raw:
        directory = Path(entry.get("directory", compile_commands_path.parent))
        file_str = entry.get("file")
        if not file_str:
            continue
        file_path = Path(file_str)
        if not file_path.is_absolute():
            file_path = (directory / file_path).resolve()
        else:
            file_path = file_path.resolve()

        if "arguments" in entry:
            tokens = list(entry["arguments"])
        elif "command" in entry:
            tokens = shlex.split(entry["command"])
        else:
            continue

        # Strip compiler executable, -c, -o <out>, and the source file itself.
        cleaned: list[str] = []
        skip_next = False
        for idx, tok in enumerate(tokens):
            if idx == 0:
                continue
            if skip_next:
                skip_next = False
                continue
            if tok == "-o":
                skip_next = True
                continue
            if tok == "-c":
                continue
            if tok == file_str or Path(tok).name == file_path.name and not tok.startswith("-"):
                continue
            if tok.startswith("-I") and len(tok) > 2:
                inc_dir = Path(tok[2:])
                if not inc_dir.is_absolute():
                    tok = f"-I{(directory / inc_dir).resolve()}"
            cleaned.append(tok)

        args_by_file[file_path] = cleaned

    return args_by_file


def _rel_if_inside(path_str: str | None, repo_root: Path) -> str | None:
    """Convert an absolute path inside repo_root to a relative POSIX path."""
    if not path_str:
        return None
    try:
        return Path(path_str).resolve().relative_to(repo_root).as_posix()
    except ValueError:
        return None


def enrich_parsed_files(
    repo_root: Path | str,
    parsed_files: list[ParsedFile],
) -> tuple[list[ParsedFile], bool]:
    """Enrich C/C++ ParsedFile entries using libclang when compile_commands.json exists.

    Returns (enriched_files, was_enriched). Falls back gracefully to the
    original parsed_files if compile_commands.json or libclang is unavailable.
    """
    root = Path(repo_root).resolve()
    cc_path = find_compile_commands(root)
    if cc_path is None:
        return parsed_files, False

    ci = _ensure_libclang_loaded()
    if ci is None:
        return parsed_files, False

    args_by_file = _load_compile_args(cc_path)
    if not args_by_file:
        return parsed_files, False

    index = ci.Index.create()
    enriched: list[ParsedFile] = []
    any_enriched = False

    for pf in parsed_files:
        if pf.language not in ("c", "cpp"):
            enriched.append(pf)
            continue

        abs_file = (root / pf.file_path).resolve()
        clang_args = args_by_file.get(abs_file)
        if clang_args is None:
            enriched.append(pf)
            continue

        try:
            tu = index.parse(str(abs_file), args=clang_args)
        except Exception:
            enriched.append(pf)
            continue

        any_enriched = True

        # 1. Resolve direct #includes to repo-relative paths
        resolved_includes: dict[int, str] = {}
        for inc in tu.get_includes():
            if inc.source and Path(inc.source.name).resolve() == abs_file:
                rel_inc = _rel_if_inside(inc.include.name, root)
                if rel_inc is not None:
                    resolved_includes[inc.location.line] = rel_inc

        new_imports = [
            replace(imp, target=resolved_includes[imp.line])
            if imp.kind == "include" and imp.line in resolved_includes
            else imp
            for imp in pf.imports
        ]

        # 2. Walk libclang AST for call resolutions and macro-expanded functions
        existing_sym_keys = {(s.name, s.start_line) for s in pf.symbols}
        extra_symbols: list[Symbol] = []
        call_targets_by_line: dict[tuple[int, str], tuple[str, int]] = {}

        def visit_cursor(cursor: Any) -> None:
            loc = cursor.location
            if loc.file is None or Path(loc.file.name).resolve() != abs_file:
                return

            if cursor.kind == ci.CursorKind.CALL_EXPR:
                ref = cursor.referenced
                if ref is not None and ref.location.file is not None:
                    ref_rel = _rel_if_inside(ref.location.file.name, root)
                    if ref_rel is not None:
                        call_targets_by_line[(loc.line, ref.spelling)] = (
                            ref_rel,
                            ref.location.line,
                        )
            elif cursor.kind in (
                ci.CursorKind.FUNCTION_DECL,
                ci.CursorKind.CXX_METHOD,
            ) and cursor.is_definition():
                name = cursor.spelling
                line = loc.line
                if name and (name, line) not in existing_sym_keys:
                    existing_sym_keys.add((name, line))
                    extent = cursor.extent
                    parent = (
                        cursor.semantic_parent.spelling
                        if cursor.semantic_parent
                        and cursor.semantic_parent.kind
                        in (
                            ci.CursorKind.CLASS_DECL,
                            ci.CursorKind.STRUCT_DECL,
                            ci.CursorKind.NAMESPACE,
                        )
                        else None
                    )
                    kind = (
                        "method"
                        if cursor.kind == ci.CursorKind.CXX_METHOD
                        else "function"
                    )
                    extra_symbols.append(
                        Symbol(
                            name=name,
                            kind=kind,
                            file_path=pf.file_path,
                            start_line=extent.start.line,
                            end_line=extent.end.line,
                            start_byte=extent.start.offset,
                            end_byte=extent.end.offset,
                            parameters=[a.spelling or a.type.spelling for a in cursor.get_arguments()],
                            return_type=cursor.result_type.spelling if cursor.result_type else None,
                            parent=parent,
                        )
                    )

            for child in cursor.get_children():
                visit_cursor(child)

        for child in tu.cursor.get_children():
            visit_cursor(child)

        new_calls: list[CallRef] = []
        for call in pf.calls:
            simple_callee = (
                call.callee_name.rsplit(".", 1)[-1]
                .rsplit("->", 1)[-1]
                .rsplit("::", 1)[-1]
            )
            resolved = call_targets_by_line.get((call.line, simple_callee))
            if resolved is not None:
                new_calls.append(
                    replace(call, callee_file=resolved[0], callee_line=resolved[1])
                )
            else:
                new_calls.append(call)

        enriched.append(
            replace(
                pf,
                symbols=pf.symbols + extra_symbols,
                imports=new_imports,
                calls=new_calls,
            )
        )

    return enriched, any_enriched
