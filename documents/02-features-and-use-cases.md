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

## 2. Primary Use Cases & Product Positioning
- **Understanding Rapidly AI-Generated Code:** Map structure, call graphs, and branching control flow (`codelens diagram`, `codelens flow`) in fast-moving codebases so humans regain clarity. *(Future lightweight `codelens audit`: flag circular dependencies, uncalled functions, deeply nested blocks, and undocumented public symbols with zero LLM tokens.)*
- **Cutting AI Agent Token Burn (MCP):** Give coding assistants deterministic AST, call-graph, and budget-bounded Hybrid RAG tools (`codelens context`, `codelens mcp`) over `stdio` so agents stop burning tens of thousands of tokens reading full files blindly.
- **Local SLM Offload for Safe Documentation:** Offload docstring generation and minimal code-summary tasks to a quantized local SLM (`Qwen2.5-Coder-7B-Instruct-Q4_K_M`) instead of burning expensive frontier-model tokens—generating compliant Doxygen/Google docstrings for both humans and LLMs.
- **Onboarding to Legacy Air-Gapped Codebases:** Point `codelens` at an unfamiliar 20k+ line C/C++ repository with zero outbound network traffic.

### Interface Focus Decision
- **Primary front doors:** **CLI (`codelens`)** for humans and **on-demand `stdio` MCP (`codelens mcp`)** for AI agents.
- **Deferred / Optional:** Offline Web UI (`codelens serve`) — deferred until CLI, SLM, Docstrings, and MCP prove real usage, since VS Code and GitHub already render exported Mermaid `.md` files.

### SLM Scope Discipline (Avoiding Scope Drift)
- **Primary job of the local SLM:** Narrow, grounded tasks over exact AST slices — generating standardized Doxygen/Google-style docstrings and concise block summaries without burning cloud tokens.
- **Secondary helper:** `codelens ask` provides lightweight architectural Q&A using Hybrid RAG + exact `file:line` citations.
- **Explicit non-goal:** Do **not** over-engineer the 3B local SLM or `codelens ask` into a general-purpose coding chatbot or adversarial prompt guard (e.g., chasing off-topic requests like recipes or standalone Fibonacci code). Systematic groundedness and off-topic refusal checks belong in the **Task 3.4** evaluation suite.

---

## 3. Evaluation Metrics
- **Dependency Resolution:** `>95%` accuracy on complex C/C++ `#include` graphs.
- **Token Savings:** Side-by-side comparison of naive full-file agent reads vs. `codelens context` (exact `file:line` citations, fewer tokens).
- **Schema Extraction:** Valid UML class mapping, folder/file structure diagrams, & branching control-flow execution sequences.
- **Docstring Compliance:** Generated comments pass Doxygen / Sphinx schema checks with zero logic changes.
- **Hardware Footprint:** `<6 GB` VRAM/RAM on local workstations with zero outbound network traffic.
