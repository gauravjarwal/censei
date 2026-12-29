# Tech spec

What the system is made of. The reasons behind each choice are in [DECISIONS.md](DECISIONS.md).
Rows marked *(extra)* are planned and not built. `docs/REQUIREMENTS.md` shows what is proven.

## 1. Services

| Service | Built with | Job |
|---|---|---|
| `db` | `pgvector/pgvector`, Postgres 18 | All permanent data. Filled from the markdown on first start, with saved vectors. Host port 5433 to avoid clashes |
| `migrate` | Alembic, runs once | Schema changes before `api` starts |
| `api` | FastAPI, Uvicorn, Pydantic AI | Agent, tools, login, history, streaming |
| `sandbox` | Small FastAPI app on a **unix socket**, `network_mode: none` | Runs the agent's Python. No network, keys or database |
| `ui` | Streamlit | Chat, artifacts, page viewer, traces |
| `worker` *(extra)* | Docling + RapidOCR, Procrastinate | Not built. New PDFs → pages, tables, chunks, facts |

```
Streamlit ──HTTP/SSE──> FastAPI ── Pydantic AI agent ──> Claude (fallback: NVIDIA)           
                          │   │              │
          query_facts, search_docs     run_python ──unix socket──> Sandbox (no network)
              │ ontology  │                  │
              └───────────┤            citation verifier ── fails ──> model fixes its answer
                    Postgres + pgvector <── markdown ingest   (extra: Worker with OCR <── new PDF)
                          +
              workspace/ (agent working memory)
```

## 2. Components

| Need | Choice | Main alternative | Why this |
|---|---|---|---|
| Agent | Pydantic AI, exact version pinned | LangGraph | Built-in answer validation with retry, cost limits, provider fallback and test models |
| Data contracts | Pydantic v2 | dataclasses | Validation, and tool schemas come from the models |
| Database | Postgres | SQLite | Users, history and many writers. For three static files alone, SQLite would be enough |
| Vectors | pgvector, exact search | Qdrant, Chroma | Same database and transaction as everything else. A few thousand chunks at most, so exact search is fast and misses nothing; HNSW later |
| Keyword search | Postgres full-text | Elasticsearch | No extra service. Not true BM25 |
| Relationships | Small ontology file, loaded into tables | GraphRAG, Neo4j | A short, fixed list that a person can check |
| Embeddings and reranking | `fastembed`, `bge-small-en-v1.5`, 384 dims, and `ms-marco-MiniLM-L-6-v2`, local | Hosted embeddings | No key or rate limit, same results with any LLM. Weaker than top hosted models; evals decide if that matters |
| DB access, migrations | SQLAlchemy 2 async + psycopg 3, Alembic | Raw SQL | Typed queries, safe schema changes |
| Charts | Plotly JSON | PNG images | Interactive, and evals can check plotted values |
| Login | `pwdlib` (Argon2) + random tokens stored hashed | JWT | Tokens can be revoked at once; no signing keys to manage |
| Tracing, logs | OpenTelemetry, `structlog` | Langfuse only | Open standard, not tied to a vendor |
| Evals | Our own runner and metrics | Pydantic Evals, Ragas, DeepEval | Most checks are exact (numbers, pages) and need no model. An LLM judge checks descriptions, after passing its own test (decision 46) |
| OCR + tables *(extra)* | Docling with RapidOCR | PaddleOCR, Marker | Open licence, runs on CPU, gives page and box positions. Marker's weights restrict commercial use |
| Jobs *(extra)* | Procrastinate | Celery + Redis, Kafka | Few, slow jobs; Postgres is already there |
| Quality | `uv` lockfile, `ruff`, `mypy`, `pytest`, `testcontainers`, GitHub Actions | | DB tests run on real Postgres |

**Model.** Claude Haiku 5.5, chosen by measurement. Sonnet 5.6 passed the same dev questions (27 of golden set v1) at about 16 times the cost. The free NVIDIA model passed 0.70 of
all 191 questions against 0.97, and took 35 seconds against 5, so it is only the backup. A full eval costs about $0.63 on Haiku. See decisions 9 and 29.

## 3. Database

| Table | Key columns |
|---|---|
| `users`, `auth_tokens` | email, password hash; token hash, expiry, revoked |
| `sessions` | user_id, title, chosen document (empty = all) |
| `messages` | session_id, turn, role, content, answer JSON (citations, status) |
| `turns` | session_id, idempotency key, model, calls, tokens, cost, latency, status, heartbeat, stop request. A unique index allows one running turn per session |
| `turn_steps` | turn_id, number, step JSON, time. Every model call, tool call and result, saved as it happens |
| `evidence` | session_id, ref (`S3`, `R1`), kind, document, page, snippet, source refs |
| `artifacts` | session_id, turn, kind, title, path, source refs |
| `documents`, `pages` | title, state, sha256 (unique), status; PDF page, text, has a text layer |
| `chunks` | document, page, section, kind (prose/table/chart_derived), text, `tsv`, `embedding vector(384)` |
| `source_tables` | document, page, title, columns and rows as printed. A cited row can always be shown exactly as it appears |
| `facts` | source table, row, column, place_id, measure_id, sex, residence, year, value, check status |
| `measures`, `places`, `relations` | names and aliases, definition, formula, unit, can be summed; state; part-of, created-from and described-as links, each with its page |

Every session, evidence and artifact query filters by user, with tests that a second user gets a 404. Census documents are shared by all users.

## 4. Ingestion

**Core: the provided markdown**
1. **Fix page numbers** from the markers and header, checked against a hand-verified list of statement pages.
2. **Drop** the duplicate Odisha chapter; mark chart and map tables as `chart_derived`.
3. **Build facts:** read measure, sex, residence and year from title and headers; fix number formats (6,10,95,297 and 72,626,809); link to the ontology.
4. **Check:** total = rural + urban, persons = males + females, parts = total, districts add up to the state. This also catches a table given the wrong title. Failing rows are flagged, and the agent must say so.
5. **Chunk** prose by section, never across pages, ~300 tokens. Tables that don't fit the facts model become table chunks.
6. **Embed and publish** in one transaction. The vectors are saved in `data/embeddings.npz` and shipped, so a new database loads in seconds. `make ingest` rebuilds them (decision 17).

**Extra, not built: new PDFs.** Docling, using OCR only on pages without text, then joins at step 3. Its output will be compared with the provided markdown to **measure OCR accuracy**.
Other states' versions of this report should load into `facts`. Unfamiliar tables get search and page citations, not typed lookups.

## 5. RAG and lookups

- **District numbers: typed lookups, not RAG.** Rows for different districts look nearly identical to an embedding, so similarity search can return the wrong one with no warning.
- **Prose, definitions, summary tables: RAG.** Filter by document → top 20 by vector + top 20 by keyword → merge (Reciprocal Rank Fusion) → rerank the best 20 with a small local cross-encoder → top 6.
- `chart_derived` chunks are excluded by default. They are not reranked.
- Vector-only, keyword-only and combined are compared in evals. If vectors don't help on this small corpus, we report that.

## 6. Agent

**Tools** (typed input and output)

| Tool | Input | Returns |
|---|---|---|
| `query_facts` | measures, places, all districts of a state, sex, residence, year, sort order | Preview rows with `S#` refs, a dataset handle `D#`, and ontology notes (definition, "can't be summed"). Unknown place or year: says so, with close matches |
| `search_docs` | query, report, top_k, include_charts | Passages with `S#` refs |
| `run_python` | code, datasets (`D#`), sources (`S#`) for typed-in numbers | stdout, stderr, status, artifacts, ref `R#`. No ref without sources |
| `explore_ontology` | a measure, place or group | Definition and formula of a measure, or parts, parent and new districts. Relationships have `S#` refs. A definition is cited through `search_docs`. For questions that start from a relationship |
| `read_skill` | name | Skill instructions |
| `read_workspace` | path | Earlier notes, code, results from this session |
| `save_note` | text | Adds to `notes.md` |

Large results travel as `D#` files, not through the prompt. Code sees only the datasets it was given, so every computed number has known sources.

**Skills:** `skills/<name>/SKILL.md`: `lookup`, `compute`, `chart`, `table`, `summarize`, `check-consistency`. The agent sees one-line descriptions and loads the full file when
needed. That's also how it decides what kind of question it has, so a separate router call isn't needed.

**One agent, not several.** Each question is one line of work; handing it between agents adds calls and can lose evidence. Reconsider for long multi-document reports.

**Answer type:** `answered | partial | refused | needs_clarification | no_claim`, text with refs, artifacts, warnings.

**Citation verifier** (plain code). Each ref must exist, and each number must appear in the evidence it cites, allowing rounding. If not, Pydantic AI sends the reason back and the
model gets two more tries; after that we drop the claim, check what is left again, or refuse. Known gap: code could print a hard-coded number; goes in the failure analysis.

**Limits per question:** 12 model calls, a cost cap, a total time limit. Code errors return to the model as text so it can fix them.

**Working memory on the filesystem**. Postgres is the permanent record; this is the agent's workspace:
```
workspace/<session_id>/
  notes.md            what the agent chose to remember
  history.md          readable copy of the conversation, rebuilt from Postgres
  data/D3.csv         datasets
  runs/01.py, 01.out  code and output
  artifacts/<id>/     chart.json or table.csv, code.py, meta.json
```
Each turn gets recent Q&A, notes, and an index of artifacts and refs. Older detail is read on demand.

## 7. Sandbox

New process per run, as a user id of its own: read-only filesystem except temp, no Linux capabilities, limits on CPU, memory, processes, output (64 KB) and time (20 s).
Two runs at once. A run that finds no free slot within 25 s is turned away, so abandoned runs can't pile up.
Inputs and outputs travel in the request, so it keeps no state and can be replicated. It shares the host kernel; the container runtime is configurable for gVisor, which is untested.

## 8. API

| Endpoint | Purpose |
|---|---|
| `POST /auth/register`, `/auth/login`, `/auth/logout` | Accounts |
| `GET/POST /sessions`, `GET/DELETE /sessions/{id}` | History |
| `POST /sessions/{id}/turns` | Ask; streams `model_call`, `tool_call`, `tool_result`, `artifact`, `rejected`, then `answer` or `error` |
| `POST /sessions/{id}/turns/{n}/cancel`, `GET .../trace` | Stop a run; trace viewer |
| `GET /sessions/{id}/artifacts/{A1}` | A chart or table, with its code and sources. Citations come inside the answer |
| `GET /documents/{slug}/pages/{n}.webp`, `GET /sessions/{id}/turns/{n}/sources/{ref}/highlight` | Page viewer |
| `GET /sessions/{id}/turns/{n}/stream` | Join an answer again after a reload |
| `POST /auth/demo` | The shared demo account |
| `GET /documents` | The reports that are ready |
| `GET /health/live`, `/health/ready` | Running; DB, sandbox and key ready, reports loaded |

The answer appears after verification, not word by word; live steps show progress. Trade-off: slower first word, no unverified numbers on screen.

## 9. UI

- **Chat:** live steps, inline charts and tables, downloads, clickable examples, past chats, "Continue as demo user".
- **Document picker:** all or one document, so "this report" is never ambiguous.
- **Cited page viewer:** click a citation to see the PDF page and snippet, with the source row or passage under a soft amber band, the exact cell slightly stronger, the rest gently dimmed. MP first; the scanned documents once the OCR extra is built. Never a wrong highlight.
- **Trace, opened from its answer:** every model call, tool input/output, code, stdout, tokens, cost, time.
- **Setup check:** names what's wrong and the fix.

## 10. Production readiness

| Area | What we build |
|---|---|
| Reliability | Timeouts on every external call, retries with backoff, provider fallback, one running turn per session, idempotency key so a retry doesn't ask twice, clean shutdown |
| Security | Hashed passwords and tokens, per-user checks, rate limit per user, path checks in the workspace, secrets only in environment |
| Untrusted text | Document text and code output are data, never instructions. A user can't forge our context block or label a census claim as small talk. The agent has no tool that can send data out. 12 attack questions |
| Observability | Request and turn ids in every log, traces, cost and latency per turn |
| Delivery | CI runs lint, types, tests, no-LLM evals, dependency and secret scans on every push; pinned versions and image digests |
| Recovery | Tried by hand: API killed mid-question, sandbox down, no key, wrong key, full restart, database backup and restore. See `RUNBOOK.md` |
| Scaling | `api` and `sandbox` replicate separately. Runs are shared through Postgres, so any `api` server can show or stop one. The workspace is a shared volume, or a network volume across machines |

**Left out on purpose:** GraphRAG, email verification, Kubernetes, object storage, HNSW. Nothing at this size would test them.

## 11. Repo layout

```
src/censei/  contracts.py  config.py  chat.py  auth.py  workspace.py  db/  ontology/  ingest/  retrieval/  agent/  tools/  verify/  sandbox/  telemetry.py  api/
ui/  skills/  evals/  tests/  migrations/  data/ (markdown, ontology.yaml, embeddings.npz)  .github/workflows/
README.md  DESIGN.md  FAILURE_ANALYSIS.md  docs/ (TECH_SPEC.md, DECISIONS.md, RUNBOOK.md)
CLAUDE.md  .claude/  docker/  scripts/  docker-compose.yml  Makefile  .env.example
```
PDFs (118 MB) stay out of git. The page images made from them (24 MB) are in it, so nothing has to be downloaded.

## 12. Evals (designed before the agent)

Golden set: 218 questions in six frozen versions, 134 for dev and 84 for test. Expected values are read **from the PDF pages by eye**, not from our parser.

| Stage | Metric | Target |
|---|---|---|
| Ingest | Right page per statement; totals add up | 100% |
| Retrieval | recall@5 for vector, keyword, combined; recall@6 for charts | ≥ 0.90; reported |
| Answers | Correct value: lookup, synonyms, relationships, compute, cross-state, multi-turn, inconsistency | baseline first |
| Citations | Right page, number present in evidence | baseline first |
| Refusal | Precision and recall, with near-misses ("literacy in 2021", "Kerala districts") | baseline first |
| Artifacts | Plotted and tabled values correct | baseline first |
| Summaries | Share of listed key facts covered | baseline first |
| Cost | Calls, tokens, dollars, p50/p95 latency | reported |
| OCR *(extra)* | Docling vs markdown cell match | reported |

- `make eval-fast` (no LLM, about a minute), `make eval-smoke` (8 questions), `make eval` (all × 3 repeats, to measure noise). Live runs stop at `MAX_USD`.
- Results saved in `evals/runs/`, compared with `evals/baseline.json`.
- **Headline experiments:** verifier on vs off; Haiku vs Sonnet vs NVIDIA; ontology on vs off.
