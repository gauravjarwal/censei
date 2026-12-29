# Requirements

Everything the assignment asks for, where it is met, and what proves it.
`make audit` checks this table: a requirement can only be `done` while its proof exists and passes.

**Proof types**
- `test`: at least one test marked `@pytest.mark.req("R…")`, all of them passing, none skipped
- `eval:<category>`: at least 80% of that category passed in the saved run, `evals/baseline.json`
- `file:<path>`: the file exists and has no TODO left in it

| Id | Requirement | Where | Proof | Status |
|---|---|---|---|---|
| R1 | Answer specific questions about the documents | `tools/`, `agent/` | eval:lookup | done |
| R2 | Summarize a document or a section | `skills/summarize` | eval:summary | done |
| R3 | Charts and tables, shown inline in the chat | `skills/chart`, `skills/table`, `ui/` | test + eval:artifact | done |
| R4 | Questions that need computation | `skills/compute`, `sandbox/` | eval:compute | done |
| R5 | Say so when the documents have no answer | `agent/`, `verify/` | eval:refusal | done |
| R6 | Remember earlier turns and use them | `agent/` | test + eval:multi_turn | done |
| R7 | Cite every factual claim with page and snippet | `verify/` | test + eval:citation | done |
| R8 | Python, FastAPI, and Streamlit or Chainlit | `api/`, `ui/` | test | done |
| R9 | Real LLM calls, with a model that supports tool use | `agent/` | eval:lookup | done |
| R10 | Execute code, capture stdout and stderr, handle errors cleanly | `sandbox/`, `tools/python.py` | test | done |
| R11 | Handle queries, summaries and artifacts differently | `skills/` | test | done |
| R12 | Declarative markdown instructions the agent discovers at runtime | `skills/` | test | done |
| R13 | Local filesystem as working memory: notes, artifacts, history, intermediate state | `agent/` | test | done |
| R14 | Clear hand-offs between tools, agent and LLM | `contracts.py` | file:DESIGN.md | done |
| R15 | Tests for code execution, retrieval, citations and tools | `tests/` | test | done |
| R16 | Typed contracts between components | `contracts.py` | test | done |
| R17 | Modular structure that is easy to navigate | `src/censei/` | test | done |
| R18 | `docker compose up` starts the full system | `docker-compose.yml` | file:docs/proof/clean_clone.md | open |
| R19 | See which calls fired, what they returned and which tools ran | `turn_steps` table, `telemetry.py`, `ui/` | test | done |
| R20 | Pinned dependencies | `uv.lock`, image digests | test | done |
| R21 | README, and a DESIGN.md that explains decisions and corners cut | | file:README.md + file:DESIGN.md | done |
| R22 | Failure analysis: 3 inputs, root cause, proposed fix | | file:DESIGN.md | done |
| R23 | Quick to set up and run on another machine | `README.md` | file:docs/proof/clean_clone.md | open |
| R24 | Walkthrough video of about 5 minutes | | file:docs/proof/video.md | open |
| R25 | The assignment's six example questions, asked in 14 ways (12 pass, see `DESIGN.md`) | | eval:brief_examples | done |
