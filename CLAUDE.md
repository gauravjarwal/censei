# Censei

A chat agent that answers questions about Indian census reports, with a page citation for every claim.
Python 3.12, FastAPI, Pydantic AI, Postgres with pgvector, Streamlit.

**Current phase: 0 to 5 (setup, framework trial, data, sandbox and tools, agent and API, UI) done, 6 (harden) in progress.** What is built and proven: `docs/REQUIREMENTS.md`.

## Commands

| Command | Does |
|---|---|
| `make setup` | Install locked dependencies |
| `make check` | Lint, types, all tests, requirements audit. Run before saying anything is finished |
| `make migrate` | Start the database and apply migrations |
| `make ingest` | Load the reports and refresh saved vectors. Run after changing `data/` or how text is split |
| `make eval-fast` | Check ingestion and search against the golden set. Free, no LLM |
| `make eval-smoke` | Ask 8 golden questions for real. About a cent on Haiku |
| `make eval` | Ask every golden question 3 times. Stops at `MAX_USD` |
| `make label`, `make judge-check` | Label the claims that have none yet, then compare the LLM judge with the labels |
| `make up` | Start the full system. The app is on port 8501, the API on 8000 |
| `make format` | Format and auto-fix |
| `uv run alembic revision --autogenerate -m "..."` | New migration after changing `db/models.py` |
| `uv add --bounds exact <package>` | Add a dependency, always pinned |

## Code map

| Path | Holds |
|---|---|
| `src/censei/contracts.py` | Shared types. Imports no framework |
| `src/censei/config.py` | Settings and keys |
| `src/censei/telemetry.py` | Optional trace export |
| `src/censei/db/` | Tables and connections |
| `src/censei/ontology/`, `data/ontology.yaml` | Measures, places and relationships |
| `src/censei/ingest/` | Markdown to pages, facts, checks and passages |
| `src/censei/retrieval/` | Keyword and meaning search, then a reranker |
| `src/censei/sandbox/` | Runs generated code. `client.py` is the API's side, the rest runs in the container |
| `src/censei/tools/` | The agent's seven tools, and `evidence.py`, which numbers sources |
| `src/censei/workspace.py` | Files the agent keeps for one conversation |
| `src/censei/agent/` | `models.py` picks the model, `agent.py` has the tools and the answer check, `run.py` reports steps, `instructions.md` is the prompt |
| `src/censei/verify/` | The citation check |
| `src/censei/chat.py` | One question from start to saved answer |
| `src/censei/api/`, `auth.py` | Endpoints, live runs, accounts |
| `src/censei/pages.py`, `data/pages/` | Pictures of the report pages, and where a source is printed on them |
| `ui/` | The Streamlit app. `client.py` talks to the API, `chat.py` is the page, `sources.py` the citations, `steps.py` the trace |
| `skills/` | How to do each kind of task, read by the agent when needed |
| `evals/COVERAGE.md` | Each point of the assignment, the questions that test it, and what is still missing |
| `evals/golden/`, `evals/fast.py`, `evals/live.py` | Expected answers read by eye from the PDFs, the checks that need no LLM, and the ones that do |
| `evals/golden/corrections.yaml` | Fixes to frozen questions, each with its reason. The frozen files never change |
| `evals/judge/` | The LLM judge, and the labels (Opus and Codex, 7 checked by a person) that decide whether it can be trusted |
| `evals/judge/relevancy.py` | A second judge: did the answer deal with everything that was asked? `--check` compares it with `relevancy.yaml` |
| `evals/chats.py` | Checks real chats after they happened: `uv run python -m evals.chats --since <UTC time>`, with `--judge` for the LLM judge. Results go to `evals/private/`, never into git |
| `evals/trials/` | One-off experiments behind a decision, with their results |
| `migrations/` | Database changes |
| `scripts/audit.py` | Checks requirements against their proof |
| `DESIGN.md`, `FAILURE_ANALYSIS.md` | For the reader of the repo: the design, corners cut, and three failures. Keep their numbers in step with `evals/baseline.json` |
| `docs/TECH_SPEC.md`, `docs/DECISIONS.md` | The design, and why |

## Rules that must hold

1. **Never print, read or commit keys.** They live in `.env`. Use `.env.example` to see the names.
2. **Every factual claim has a citation**, checked by code. Never weaken the checker to make an eval pass.
3. **District figures come from `facts`, never from similarity search.**
4. **Only `agent/` imports `pydantic_ai`, and `ui/` imports only `contracts` and `api.schemas` from `censei`.** Tests enforce this.
5. **Every query for a session, evidence or artifact filters by user.**
6. **No claim of improvement without an eval run** compared with the baseline.
7. **Nothing is done without proof**: a passing test, a saved eval, or a file named in `docs/REQUIREMENTS.md`.
8. **A new choice, or a changed mind, goes in `docs/DECISIONS.md`** in the same change.

## Known traps

- **Page markers in the supplied markdown are wrong.** MP and Odisha are one behind the PDF. Karnataka drifts.
- **Statement numbers mean different things in each report** (4 and 5 are swapped in Karnataka). Identify tables by title.
- **Tables read from chart or map images contain mistakes.** They are marked `chart_derived`.
- **Numbers use two comma styles**: 6,10,95,297 and 72,626,809.
- **The database is on host port 5433**, not 5432.
- **Postgres 18 keeps its data in `/var/lib/postgresql`**, not `.../data`.
- **Library docs can lag behind releases.** For Pydantic AI, check the installed source when they disagree.
- **`alembic check` doesn't notice changed CHECK constraints.** When adding an enum value, write that migration by hand.
- **Sandbox packages go in the `sandbox` group** (`uv add --group sandbox`), so the API image doesn't get them.
- **Chart text is searched only with `include_charts`.** Years before 2001 exist nowhere else.
- **A high score doesn't mean the answers are true.** The scorer can't see a wrong year or a wrong description. After changing prompts or data, read some passing answers too.
- **Run state belongs in Postgres, never only in memory.** Any API server must be able to show, stop or close a run.
- **The model picks its answer's status, and a user can ask for one.** No status may skip the citation check.
- **`st.html` removes SVG**, so marks on a page are drawn into the picture itself.
- **`docker compose build api` builds nothing.** The `migrate` service builds the image that both use.
- **Don't run Compose during a live eval.** It can restart the sandbox under it.
- **`process.wait()` in asyncio also waits for leftover child processes** that hold its pipes open.
- **Never change earlier parts of a Claude conversation**, including the instructions and tool list. Claude can reject the request.
- **Provider fallback doesn't cover refusals while streaming**, only API errors.

## Style

- **Prefer the simplest solution that meets the brief.** No extra abstractions, features or dependencies beyond the approved plan without asking first.
- Plain names, short functions, comments only for reasons the code can't show.
- Tests describe behaviour in their names and use real Postgres, not mocks of it.
