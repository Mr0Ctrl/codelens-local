# Engineering Review & Portfolio Standards (Sprint 2 Checkpoint)

This document captures the architectural review, known technical debt, static-analysis edge cases, and portfolio-readiness standards established after Sprint 2.

---

## 1. Strengths to Preserve
- **Core Niche:** Air-gapped C, C++, and Python intelligence using *deterministic static analysis first, local SLM last*—never feeding arbitrary raw text chunks to an LLM.
- **Clean Layered Architecture:** `scanner.py` → `parsers/` → `ast_models.py` → `graph_store.py` → `diagrammer.py` → `cli.py`, connected by an immutable `ParsedFile` contract and `.codelens/graph.db`.
- **Real Static Analysis:** Real `tree-sitter` grammars (C, C++, Python), optional real `libclang` + `compile_commands.json` enrichment, branching CFGs (`--depth` call-expansion and nesting contraction), and Python `__init__.py` relative/submodule resolution.
- **Disciplined Workflow:** Atomic Conventional Commits, fast deterministic tests, and noise-free CLI defaults (skipping `tests/` and `ext:*` by default).

---

## 2. Technical Debt & Refactoring Targets
1. **Modularize `cli.py`:** Currently ~560 lines; split subcommands into `src/codelens/commands/` before adding `ask`, `doc`, `mcp`, and `serve`.
2. **Split `graph_store.py`:** Currently ~640 lines mixing graph building, import/include resolution, SQLite IO, and k-hop traversal.
3. **Deduplicate Parser Helpers:** Extract `_node_text` and `_compact_label` shared by `python_parser.py` and `c_cpp_parser.py`.

---

## 3. Known Static-Analysis Edge Cases
- **Nested Python Functions:** Inner helper functions (e.g., `walk_if`, `walk_node`) currently receive `parent=None` and appear as top-level functions in `--type structure`.
- **Full Rebuild on `codelens index`:** Currently drops and rebuilds `.codelens/graph.db` on every run; Sprint 3 should add `file_hash` / `mtime` incremental indexing for 20k+ line repositories.
- **Name-Only Call Resolution Fallback:** Without `libclang`, `obj.run()` picks the first matching `run()` in the repo when multiple classes share a method name.
- **Root `.gitignore` Only:** `scanner.py` currently reads only the root `.gitignore`, not nested subdirectory `.gitignore` files.

---

## 4. Public Repository / Portfolio Checklist
- [x] Remove personal identifiers (student ID / personal email from proposal PDF) from working tree *(note: rewrite git history with `git filter-repo` before pushing to a public remote if root commit `2870013` still contains the PDF)*.
- [x] Add `LICENSE` (MIT) and GitHub Actions CI (`.github/workflows/ci.yml`).
- [x] Upgrade `README.md` with architecture diagram, 30-second Quickstart, CLI examples, and feature status.
- [x] Bundle `examples/sample_cpp_py/` (including `compile_commands.json`) for instant demos.
- [ ] Complete Sprints 3 & 4 (Hybrid RAG + Local SLM + Non-Destructive Docstrings + MCP Server).
- [ ] Publish measured benchmark table (`>95%` include accuracy, indexing time, `<6 GB` VRAM/RAM) in `README.md`.
