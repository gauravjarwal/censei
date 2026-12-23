---
name: wrap-phase
description: Close a build phase. Checks the work against the original brief, runs everything, and brings the docs up to date.
---

# Wrap up a phase

1. Re-read the original assignment, not a summary of it. List anything this phase missed.
2. Run `make check` and `make eval-fast` (from phase 2). Fix failures; don't explain them away.
3. In `docs/REQUIREMENTS.md`, mark `done` only what the audit shows as `ready`, and only if the proof is meaningful.
4. Update `docs/DECISIONS.md` with new, changed and rejected choices. Update `docs/TECH_SPEC.md` where the build differs.
5. Update `CLAUDE.md`: current phase, code map, commands, new traps. Delete what is no longer true.
6. A mistake made twice becomes a rule, a test or a hook.
7. Update `PROGRESS.md`: what is done, what is next, open questions, every request still waiting.
8. After phases 4 and 6: give a fresh reviewer only the brief and the repo, and ask what is missing or weak.
