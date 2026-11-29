# CodeLens-Local

**Air-Gapped Codebase Understanding and Documentation Engine via AST, Static Graph Analysis & Local SLMs**

CodeLens-Local is an offline, non-destructive codebase intelligence tool for **C, C++, and Python** repositories. It uses deterministic AST parsing (`tree-sitter` + optional `libclang`) to map code structure, dependencies, and call graphs *before* interacting with a quantized local Small Language Model (`Qwen2.5-Coder-7B-Instruct` GGUF `Q4_K_M` via `llama.cpp`, `<6 GB` VRAM/RAM).

---

## Documentation (`documents/`)

- [01-architecture-and-design-choices.md](documents/01-architecture-and-design-choices.md) — Agreed tech stack, language scope, and non-destructive design rules.
- [02-features-and-use-cases.md](documents/02-features-and-use-cases.md) — Core features, use cases, interfaces (CLI, MCP, Web UI), and target metrics.
- [03-step-by-step-roadmap.md](documents/03-step-by-step-roadmap.md) — Incremental, one-step-at-a-time build plan.
- [04-agent-memo.md](documents/04-agent-memo.md) — Handoff memo for future development sessions.

---

## Running Without Calling `python` or SSH

Once built, CodeLens-Local is designed to run as a normal local command or standalone binary:
1. **Installed CLI command (`codelens`):** Packaged with `[project.scripts]` and installed via `pipx install .` (or `pip install -e .`), so you simply run `codelens <repo_path>` from any terminal without invoking `python file.py`.
2. **Standalone single-file binary:** Can be bundled with `PyInstaller` or `Nuitka` into a single native executable (`./codelens`) for air-gapped workstations that do not even have Python installed.
3. **Local Web UI:** `codelens serve <repo_path>` opens a local browser interface (`http://127.0.0.1:8765`) with zero external network calls.
