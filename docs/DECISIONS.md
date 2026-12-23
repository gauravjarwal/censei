# Decisions

Why the system is built the way it is. Each entry says what we chose, why, what else we considered,
where it lives, and what would make us change it. Reversed and rejected ideas stay in the list.

"Measured" always points to a saved eval run. If something hasn't been measured, it says so.

| # | Decision | Status |
|---|---|---|
| 1 | [Pydantic AI runs the agent](#1-pydantic-ai-runs-the-agent) | Accepted, confirmed by a trial |
| 2 | [One agent, not several](#2-one-agent-not-several) | Accepted |
| 3 | [Numbers come from typed lookups, text from search](#3-numbers-come-from-typed-lookups-text-from-search) | Accepted |
| 4 | [Postgres with pgvector for everything stored](#4-postgres-with-pgvector-for-everything-stored) | Accepted |
| 5 | [A small ontology, not GraphRAG](#5-a-small-ontology-not-graphrag) | Accepted |
| 6 | [Plain code checks every citation](#6-plain-code-checks-every-citation) | Accepted |
| 7 | [Generated code runs in a container with no network](#7-generated-code-runs-in-a-container-with-no-network) | Accepted |
| 8 | [Files are working memory, Postgres is the record](#8-files-are-working-memory-postgres-is-the-record) | Accepted |
| 9 | [Claude Haiku by default, other providers as backup](#9-claude-haiku-by-default-other-providers-as-backup) | To be confirmed by evals |
| 10 | [Read the supplied markdown, keep OCR optional](#10-read-the-supplied-markdown-keep-ocr-optional) | Accepted |
| 11 | [Streamlit for the UI](#11-streamlit-for-the-ui) | Accepted |
| 12 | [Passwords and revocable tokens](#12-passwords-and-revocable-tokens) | Accepted |
| 13 | [OpenTelemetry for traces](#13-opentelemetry-for-traces) | Accepted |
| 14 | [Exact versions, with three deliberate exceptions to "latest"](#14-exact-versions-with-three-deliberate-exceptions-to-latest) | Accepted |
| 15 | [The database enforces the important rules](#15-the-database-enforces-the-important-rules) | Accepted |
| 16 | [Conversations with Claude are append-only](#16-conversations-with-claude-are-append-only) | Accepted |
| 17 | [Reports are loaded at first start, with saved vectors](#17-reports-are-loaded-at-first-start-with-saved-vectors) | Accepted |
| 18 | [Printed values are checked against each other](#18-printed-values-are-checked-against-each-other) | Accepted |
| 19 | [Search merges keywords and meaning by rank](#19-search-merges-keywords-and-meaning-by-rank) | Accepted, to be watched |

## 1. Pydantic AI runs the agent

- **What:** the loop of model calls and tool calls is run by Pydantic AI. Claude is called through Anthropic's own SDK, which Pydantic AI uses underneath.
- **Why:** we need to reject an answer with bad citations and have the model fix it, cap calls and dollars per question, fall back to another provider, and test without a real model. All four are built in.
- **Alternatives:** our own loop was the first choice, and was **reversed** once we listed everything we'd have to write. LangGraph's main strength is resuming long or branching runs, which one short question doesn't need. LangChain adds wrappers we wouldn't use.
- **Cost:** it releases often (14 versions in 30 days when checked in December 2026), so the version is pinned. It hides the loop, so we record every step ourselves.
- **Measured:** a trial with real models on 24 December 2026 passed 21 of 21 runs: using tools and recovering from a failed code run, repairing a rejected answer, switching provider in the middle of a question (both directions), refusing, remembering the previous turn, and stopping at a call limit. Code: `evals/trials/framework.py`, results: `framework_results.json`. The tools were small stand-ins, so this tests the framework, not our accuracy.
- **Known limit:** while events are streamed, the backup provider takes over on API errors but not when a model declines to answer.
- **Where:** only `src/censei/agent/` may import it. `tests/unit/test_repository.py` enforces that.
- **Change it when:** we add human approvals or runs that must survive a restart. Then LangGraph.

## 2. One agent, not several

- **What:** one agent with a set of tools and skills. No separate router, planner or writer.
- **Why:** each question is one line of work. Every hand-off between agents adds a model call and can lose evidence.
- **How question types differ:** the agent sees a one-line description of each skill and loads the one it needs, which is also how it decides what kind of question it has.
- **Change it when:** reports need long sections written in parallel.

## 3. Numbers come from typed lookups, text from search

- **What:** district figures are rows in a `facts` table. Prose, definitions and irregular tables are searched by keyword and by meaning, and the two lists are merged.
- **Why:** rows for different districts look almost the same to an embedding, so similarity search can return the wrong district with no warning. A lookup either finds the exact cell or finds nothing.
- **Alternatives:** search for everything (simpler, unsafe for numbers); letting the model write SQL (flexible, but harder to check and to secure).
- **Not measured yet:** whether vectors help at all on so little text. Evals compare keyword, vector and combined search, and we report the result either way.
- **Where:** `src/censei/db/models.py` (`Fact`, `SourceTable`, `Chunk`).

## 4. Postgres with pgvector for everything stored

- **What:** one database for users, history, facts, keyword search and vectors.
- **Why:** several users write at once, and everything about a document can be published in one transaction.
- **Alternatives:** SQLite would be enough for three fixed documents and a single user. A separate vector database adds a service and a second copy to keep in step.
- **Exact vector search, no index:** with a few thousand chunks at most, scanning them all is fast and never misses a match.
- **Change it when:** the number of chunks makes scans slow. Then add an HNSW index, which trades a little recall for speed.

## 5. A small ontology, not GraphRAG

- **What:** a hand-checked list of measures, places and relationships: synonyms, definitions, formulas, which figures add up to which, which district was created from which. Each relationship has its page.
- **Why:** the brief's own example says "gender ratio" where the reports say "sex ratio". It also stops wrong arithmetic, such as averaging rates.
- **Why not GraphRAG:** we searched the documents for cross-references and found none in the text. We then listed the questions a graph is good at; each needed one or two joins, or fit in one prompt.
- **Change it when:** the documents are many and refer to each other, as legislation does.

## 6. Plain code checks every citation

- **What:** before an answer is shown, code checks that each reference exists and each number appears in the evidence it cites. If not, the model gets the reason and one more try. After that the claim is dropped.
- **Why:** a model asked to check itself can repeat its own mistake. Code gives the same result every time and costs nothing.
- **Cost:** the answer appears all at once, after checking, so the first word arrives later. Live steps show progress.
- **Known gap:** generated code could print a number that isn't in its data.

## 7. Generated code runs in a container with no network

- **What:** a separate container with no network, no keys, a read-only filesystem and limits on time, memory and output. The API talks to it over a local socket.
- **Why:** the code is written by a model that has read untrusted documents. Whatever it does, it has nothing to steal and nowhere to send it.
- **Alternatives:** running it inside the API (exposes keys); hosted sandboxes (another account and key to set up).
- **Limit:** it shares the host's kernel. The container runtime is configurable, so gVisor can be used where installed.

## 8. Files are working memory, Postgres is the record

- **What:** each conversation has a folder with notes, datasets, code runs, artifacts and traces. Messages, evidence and ownership live in Postgres.
- **Why:** files suit an agent: it can list, read and reuse them, and a person can open them. A database suits what must be safe, shared and access-controlled.
- **Cost:** the folder ties the API to one machine. Its interface allows object storage later.

## 9. Claude Haiku by default, other providers as backup

- **What:** Claude Haiku 5.5, with NVIDIA, Groq and Gemini selectable.
- **Why:** Haiku costs $0.10 / $0.50 per million tokens in / out, against $2 / $10 for Sonnet 5.6. NVIDIA's free models were tried first: two small ones answered in about 2 seconds, larger ones took about 30 seconds or timed out.
- **Early signal:** in the framework trial (decision 1), a question needing a lookup and a calculation took Haiku and Sonnet about 5 seconds each. Sonnet cost roughly 15 to 20 times as much.
- **Not measured yet:** accuracy on our own questions, and how Sonnet compares. Haiku stays unless Sonnet is clearly more accurate.

## 10. Read the supplied markdown, keep OCR optional

- **What:** values come from the markdown supplied with the PDFs. OCR is an add-on for new documents.
- **Why:** the statement tables in the markdown are clean: about 42,000 cells, none unreadable, and no row where the total differs from rural plus urban.
- **What had to be fixed:** page markers are wrong in all three files, and tables read from chart images contain errors, so those are labelled and not searched by default.

## 11. Streamlit for the UI

- **What:** Streamlit, calling the API over HTTP like any other client.
- **Why:** the brief allows Streamlit or Chainlit, and Chainlit's repository is archived.

## 12. Passwords and revocable tokens

- **What:** Argon2 password hashes and random login tokens. Only a hash of each token is stored. A demo account avoids sign-up.
- **Why not JWT:** a JWT stays valid until it expires. A stored token can be cancelled immediately, and there is no signing key to protect.

## 13. OpenTelemetry for traces

- **What:** every model and tool call is recorded, stored locally and shown in the app. It can also be exported.
- **Why not only a hosted tool such as Langfuse:** traces must work on a fresh machine with no extra account. OpenTelemetry is an open standard, so Langfuse can still receive them.

## 14. Exact versions, with three deliberate exceptions to "latest"

Python packages were all the newest release on 24 December 2026, pinned exactly. Images are pinned by digest. The exceptions:

| What | We use | Newest | Why not the newest |
|---|---|---|---|
| Python | 3.12 | 3.15 | Supported until October 2028, and the safest choice for compiled libraries such as the embedding runtime |
| Postgres | 18.7 | 19.0 | 19.0 is the first release of a new major version, five weeks old. We use none of its new features |
| uv (build tool) | 0.13.1 | 0.14.0 | Matches the development machine. It doesn't affect how the app runs |

## 15. The database enforces the important rules

- **What:** one running question per conversation, no duplicate from a repeated request, and no document citation without a page are database constraints, not only checks in code.
- **Why:** with several copies of the API running, a check in code can be passed by two requests at once. A constraint can't.
- **Where:** `src/censei/db/models.py`, tested in `tests/integration/test_schema.py`.

## 16. Conversations with Claude are append-only

- **What:** we changed one framework default, so an answer sent back for repair is added to the end of the conversation and nothing earlier changes.
- **Why:** Claude ties its reasoning to the exact conversation that produced it. By default the framework rewrote the instructions for Haiku at the repair step. That changed the conversation in 4 of 4 runs, and Claude rejected one of those requests before an automatic retry. With the setting: 0 of 4, and no rejections.
- **Cost:** the framework's authors chose their default because Haiku followed instructions added mid-conversation as well or better that way. We add very few, so stability matters more here.
- **Where:** `APPEND_ONLY` in `src/censei/agent/models.py`. `tests/unit/test_models.py` fails if an upgrade brings the problem back.

## 17. Reports are loaded at first start, with saved vectors

- **What:** a new database reads the markdown itself. The vectors, which are slow to compute, are saved in `data/embeddings.npz` and shipped with the code.
- **Why:** loading takes about 2 seconds and needs no model download. The plan was to ship a database dump, but a dump can drift away from the code that made it, and nobody can review it.
- **Safety:** each vector is stored under a hash of its text and model, so edited text can't get an old vector. Reloading a report keeps its pages, because users' saved citations point to them.
- **Where:** `src/censei/ingest/load.py`, `src/censei/retrieval/embeddings.py`. `make ingest` refreshes the vectors.

## 18. Printed values are checked against each other

- **What:** when a report is loaded, code checks that rural plus urban gives the total, males plus females gives persons, parts add up, districts add up to the state, and printed rates match the counts they come from. A value that fails is kept and marked.
- **Why:** it catches reading mistakes that look plausible, such as a table loaded under the wrong title. It also gives a sound basis for answering "does anything look inconsistent?".
- **Measured:** 41,143 values loaded and none fail. About a third can't be checked, mainly 2001 rates and growth, because the reports don't print the counts behind them. Tests plant mistakes to prove the checks notice.
- **It has already paid off:** it exposed a mistake of ours, where each state's share of India was read as its share of the state.

## 19. Search merges keywords and meaning by rank

- **What:** the top 20 passages by keyword and the top 20 by meaning are merged with Reciprocal Rank Fusion. Text read from chart images is left out unless asked for.
- **Why:** the two fail differently. Keywords find exact names and numbers. Meaning finds "minimum time worked" when the report says "worked for 6 months or more".
- **Measured** (recall@5: a result counts only if it is on the right page and contains the right sentence; `evals/runs/`, 24 December 2026):

| | Dev, 12 questions | Test, 12 questions |
|---|---|---|
| Keyword only | 0.833 | 0.667 |
| Meaning only | 0.917 | 0.750 |
| Merged | **0.917** | **0.833** |

- **How sure are we:** not very. One question is worth 8 points, so merged and meaning-only can't be told apart on dev. The target of 0.90 is met on dev and **missed on test**.
- **Corrected:** the first version ranked keywords with `ts_rank_cd`, which rewards words standing close together. Changing to `ts_rank` seemed to lift merged recall on dev from 0.833 to 0.917. An independent check then found correct passages missing from the golden set. With those added, both score the same when merged (0.917 dev, 0.833 test). `ts_rank` stays because it suits any-word queries and does better on keywords alone (0.833 against 0.750 on dev), but it is **not a proven gain** for the search we use.
- **Tried and dropped:** adding the state's name to every passage. It didn't help.
- **Not a clean test:** the first run printed the test misses too. They weren't used for tuning, and the runner now hides them.
- **Change it when:** wrong passages show up as a cause of wrong answers in the full evals. Then try a reranker.
- **Where:** `src/censei/retrieval/search.py`, `evals/fast.py`.

## 20. Every code run gets its own throwaway user

- **What:** the sandbox is one container with no network. A small supervisor starts each run as a new process under a user id that no recent run has used, then kills everything that user owns and deletes its files.
- **Why:** a process of its own isn't enough. Two runs under the same user could read each other's files, or leave a process behind to watch the next one.
- **Why not a container per run:** the API would need control of Docker, which amounts to root on the host. That is a bigger risk than the one it removes.
- **Cost:** the supervisor is root inside its container, with only the two powers needed to switch users. The generated code has none, and can't gain any.
- **What testing found:** our first version waited for processes that the code had left behind, and couldn't delete folders the code had locked. Both came from tests written to attack it.
- **Limit:** it shares the host's kernel. `SANDBOX_RUNTIME=runsc` is there to switch to gVisor, but we **haven't tested it**.
- **Where:** `src/censei/sandbox/supervisor.py`, `docker-compose.yml`, `tests/integration/test_sandbox.py`.

## 21. The sandbox is reached through a socket file

- **What:** the API and the sandbox share a folder holding one socket. Only the API's group can open it.
- **Why:** a container that answers over a network has a network. With a socket file it can have none at all, so there is no firewall rule to get wrong.
- **Cost:** the two must run on the same machine. Splitting them means a network connection with strict rules. On a Mac, tests go in through `docker compose exec`, because the host can't open a socket inside Docker's virtual machine.
- **Where:** `src/censei/sandbox/client.py`, `evals/compose_sandbox.py`.

## 22. A computed number must name its sources

- **What:** each looked-up row carries its reference. `run_python` collects the references from the datasets it was given. If there are none, and the model names none, the output can't be cited and its charts aren't saved.
- **Why:** otherwise the model could print a number from memory and cite its own code as proof.
- **Limit:** code can still load a dataset and print an unrelated number. This goes in the failure analysis.
- **Where:** `src/censei/tools/python.py`, `src/censei/tools/evidence.py`.

## 23. Names are matched exactly, and near matches are only suggested

- **What:** a lookup accepts a name or a listed alias. Anything else returns the closest names, and the model decides or asks.
- **Why:** Bangalore and Bangalore Rural are different districts. A silent guess gives a real number for the wrong place, which nobody would notice.
- **Changed:** "agricultural workers" is no longer an alias for agricultural labourers, because it could equally include cultivators.
- **Where:** `src/censei/ontology/names.py`.
