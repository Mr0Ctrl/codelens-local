# Agent Handoff Memo (Read Before Writing Any Code)

## Context
The user reset the repository back to a clean slate because the previous session generated too much code too quickly without step-by-step verification or user understanding.

## Strict Working Rules for Future Sessions
1. **Go ONE small step at a time** (following `documents/03-step-by-step-roadmap.md`).
2. **Never dump multiple subsystems in one turn.** Build one small, focused piece, explain what it does and why, and run a concrete demo/test with the user so they have full control and understanding.
3. **Verify real behavior, not just mocks:** Do not claim a feature works end-to-end if it only ran against a fallback/stub (e.g., verify real `fastembed` / `llama.cpp` / `libclang` when those steps are reached).
4. **Commit small, clean steps** only after the user is satisfied with that step.
5. **Respect air-gapped & non-destructive guarantees:** Zero external network calls at runtime, zero CDN dependencies in Web UI, and `--write` must always create a backup before touching source files.
6. **Workspace state:** Only `CodeLens-Local Proposal (1) (1).pdf`, `README.md`, and `documents/` exist at the start. No `.git` history exists yet.
