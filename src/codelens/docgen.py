"""Non-destructive docstring synthesis (Doxygen for C/C++, Google-style for Python)."""

from __future__ import annotations

import ast
import difflib
import json
import re
import shutil
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from codelens.config import CodeLensConfig
from codelens.graph_store import load_graph_db
from codelens.llm_client import LLMResponse, generate_chat

_DOC_KINDS = frozenset({"function", "method", "class", "struct"})
_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_+-]*\s*\n(.*?)\n?```\s*$", re.DOTALL)

DOC_SYSTEM_PROMPT_DOXYGEN = (
    "You are CodeLens-Local, a technical documentation generator for C and C++. "
    "Write ONLY a Doxygen doc comment block (`/** ... */`) for the provided symbol.\n"
    "Rules:\n"
    "1. Start with `/**` and end with `*/`.\n"
    "2. Include `@brief` describing what the symbol actually does in the snippet.\n"
    "3. Include `@param` ONLY for parameters present in the signature.\n"
    "4. Include `@return` ONLY if the function returns a non-void value.\n"
    "5. Do NOT include markdown code fences, explanations, or any code outside `/** ... */`.\n"
    "6. Never invent behavior, parameters, or side effects absent from the code."
)

DOC_SYSTEM_PROMPT_GOOGLE = (
    "You are CodeLens-Local, a technical documentation generator for Python. "
    'Write ONLY a Google-style docstring (`"""..."""`) for the provided symbol.\n'
    "Rules:\n"
    '1. Start and end with `"""`.\n'
    "2. Begin with a concise one-line summary of what the symbol actually does.\n"
    "3. Include `Args:` ONLY for real parameters present in the signature (omit `self`/`cls`).\n"
    "4. Include `Returns:` ONLY if the function returns a meaningful value.\n"
    "5. Include `Raises:` ONLY if the snippet explicitly raises an exception.\n"
    "6. Do NOT include markdown code fences, explanations, or any code outside the docstring.\n"
    "7. Never invent behavior, parameters, or exceptions absent from the code."
)


@dataclass(frozen=True)
class TargetSymbol:
    """AST symbol selected from `.codelens/graph.db` for docstring synthesis."""

    symbol_id: str
    file_path: str
    language: str
    kind: str
    name: str
    parent: str | None
    start_line: int
    end_line: int
    start_byte: int | None
    end_byte: int | None
    parameters: list[str]
    return_type: str | None
    has_existing_doc: bool
    is_incomplete_doc: bool = False


@dataclass(frozen=True)
class DocEntry:
    """Generated docstring entry and its exact dry-run insertion/replacement span."""

    symbol_id: str
    file_path: str
    language: str
    kind: str
    name: str
    parent: str | None
    start_line: int
    end_line: int
    style: str  # "doxygen" or "google"
    insert_line: int  # 1-indexed line where the docblock starts
    docstring: str  # formatted with target indentation
    has_existing_doc: bool
    replace_end_line: int | None = None  # 1-indexed inclusive end line when replacing
    prompt_tokens: int | None = None
    completion_tokens: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize entry to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class DocGenerationResult:
    """Summary of a dry-run docstring generation pass."""

    repo_root: Path
    entries: list[DocEntry]
    patch_text: str
    docs_json_path: Path
    docs_patch_path: Path
    skipped_documented: int
    model: str
    backend: str
    written_files: list[str] = field(default_factory=list)
    backup_dir: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize summary metadata to a JSON-compatible dictionary."""
        return {
            "repo_root": str(self.repo_root),
            "backend": self.backend,
            "model": self.model,
            "generated_count": len(self.entries),
            "skipped_documented": self.skipped_documented,
            "docs_json_path": str(self.docs_json_path),
            "docs_patch_path": str(self.docs_patch_path),
            "written_files": list(self.written_files),
            "backup_dir": str(self.backup_dir) if self.backup_dir is not None else None,
            "entries": [e.to_dict() for e in self.entries],
        }


def _strip_markdown_fences(text: str) -> str:
    """Remove accidental markdown code fences wrapped around LLM output."""
    cleaned = text.strip()
    match = _FENCE_RE.match(cleaned)
    if match:
        cleaned = match.group(1).strip()
    return cleaned


def _leading_whitespace(line: str) -> str:
    """Return the leading spaces/tabs of a line."""
    return line[: len(line) - len(line.lstrip(" \t"))]


def _find_python_doc_span(
    lines: list[str], start_line: int
) -> tuple[int, int | None, str, str]:
    """Locate Python docstring insertion/replacement span, body indent, and existing doc text.

    Returns:
        (insert_line, replace_end_line, body_indent, existing_doc_text)
        All line numbers are 1-indexed; replace_end_line is inclusive when a docstring exists.
    """
    idx = max(0, start_line - 1)
    header_indent = _leading_whitespace(lines[idx]) if idx < len(lines) else ""

    # Advance past multi-line `def`/`class` signature to the closing `:`.
    paren_depth = 0
    header_end = idx
    for i in range(idx, len(lines)):
        line = lines[i]
        code_part = line.split("#", 1)[0]
        paren_depth += code_part.count("(") - code_part.count(")")
        if paren_depth <= 0 and code_part.rstrip().endswith(":"):
            header_end = i
            break

    # Find first non-blank line in the body to detect indentation & existing docstring.
    body_idx = header_end + 1
    while body_idx < len(lines) and not lines[body_idx].strip():
        body_idx += 1

    body_indent = f"{header_indent}    "
    if body_idx < len(lines):
        candidate_indent = _leading_whitespace(lines[body_idx])
        if len(candidate_indent) > len(header_indent):
            body_indent = candidate_indent
            stripped = lines[body_idx].lstrip()
            quote: str | None = None
            prefix_len = 0
            for q in ('"""', "'''"):
                for p in ("", "r", "R", "f", "F", "u", "U", "rf", "fr"):
                    if stripped.startswith(p + q):
                        quote = q
                        prefix_len = len(p) + 3
                        break
                if quote is not None:
                    break

            if quote is not None:
                # Single-line docstring: opening and closing quote on the same line.
                rest_first = stripped[prefix_len:]
                if quote in rest_first:
                    return body_idx + 1, body_idx + 1, body_indent, stripped

                # Multi-line docstring: scan forward for closing quote.
                end_idx = body_idx
                for j in range(body_idx + 1, len(lines)):
                    if quote in lines[j]:
                        end_idx = j
                        break
                existing = "\n".join(lines[body_idx : end_idx + 1])
                return body_idx + 1, end_idx + 1, body_indent, existing

    # No existing docstring: insert immediately after the signature line.
    return header_end + 2, None, body_indent, ""


def _find_python_body_insert(lines: list[str], start_line: int) -> tuple[int, str, bool]:
    """Compatibility helper returning (insert_line, body_indent, has_doc)."""
    insert_line, replace_end, body_indent, _ = _find_python_doc_span(lines, start_line)
    return insert_line, body_indent, replace_end is not None


def _find_c_cpp_doc_span(
    lines: list[str], start_line: int
) -> tuple[int, int | None, str]:
    """Locate a contiguous C/C++ doc comment block immediately above `start_line`.

    Returns:
        (insert_line, replace_end_line, existing_doc_text)
        All line numbers are 1-indexed; replace_end_line is inclusive when a comment exists.
    """
    idx = start_line - 2  # line immediately above start_line (0-indexed)
    while idx >= 0 and not lines[idx].strip():
        idx -= 1
    if idx < 0:
        return start_line, None, ""

    stripped = lines[idx].strip()

    # Triple-slash or //! doc comment block.
    if stripped.startswith(("///", "//!")):
        end_idx = idx
        begin_idx = idx
        while begin_idx > 0 and lines[begin_idx - 1].strip().startswith(("///", "//!")):
            begin_idx -= 1
        return begin_idx + 1, end_idx + 1, "\n".join(lines[begin_idx : end_idx + 1])

    # Block comment ending with */ (e.g., /** ... */ or /*! ... */).
    if stripped.endswith("*/"):
        end_idx = idx
        begin_idx = idx
        found_open = False
        while begin_idx >= 0:
            s = lines[begin_idx].strip()
            if s.startswith(("/**", "/*!", "/*")):
                found_open = s.startswith(("/**", "/*!"))
                break
            begin_idx -= 1
        if found_open:
            return begin_idx + 1, end_idx + 1, "\n".join(lines[begin_idx : end_idx + 1])

    return start_line, None, ""


def _has_c_cpp_doc_comment(lines: list[str], start_line: int) -> bool:
    """Return True if a Doxygen/doc comment immediately precedes `start_line`."""
    _, replace_end, _ = _find_c_cpp_doc_span(lines, start_line)
    return replace_end is not None


def _is_doc_incomplete(
    existing_doc: str,
    *,
    language: str,
    kind: str,
    parameters: list[str],
    return_type: str | None,
) -> bool:
    """Check whether an existing function/method docstring omits real params or return value."""
    if not existing_doc or kind not in ("function", "method"):
        return False

    real_params: list[str] = []
    for p in parameters:
        clean = p.strip()
        if not clean:
            continue
        name_part = clean.split(":", 1)[0].split("=", 1)[0].strip()
        if name_part in ("self", "cls", "void"):
            continue
        real_params.append(name_part)

    ret = (return_type or "").strip()
    has_return = bool(ret) and ret not in ("None", "void")

    if language == "python":
        if real_params and "Args:" not in existing_doc:
            return True
        if has_return and "Returns:" not in existing_doc:
            return True
        return False

    if real_params and "@param" not in existing_doc:
        return True
    if has_return and "@return" not in existing_doc:
        return True
    return False


def _format_doxygen(raw: str, indent: str) -> str:
    """Normalize LLM output into an indented Doxygen `/** ... */` comment block."""
    text = _strip_markdown_fences(raw)
    if not text:
        return f"{indent}/** @brief Summary unavailable. */"

    # Extract only the first /** ... */ block to drop any echoed code after `*/`.
    start_idx = text.find("/**")
    if start_idx != -1:
        end_idx = text.find("*/", start_idx + 3)
        if end_idx != -1:
            text = text[start_idx : end_idx + 2]
        else:
            text = text[start_idx:]

    lines = text.splitlines()
    if not lines[0].lstrip().startswith("/**"):
        body_lines = [f"{indent} * {ln.strip()}" if ln.strip() else f"{indent} *" for ln in lines]
        return "\n".join([f"{indent}/**", *body_lines, f"{indent} */"])

    if len(lines) == 1:
        return f"{indent}{lines[0].strip()}"

    formatted: list[str] = []
    for ln in lines:
        stripped = ln.strip()
        if not stripped:
            formatted.append(f"{indent} *")
        elif stripped.startswith("/**"):
            formatted.append(f"{indent}{stripped}")
        elif stripped == "*/":
            formatted.append(f"{indent} */")
        elif stripped.startswith("*"):
            formatted.append(f"{indent} {stripped}")
        else:
            formatted.append(f"{indent} * {stripped}")
    if not formatted[-1].rstrip().endswith("*/"):
        formatted.append(f"{indent} */")
    return "\n".join(formatted)


def _format_google_docstring(raw: str, indent: str) -> str:
    """Normalize LLM output into an indented Python triple-quoted docstring."""
    text = _strip_markdown_fences(raw)
    if not text:
        return f'{indent}"""Summary unavailable."""'

    # Extract only the first triple-quoted block to drop any echoed code.
    q_match = re.search(r'("""|\'\'\')(.*?)\1', text, flags=re.DOTALL)
    if q_match:
        text = f'"""{q_match.group(2)}"""'
    else:
        if not text.startswith('"""'):
            text = f'"""{text}'
        if not text.endswith('"""') or text == '"""':
            text = f'{text}"""'

    lines = text.splitlines()
    if len(lines) == 1:
        return f"{indent}{lines[0].strip()}"

    # Dedent interior lines relative to the smallest common indent after line 0.
    tail = lines[1:]
    non_empty_indents = [
        len(_leading_whitespace(ln)) for ln in tail if ln.strip()
    ]
    min_indent = min(non_empty_indents) if non_empty_indents else 0

    out = [f"{indent}{lines[0].strip()}"]
    for ln in tail:
        if not ln.strip():
            out.append("")
        else:
            out.append(f"{indent}{ln[min_indent:]}")
    return "\n".join(out)


def _slice_symbol_code(repo_root: Path, sym: TargetSymbol) -> str:
    """Extract exact source text for a symbol using byte offsets (line fallback)."""
    abs_path = (repo_root / sym.file_path).resolve()
    if not abs_path.is_file():
        return ""
    raw_bytes = abs_path.read_bytes()
    if (
        sym.start_byte is not None
        and sym.end_byte is not None
        and 0 <= sym.start_byte < sym.end_byte <= len(raw_bytes)
    ):
        return raw_bytes[sym.start_byte : sym.end_byte].decode("utf-8", errors="replace")

    lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
    start_idx = max(0, sym.start_line - 1)
    end_idx = min(len(lines), sym.end_line)
    return "\n".join(lines[start_idx:end_idx])


def select_target_symbols(
    repo_root: Path | str,
    *,
    file_filter: str | None = None,
    symbol_filter: str | None = None,
    include_documented: bool = False,
    upgrade_incomplete: bool = False,
    max_symbols: int | None = None,
) -> tuple[list[TargetSymbol], int]:
    """Select candidate symbols from `.codelens/graph.db` and count skipped documented ones."""
    root = Path(repo_root).resolve()
    db_path = root / ".codelens" / "graph.db"
    graph = load_graph_db(db_path)

    file_cache: dict[str, list[str]] = {}
    targets: list[TargetSymbol] = []
    skipped_documented = 0

    for node_id, attrs in graph.nodes(data=True):
        kind = attrs.get("kind")
        if kind not in _DOC_KINDS:
            continue
        file_path = attrs.get("file_path")
        name = attrs.get("name")
        language = attrs.get("language") or ""
        start_line = attrs.get("start_line")
        end_line = attrs.get("end_line") or start_line
        if not file_path or not name or not start_line:
            continue

        if file_filter and file_filter not in file_path:
            continue
        if symbol_filter:
            qual = f"{attrs['parent']}.{name}" if attrs.get("parent") else name
            if symbol_filter != name and symbol_filter != qual:
                continue

        if file_path not in file_cache:
            abs_path = (root / file_path).resolve()
            file_cache[file_path] = (
                abs_path.read_text(encoding="utf-8", errors="replace").splitlines()
                if abs_path.is_file()
                else []
            )
        lines = file_cache[file_path]
        parameters = list(attrs.get("parameters") or [])
        return_type = attrs.get("return_type")

        if language == "python":
            _, replace_end, _, existing_doc = _find_python_doc_span(lines, int(start_line))
        else:
            _, replace_end, existing_doc = _find_c_cpp_doc_span(lines, int(start_line))

        has_doc = replace_end is not None
        incomplete = (
            _is_doc_incomplete(
                existing_doc,
                language=str(language),
                kind=str(kind),
                parameters=parameters,
                return_type=return_type,
            )
            if has_doc
            else False
        )

        if has_doc and not include_documented and not (upgrade_incomplete and incomplete):
            skipped_documented += 1
            continue

        targets.append(
            TargetSymbol(
                symbol_id=str(node_id),
                file_path=str(file_path),
                language=str(language),
                kind=str(kind),
                name=str(name),
                parent=attrs.get("parent"),
                start_line=int(start_line),
                end_line=int(end_line),
                start_byte=attrs.get("start_byte"),
                end_byte=attrs.get("end_byte"),
                parameters=parameters,
                return_type=return_type,
                has_existing_doc=has_doc,
                is_incomplete_doc=incomplete,
            )
        )

    targets.sort(key=lambda s: (s.file_path, s.start_line, s.name))
    if max_symbols is not None and max_symbols >= 0:
        targets = targets[:max_symbols]
    return targets, skipped_documented


def _apply_entries_to_lines(
    original_lines: list[str], file_entries: list[DocEntry]
) -> list[str]:
    """Insert or replace docstring entries in file lines from bottom to top."""
    patched_lines = list(original_lines)
    for entry in sorted(file_entries, key=lambda e: e.insert_line, reverse=True):
        start_idx = max(0, min(len(patched_lines), entry.insert_line - 1))
        doc_lines = [f"{ln}\n" for ln in entry.docstring.splitlines()]
        if entry.replace_end_line is not None:
            end_idx = max(start_idx, min(len(patched_lines), entry.replace_end_line))
            patched_lines[start_idx:end_idx] = doc_lines
        else:
            patched_lines[start_idx:start_idx] = doc_lines
    return patched_lines


def build_unified_patch(repo_root: Path | str, entries: list[DocEntry]) -> str:
    """Build a non-destructive unified diff patch for all generated docstring entries."""
    root = Path(repo_root).resolve()
    by_file: dict[str, list[DocEntry]] = {}
    for entry in entries:
        by_file.setdefault(entry.file_path, []).append(entry)

    chunks: list[str] = []
    for file_path in sorted(by_file):
        abs_path = (root / file_path).resolve()
        if not abs_path.is_file():
            continue
        original_text = abs_path.read_text(encoding="utf-8", errors="replace")
        original_lines = original_text.splitlines(keepends=True)
        patched_lines = _apply_entries_to_lines(original_lines, by_file[file_path])

        diff = difflib.unified_diff(
            original_lines,
            patched_lines,
            fromfile=f"a/{file_path}",
            tofile=f"b/{file_path}",
            n=3,
        )
        chunk = "".join(diff)
        if chunk:
            chunks.append(chunk)

    return "\n".join(chunks)


def apply_doc_entries(
    repo_root: Path | str,
    entries: list[DocEntry],
    *,
    backup_root: Path | str | None = None,
) -> tuple[list[str], Path | None]:
    """Snapshot target files into a timestamped backup dir, then insert docstrings in-place."""
    if not entries:
        return [], None

    root = Path(repo_root).resolve()
    by_file: dict[str, list[DocEntry]] = {}
    for entry in entries:
        by_file.setdefault(entry.file_path, []).append(entry)

    existing_files = [
        file_path
        for file_path in sorted(by_file)
        if (root / file_path).resolve().is_file()
    ]
    if not existing_files:
        return [], None

    # Phase 1: Prepare patched content in memory & validate Python syntax before writing anything.
    prepared: dict[str, str] = {}
    for file_path in existing_files:
        abs_path = (root / file_path).resolve()
        original_lines = abs_path.read_text(encoding="utf-8", errors="replace").splitlines(
            keepends=True
        )
        patched_text = "".join(_apply_entries_to_lines(original_lines, by_file[file_path]))
        if file_path.endswith(".py"):
            try:
                ast.parse(patched_text, filename=file_path)
            except SyntaxError as exc:
                raise RuntimeError(
                    f"Aborted --write: generated docstring would break Python syntax in "
                    f"{file_path}:{exc.lineno}: {exc.msg}"
                ) from exc
        prepared[file_path] = patched_text

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    base_backup = (
        Path(backup_root).resolve()
        if backup_root is not None
        else root / ".codelens" / "backups"
    )
    backup_dir = base_backup / timestamp

    # Phase 2: Snapshot every target file before modifying anything.
    for file_path in existing_files:
        src = (root / file_path).resolve()
        dst = backup_dir / file_path
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    # Phase 3: Write validated files to disk.
    written_files: list[str] = []
    for file_path in existing_files:
        abs_path = (root / file_path).resolve()
        abs_path.write_text(prepared[file_path], encoding="utf-8")
        written_files.append(file_path)

    return written_files, backup_dir


def generate_docs_for_repo(
    repo_root: Path | str,
    *,
    cfg: CodeLensConfig,
    file_filter: str | None = None,
    symbol_filter: str | None = None,
    include_documented: bool = False,
    upgrade_incomplete: bool = False,
    max_symbols: int | None = None,
    output_json: Path | str | None = None,
    output_patch: Path | str | None = None,
    write: bool = False,
    backup_dir: Path | str | None = None,
    progress: bool = False,
    llm_fn: Callable[..., LLMResponse] = generate_chat,
) -> DocGenerationResult:
    """Generate docstrings via local SLM, export JSON + patch, and optionally write with backups."""
    root = Path(repo_root).resolve()
    targets, skipped_documented = select_target_symbols(
        root,
        file_filter=file_filter,
        symbol_filter=symbol_filter,
        include_documented=include_documented,
        upgrade_incomplete=upgrade_incomplete,
        max_symbols=max_symbols,
    )

    entries: list[DocEntry] = []
    file_cache: dict[str, list[str]] = {}
    total_targets = len(targets)

    for idx, sym in enumerate(targets, start=1):
        sym_t0 = time.perf_counter()
        if sym.file_path not in file_cache:
            abs_path = (root / sym.file_path).resolve()
            file_cache[sym.file_path] = (
                abs_path.read_text(encoding="utf-8", errors="replace").splitlines()
                if abs_path.is_file()
                else []
            )
        lines = file_cache[sym.file_path]
        code = _slice_symbol_code(root, sym)
        owner = f"{sym.parent}." if sym.parent else ""

        if sym.language == "python":
            style = "google"
            system_prompt = DOC_SYSTEM_PROMPT_GOOGLE
            insert_line, replace_end_line, indent, _ = _find_python_doc_span(
                lines, sym.start_line
            )
            # Strip any existing docstring from the code shown to the SLM so it doesn't echo it.
            if replace_end_line is not None:
                rel_start = max(0, insert_line - sym.start_line)
                rel_end = max(rel_start, replace_end_line - sym.start_line + 1)
                code_lines = code.splitlines()
                code = "\n".join(code_lines[:rel_start] + code_lines[rel_end:])
        else:
            style = "doxygen"
            system_prompt = DOC_SYSTEM_PROMPT_DOXYGEN
            insert_line, replace_end_line, _ = _find_c_cpp_doc_span(lines, sym.start_line)
            indent = (
                _leading_whitespace(lines[sym.start_line - 1])
                if 0 <= sym.start_line - 1 < len(lines)
                else ""
            )

        user_prompt = (
            f"File: {sym.file_path}:{sym.start_line}-{sym.end_line}\n"
            f"Language: {sym.language}\n"
            f"Symbol: {sym.kind} {owner}{sym.name}\n"
            f"Parameters: {', '.join(sym.parameters) if sym.parameters else '(none)'}\n"
            f"Return type: {sym.return_type or '(unspecified)'}\n\n"
            f"```{sym.language}\n{code.rstrip()}\n```"
        )

        resp = llm_fn(
            backend=cfg.llm_backend,
            base_url=cfg.llm_base_url,
            model=cfg.llm_model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            num_ctx=cfg.llm_num_ctx,
            temperature=cfg.llm_temperature,
            timeout=cfg.llm_timeout,
        )
        if progress:
            elapsed_s = time.perf_counter() - sym_t0
            print(
                f"[{idx}/{total_targets}] {sym.language:<6} "
                f"{sym.file_path}:{owner}{sym.name} ({elapsed_s:.1f}s)",
                file=sys.stderr,
                flush=True,
            )

        formatted = (
            _format_google_docstring(resp.content, indent)
            if style == "google"
            else _format_doxygen(resp.content, indent)
        )
        entries.append(
            DocEntry(
                symbol_id=sym.symbol_id,
                file_path=sym.file_path,
                language=sym.language,
                kind=sym.kind,
                name=sym.name,
                parent=sym.parent,
                start_line=sym.start_line,
                end_line=sym.end_line,
                style=style,
                insert_line=insert_line,
                docstring=formatted,
                has_existing_doc=sym.has_existing_doc,
                replace_end_line=replace_end_line,
                prompt_tokens=resp.prompt_eval_count,
                completion_tokens=resp.eval_count,
            )
        )

    patch_text = build_unified_patch(root, entries)
    codelens_dir = root / ".codelens"
    docs_json_path = Path(output_json).resolve() if output_json else codelens_dir / "docs.json"
    docs_patch_path = Path(output_patch).resolve() if output_patch else codelens_dir / "docs.patch"

    docs_json_path.parent.mkdir(parents=True, exist_ok=True)
    docs_patch_path.parent.mkdir(parents=True, exist_ok=True)

    written_files: list[str] = []
    created_backup_dir: Path | None = None
    if write and entries:
        written_files, created_backup_dir = apply_doc_entries(
            root,
            entries,
            backup_root=backup_dir,
        )

    result = DocGenerationResult(
        repo_root=root,
        entries=entries,
        patch_text=patch_text,
        docs_json_path=docs_json_path,
        docs_patch_path=docs_patch_path,
        skipped_documented=skipped_documented,
        model=cfg.llm_model,
        backend=cfg.llm_backend,
        written_files=written_files,
        backup_dir=created_backup_dir,
    )
    docs_json_path.write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
    docs_patch_path.write_text(patch_text, encoding="utf-8")
    return result
