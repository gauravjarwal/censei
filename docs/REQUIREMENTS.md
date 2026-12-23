# Requirements

Everything the assignment asks for, where it is met, and what proves it.
`make audit` checks this table: a requirement can only be `done` while its proof exists and passes.

**Proof types**
- `test`: at least one test marked `@pytest.mark.req("R…")`, all of them passing, none skipped
- `eval:<category>`: that category has results in `evals/baseline.json`
- `file:<path>`: the file exists and has no TODO left in it

| Id | Requirement | Where | Proof | Status |
|---|---|---|---|---|
| R1 | Answer specific questions about the documents | `tools/`, `agent/` | eval:lookup | open |
| R2 | Summarize a document or a section | `skills/summarize` | eval:summary | open |
| R3 | Charts and tables, shown inline in the chat | `skills/chart`, `skills/table`, `ui/` | test + eval:artifact | open |
| R4 | Questions that need computation | `skills/compute`, `sandbox/` | eval:compute | open |
| R5 | Say so when the documents have no answer | `agent/`, `verify/` | eval:refusal | open |
| R6 | Remember earlier turns and use them | `agent/` | test + eval:multi_turn | open |
| R7 | Cite every factual claim with page and snippet | `verify/` | test + eval:citation | open |
| R8 | Python, FastAPI, and Streamlit or Chainlit | `api/`, `ui/` | test | open |
| R9 | Real LLM calls, with a model that supports tool use | `agent/` | eval:lookup | open |
| R10 | Execute code, capture stdout and stderr, handle errors cleanly | `sandbox/`, `tools/python.py` | test | done |
| R11 | Handle queries, summaries and artifacts differently | `skills/` | test | open |
| R12 | Declarative markdown instructions the agent discovers at runtime | `skills/` | test | open |
| R13 | Local filesystem as working memory: notes, artifacts, history, intermediate state | `agent/` | test | open |
| R14 | Clear hand-offs between tools, agent and LLM | `contracts.py` | file:DESIGN.md | open |
| R15 | Tests for code execution, retrieval, citations and tools | `tests/` | test | open |
| R16 | Typed contracts between components | `contracts.py` | test | open |
| R17 | Modular structure that is easy to navigate | `src/censei/` | test | open |
| R18 | `docker compose up` starts the full system | `docker-compose.yml` | file:docs/proof/clean_clone.md | open |
| R19 | See which calls fired, what they returned and which tools ran | `telemetry/`, `ui/` | test | open |
| R20 | Pinned dependencies | `uv.lock`, image digests | test | done |
| R21 | README, and a DESIGN.md that explains decisions and corners cut | | file:README.md + file:DESIGN.md | open |
| R22 | Failure analysis: 3 inputs, root cause, proposed fix | | file:FAILURE_ANALYSIS.md | open |
| R23 | Quick to set up and run on another machine | `README.md` | file:docs/proof/clean_clone.md | open |
| R24 | Walkthrough video of about 5 minutes | | file:docs/proof/video.md | open |
| R25 | All six example questions from the assignment work | | eval:brief_examples | open |
