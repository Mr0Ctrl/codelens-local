# Step-by-Step Development Roadmap

Each step below must be **small, runnable, understood, and verified by the user** before starting the next step.

1. **Step 1 — Packaging & Minimal CLI Entrypoint**
   - `pyproject.toml` + `codelens --help` installed as a local CLI command.
2. **Step 2 — File Scanner & Tree-Sitter AST Extractor**
   - Scan C/C++/Python files respecting `.gitignore`, print extracted symbols and `file:line` spans, and verify on a small sample repo.
3. **Step 3 — Dependency & Call-Graph Builder (`SQLite` + `NetworkX`)**
   - Extract `#include`, `import`, inheritance, and `calls` edges; add optional `libclang` enrichment for `compile_commands.json`.
4. **Step 4 — Deterministic Mermaid Diagram & JSON/MD Exporter**
   - Generate valid UML class diagrams, include graphs, and control-flow diagrams directly from the AST graph.
5. **Step 5 — Local Embeddings & Vector Search (`LanceDB` + `fastembed`)**
   - Index AST-isolated symbols locally (no cloud calls) and verify semantic search results.
6. **Step 6 — Local SLM Integration (`llama.cpp` / `Qwen2.5-Coder-7B-Q4_K_M`)**
   - Connect real local GGUF inference, verify `<6 GB` VRAM/RAM footprint, and test Hybrid RAG Q&A with `file:line` citations.
7. **Step 7 — Non-Destructive Docstring Engine (`--write` + Backup)**
   - Generate Doxygen/Google `.patch` diffs by default and test `--write` with automatic backups.
8. **Step 8 — Local MCP Server (`FastMCP` / `MCPServer`)**
   - Expose AST, call-graph, diagram, and RAG tools over `stdio` and test with an MCP client.
9. **Step 9 — Phase 2 Offline Web UI (`FastAPI` + `HTMX` + bundled `Mermaid.js`)**
   - Build and verify the zero-CDN local browser interface.
10. **Step 10 — Standalone Binary Packaging**
    - Package `codelens` into a standalone executable (`PyInstaller` / `pipx`) so it runs without calling `python`.
