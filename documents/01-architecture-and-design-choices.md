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
