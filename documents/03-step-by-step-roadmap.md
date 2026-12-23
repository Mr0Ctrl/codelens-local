# Agile Step-by-Step Development Roadmap

Each task below must be **small, runnable, understood, and verified by the user** before starting the next task.

---

## Sprint 1: Foundation & Deterministic AST Parsing
- [x] **Task 1.1 — Repo Init, Packaging & Minimal CLI**
  - Initialize `.git`, `.gitignore`, `pyproject.toml`, and `src/codelens/` layout with `codelens --help` and `codelens --version`.
- [x] **Task 1.2 — Air-Gapped File Scanner**
  - Discover `.c/.h`, `.cpp/.hpp/.cc/.cxx/.hh/.hxx`, and `.py` files respecting `.gitignore` (`codelens scan`).
- [x] **Task 1.3 — Tree-Sitter Python AST Extractor**
  - Extract Python functions, classes, methods, parameters, return types, imports, and `file:line` spans (`codelens symbols`).
- [x] **Task 1.4 — Tree-Sitter C/C++ AST Extractor**
  - Extract C/C++ `#include`s, namespaces, structs, classes, base classes, methods, and free functions (`codelens symbols`).

---

## Sprint 2: Dependency, Call Graph & Deterministic Diagrams
- [x] **Task 2.1 — SQLite + NetworkX Graph Store (`.codelens/graph.db`)**
  - Persist `CONTAINS`, `IMPORTS`, `INCLUDES`, and `INHERITS` edges in SQLite and support k-hop queries (`codelens index`, `codelens graph`).
- [x] **Task 2.2 — Call-Graph & Control-Flow Extraction**
  - Extract `CALLS` edges and ordered per-function control-flow steps (`codelens flow`).
- [x] **Task 2.3 — Optional `libclang` Enrichment (`compile_commands.json`)**
  - Resolve `-I` include paths, C++ function overloads, and macro-expanded functions when `compile_commands.json` and `libclang` are present.
- [x] **Task 2.4 — Deterministic Mermaid & JSON/MD Exporter**
  - Implement `codelens diagram` for UML `classDiagram`, `#include`/`import` `flowchart LR`, control-flow `flowchart TD` (with `--depth` call-expansion & nesting cap), and folder/file `--type structure`, plus JSON/Markdown export.
- [x] **Task 2.5 — Architecture Hardening, Refactor & Demo Polish**
  - Split `cli.py` into `src/codelens/commands/` subcommand modules.
  - Extract shared Tree-Sitter helpers (`_node_text`, `_compact_label`) into a common parser utility.
  - Split `graph_store.py` responsibilities (graph builder, SQLite persistence, k-hop query).
  - Fix nested Python function `parent` scoping so inner helpers don't appear as top-level functions in `--type structure`.
  - Support nested subdirectory `.gitignore` files in `scanner.py`.
  - Bundle `examples/sample_cpp_py/` (with `compile_commands.json`) for a 10-second out-of-the-box demo.

---

## Sprint 3: Local Embeddings & Local SLM (Hybrid RAG)
- [x] **Task 3.1 — Incremental Indexing & Local Vector Store (`LanceDB` + `fastembed`)**
  - Track `file_hash` / `mtime` in SQLite `files` table so `codelens index` only re-parses and re-embeds modified files.
  - Embed AST-isolated symbol blocks locally into `.codelens/vectors/` with zero outbound network calls.
- [x] **Task 3.2 — Hybrid Retriever (Vector + Graph Expansion)**
  - Combine vector top-k hits with 1-hop/2-hop NetworkX caller/callee and include context, preserving `file:line` citations (`codelens context`).
- [x] **Task 3.3 — Local SLM Integration (Ollama / `llama-server` + `qwen2.5-coder:3b`/`7b`)**
  - Zero-dependency loopback-only HTTP client, `.env` config loader (`CLI > env > .env > defaults`), explicit `num_ctx=8192`, and `codelens ask "<question>"` with verified `file:line` citations.
- [x] **Task 3.4 — Evaluation & Token-Savings Benchmark Suite**
  - Add reproducible benchmark script measuring `#include` resolution accuracy (`>95%` target), **token savings** (naive full-file reads vs. `codelens context`), indexing speed, and RAM/VRAM footprint (`<6 GB`).

---

## Sprint 4: Non-Destructive Docstring Engine & MCP Server
- [ ] **Task 4.1 — Docstring Synthesis & Dry-Run `.patch` / JSON Export**
  - Implement `codelens doc` generating Doxygen (C/C++) and Google-style (Python) docstrings into `.codelens/docs.json` and unified `.patch` files.
- [ ] **Task 4.2 — Safe `--write` Mode with Timestamped Backups**
  - Snapshot target files to a timestamped backup directory before inserting docstrings in-place.
- [ ] **Task 4.3 — Local MCP Server (`stdio`)**
  - Implement `codelens mcp` exposing AST search, call-graph traversal, Mermaid diagrams, docstrings, and Hybrid RAG tools over `stdio`.

---

## Sprint 5: Offline Web UI & Standalone Distribution *(Optional / Deferred)*
- [ ] **Task 5.1 — FastAPI Backend & Repo Explorer API**
  - Implement `codelens serve <repo>` serving local JSON/HTML endpoints on `127.0.0.1:8765` with zero external requests *(only after CLI + SLM + Docstrings + MCP are complete)*.
- [ ] **Task 5.2 — Offline HTMX + Bundled `Mermaid.js` UI**
  - Bundle `HTMX` and `Mermaid.js` locally (zero CDN calls) for interactive symbol search, diagrams, and Q&A.
- [ ] **Task 5.3 — Standalone Binary Packaging (`PyInstaller` / `pipx`)**
  - Bundle `codelens` into a single native executable for air-gapped workstations without Python, and publish measured benchmarks + rendered diagrams in `README.md`.
