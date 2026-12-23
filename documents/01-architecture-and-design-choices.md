# Architecture & Design Choices

## 1. Core Principle
Never feed raw, arbitrarily chunked text to an LLM first. Instead:
1. **Deterministic Static Analysis First:** Parse exact syntax trees (ASTs), `#include` / `import` graphs, class hierarchies, and call graphs.
2. **Dual-Representation Index:** Store structural relationships in a graph database and functional summaries in a local vector store.
3. **Local SLM Last:** Pass only exact, AST-isolated context + graph neighbors to a local quantized 7B model (`<6 GB` VRAM/RAM) with zero internet traffic.

---

## 2. Agreed Design Decisions

| Decision Area | Choice | Rationale |
| :--- | :--- | :--- |
| **Target Languages** | C, C++, and Python | Covers both the PDF proposal (C/C++ defense/embedded) and `.md` notes (C++ & Python). |
| **AST & Static Analysis** | `tree-sitter` primary + optional `libclang` when `compile_commands.json` exists | `tree-sitter` works without compiling the target repo; `libclang` boosts C/C++ macro/overload/include accuracy above 95%. |
| **Graph Store** | `SQLite` + `NetworkX` | Zero-daemon, single-file `.codelens/graph.db` per repo; supports fast k-hop caller/callee and `#include` traversal. |
| **Vector Store & Embeddings** | `LanceDB` + `fastembed` (local ONNX) | Embedded on disk (`.codelens/vectors/`), no external server or heavy PyTorch runtime required. |
| **Local SLM Runtime** | `llama.cpp` (`llama-cpp-python` or `llama-server`) with `Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf` | Fits within `<6 GB` VRAM/RAM on workstation GPUs (e.g., RTX 3070 8 GB) and runs 100% air-gapped. |
| **Docstring Delivery** | Dry-run `.patch` + `.codelens/docs.json` by default; `--write` inserts in-place after creating a timestamped backup | Preserves source safety by default while allowing opt-in in-place Doxygen (C/C++) and Google-style (Python) docstrings. |
| **Delivery Phases** | Phase 1: Core Engine + CLI + Local MCP Server + machine-readable docs.<br>Phase 2: `FastAPI` + lightweight offline Web UI (`HTML/HTMX` + local `Mermaid.js`). | Keeps core intelligence decoupled from the browser UI and immediately usable by both humans and local LLM agents. |

---

## 3. Hybrid RAG & Incremental Indexing Decisions (Sprint 3)

| Decision Area | Choice | Rationale |
| :--- | :--- | :--- |
| **Chunking Strategy** | Context-enriched AST-isolated chunks (`function`, `method`, `class`, `struct`) | Uses exact `start_byte:end_byte` slices prepended with `file:line`, `language`, `kind`, `parent`, and `signature`. Never splits functions in half and gives short bodies semantic identity. Capped at `6000` chars to respect embedding token limits. |
| **Incremental Sync** | SHA-256 `content_hash` + `mtime` in SQLite `files` table, mirrored per row in LanceDB | Embedding inference is the slowest indexing step. Comparing SHA-256 hashes (instead of only timestamps) guarantees unchanged files are skipped and modified/deleted symbols are replaced in-place via delta delete+insert. |
| **Default Embedding Model** | `BAAI/bge-small-en-v1.5` (384-dim ONNX via `fastembed`) | Small, fast on CPU, no PyTorch dependency, and strong baseline accuracy for code+signature retrieval. Configurable via `--model-name`. |
| **Air-Gapped Model Loading** | `--cache-dir` + `--local-files-only` flags | Model files are cached once on a connected machine (or copied offline); runtime commands enforce zero outbound network calls when `--local-files-only` is set. |
| **Optional Extras** | `pip install -e ".[rag]"` (`lancedb`, `fastembed`) | Keeps Sprint 1–2 static analysis and CI lightweight. Note: environments with NumPy `1.26.x` should pin `pyarrow>=16,<20` because `pyarrow 27+` requires NumPy `2.0+`. |
| **Retrieval Pipeline** | Vector top-k (`LanceDB`) → 1-hop/2-hop graph expansion (`NetworkX`) → local SLM (`llama.cpp` / Ollama) | Vector search captures *meaning* (fuzzy queries), while the graph captures *structure* (exact callers/callees, inheritance, `#include`s). Every retrieved block keeps exact `file:line` citations for strict grounding. |
| **Local SLM Runtime & Guardrail** | Loopback-only HTTP client (`ollama` default + `openai`-compatible `llama-server`) via `config.py` / `.env` | Zero extra Python deps (`urllib.request`), avoids CUDA build pain & cold starts, allows dynamic localhost ports via `.env` (`CLI > env > .env > defaults`), and strictly blocks non-loopback hosts (`127.0.0.1`, `localhost`, `::1`). |
| **Default SLM & Context Budget** | `qwen2.5-coder:3b`, `-k 3`, `--hops 1`, `--max-chars 8000`, `num_ctx=8192` | Small 3B model fits easily in ~2 GB VRAM and stays fast/focused for summaries, docstrings, and Q&A (`7b` selectable via `-m` or `.env`). Explicit `num_ctx=8192` prevents Ollama from silently truncating prompts at 2048/4096. |
