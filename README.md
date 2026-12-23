# CodeLens-Local

**Air-Gapped Codebase Understanding & Documentation Engine via AST, Static Graph Analysis, and Local SLMs**

CodeLens-Local is an offline, non-destructive codebase intelligence tool for **C, C++, and Python** repositories. Instead of feeding arbitrary raw text chunks to a cloud LLM, it builds a deterministic AST + dependency/call graph first (`tree-sitter` + optional `libclang` stored in SQLite + NetworkX), and pairs it with local embeddings and a quantized local Small Language Model (`Qwen2.5-Coder-7B-Instruct` GGUF `Q4_K_M` via `llama.cpp`, `<6 GB` VRAM/RAM) with **zero outbound network traffic**.

---

## Architecture

```mermaid
flowchart LR
    Repo["C / C++ / Python Repo"] --> Scanner["scanner.py<br/>(.gitignore aware)"]
    Scanner --> Parsers["Tree-Sitter Parsers<br/>+ Optional libclang"]
    Parsers --> Graph["SQLite + NetworkX<br/>(.codelens/graph.db)"]
    Graph --> Diagram["diagrammer.py<br/>(Mermaid / MD / JSON)"]
    Graph --> HybridRAG["Hybrid RAG (Sprint 3)<br/>LanceDB + fastembed + llama.cpp"]
    HybridRAG --> Outputs["CLI / Docstrings / MCP / Offline Web UI"]
```

---

## Quickstart

```bash
# 1. Create virtual environment and install in editable mode
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Optional: enable libclang enrichment when compile_commands.json is present
pip install -e ".[clang]"

# Optional: enable local vector search & Hybrid RAG (LanceDB + fastembed)
pip install -e ".[rag]"
```

### Core CLI Commands (Available Now)

```bash
# Scan repository (ignores tests/ and .gitignore entries by default)
codelens scan .

# Extract AST symbols, signatures, and imports/includes
codelens symbols .

# Build & persist the AST, dependency, call, and control-flow graph (.codelens/graph.db)
codelens index .

# Query k-hop callers, callees, and file dependencies
codelens graph . --query cli.py --hops 1

# Inspect control-flow steps for a function
codelens flow . --symbol _cmd_scan

# Generate deterministic Mermaid diagrams (class | deps | flow | structure)
codelens diagram . --type structure --path src/codelens
codelens diagram . --type deps
codelens diagram . --type flow --symbol _cmd_scan --depth 1
codelens diagram . --type flow --symbol _cmd_scan --depth -1 --format md --out .codelens/flow.md

# Local embeddings, Hybrid RAG context, and grounded SLM Q&A (zero cloud tokens)
codelens embed .
codelens search "where do we resolve python relative imports" . -k 3
codelens context "telemetry buffer push" examples/sample_cpp_py -k 3 --hops 1
codelens ask "How does run_pipeline work?" examples/sample_cpp_py
```

*(Configure local LLM backend/port/model via `.env` — see [.env.example](.env.example). Pass `--include-tests` on `scan`/`symbols`/`index` to include `tests/`, `--include-external` on `graph`/`diagram`/`context`/`ask` for stdlib/third-party nodes, and `--local-files-only` for strict offline embedding.)*

---

## Feature Status

- [x] **Sprint 1 — File Scanner & Tree-Sitter AST Extractors:** `.gitignore`-aware C/C++/Python discovery, exact `file:line` & byte spans.
- [x] **Sprint 2 — Static Graph, Call Graph, `libclang` & Mermaid Exporter:** SQLite + NetworkX graph store (`CONTAINS`, `IMPORTS`, `INCLUDES`, `INHERITS`, `CALLS`), optional `compile_commands.json` enrichment, and deterministic UML/dependency/structure/CFG Mermaid diagrams.
- [x] **Sprint 3.1–3.3 — Local Embeddings, Hybrid RAG & Local SLM (`codelens embed/search/context/ask`):** Incremental SHA-256 indexing, `LanceDB` + `fastembed`, priority BFS graph expansion, loopback-only Ollama/`llama-server` client (`qwen2.5-coder:3b` default, `7b` supported).
- [ ] **Sprint 3.4 — Evaluation & Token-Savings Benchmark Suite.**
- [ ] **Sprint 4 — Non-Destructive Docstrings & Local MCP Server:** Dry-run `.patch` + `--write` with timestamped backups (`codelens doc`) and `stdio` MCP server (`codelens mcp`).
- [ ] **Sprint 5 — Offline Web UI & Standalone Binary:** Zero-CDN `FastAPI` + `HTMX` + bundled `Mermaid.js` (`codelens serve`) and `PyInstaller` / `pipx` packaging.

---

## Running Tests

```bash
pytest -v
```

---

## Documentation (`documents/`)

- [01-architecture-and-design-choices.md](documents/01-architecture-and-design-choices.md) — Agreed tech stack, language scope, and non-destructive design rules.
- [02-features-and-use-cases.md](documents/02-features-and-use-cases.md) — Core features, use cases, interfaces (CLI, MCP, Web UI), and target metrics.
- [03-step-by-step-roadmap.md](documents/03-step-by-step-roadmap.md) — Agile sprint & task backlog.
- [04-engineering-review.md](documents/04-engineering-review.md) — Architecture review, technical debt, and portfolio checklist.
