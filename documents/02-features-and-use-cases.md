# Features, Use Cases & Target Metrics

## 1. Core Features
1. **Non-Destructive AST & Dependency Parser:**
   - Extracts functions, methods, classes, structs, namespaces, parameters, return types, and exact `file:line` / byte offsets.
   - Maps `#include` / `import` dependencies and function call graphs.
   - Extracts function-level control-flow sequences (branches, loops, calls, returns).
2. **Automated Schema & Flowchart Generator:**
   - Deterministic AST-to-Mermaid generator for UML `classDiagram`, `#include` `flowchart LR`, and control-flow `flowchart TD`.
3. **Standardized Docstring Synthesis:**
   - **C / C++:** Doxygen (`@brief`, `@param[in,out]`, `@return`, `@note`).
   - **Python:** Google style (`Args:`, `Returns:`, `Raises:`).
   - Dry-run `.patch` + JSON/Markdown export by default; `--write` with automatic backup snapshot.
4. **Hybrid RAG Q&A:**
   - Combines vector similarity search over AST-isolated symbols with 1-hop/2-hop call-graph expansion.
   - Answers architectural questions with exact `file:line` citations.
5. **Interfaces:**
   - **CLI (`codelens`):** `run`, `index`, `doc`, `diagram`, `ask`, `mcp`, `serve`.
   - **Local MCP Server:** Exposes AST search, call-graph traversal, diagrams, docstrings, and Hybrid RAG tools to local LLM clients.
   - **Offline Web UI (Phase 2):** `FastAPI` + local `HTML/HTMX` + bundled `Mermaid.js` (zero CDN calls).

---

## 2. Primary Use Cases
- **Onboarding to Legacy Air-Gapped Codebases:** Point `codelens` at an unfamiliar 20k+ line C/C++ repository to visualize class/include structure and trace where subsystems (e.g., telemetry buffers, packet handlers) are implemented and called.
- **Safe Documentation Backfill:** Generate compliant Doxygen/Google docstrings for undocumented legacy functions without altering compiled logic.
- **Local AI Agent Grounding (MCP):** Give local coding assistants deterministic call-graph and AST lookup tools instead of blind text grep.

---

## 3. Evaluation Metrics (from Proposal)
- **Dependency Resolution:** `>95%` accuracy on complex C/C++ `#include` graphs.
- **Schema Extraction:** Valid UML class mapping & control-flow execution sequences.
- **Docstring Compliance:** Generated comments pass Doxygen / Sphinx schema checks with zero logic changes.
- **Hardware Footprint:** `<6 GB` VRAM/RAM on local workstations with zero outbound network traffic.
