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

- **What:** before an answer is shown, code checks that each reference exists and each number appears in the evidence it cites. If not, the model gets the reason and another try. After that the claim is dropped. Details in 24.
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

- **What:** Claude Haiku 5.5, with NVIDIA as the backup. Either key works alone. Groq and Gemini were planned and then dropped: we had no key to test them with, and the setup file offered keys that did nothing.
- **Why:** Haiku costs $0.10 / $0.50 per million tokens in / out, against $2 / $10 for Sonnet 5.6. NVIDIA's free models were tried first: two small ones answered in about 2 seconds, larger ones took about 30 seconds or timed out.
- **Early signal:** in the framework trial (decision 1), a question needing a lookup and a calculation took Haiku and Sonnet about 5 seconds each. Sonnet cost roughly 15 to 20 times as much.
- **Measured since:** see 29.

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

- **What:** every model and tool call is recorded as a JSON line in the conversation's folder, and served by the API. The OpenTelemetry export is **not built yet** (phase 6).
- **Why not only a hosted tool such as Langfuse:** traces must work on a fresh machine with no extra account. OpenTelemetry is an open standard, so Langfuse can still receive them.

## 14. Exact versions, with three deliberate exceptions to "latest"

Python packages were all the newest release on 26 December 2026, pinned exactly. Images are pinned by digest. The exceptions:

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

## 24. Answers are checked by code, line by line

- **What:** each reference must exist, and each number on a line must appear in the evidence that line cites, allowing for rounding and for "crore" or "million". A failed answer goes back to the model with the reason, up to twice. After that, the failed lines are removed, or the answer becomes a refusal.
- **Why code and not a second model:** it costs nothing, gives the same result every time, and can say exactly what is wrong.
- **Cost:** about one answer in six is sent back (40 of 231 in the baseline), which adds a model call. The answer appears only after the check, not word by word.
- **What it can't see:** whether a number is attached to the right place, year or meaning (see 27), and a claim without numbers in a reply labelled `no_claim`. A wrong claim that something is missing is only caught in one way: a refusal is sent back if the agent never searched the text.
- **Where:** `src/censei/verify/citations.py`, `check_answer` in `src/censei/agent/agent.py`.

## 25. Each turn is a fresh conversation with a summary of what exists

- **What:** a new question goes to the model with the last six questions and answers, the notes, and a list of earlier files and references. Old tool results stay on disk, and the agent reads them when it needs them.
- **Why:** the prompt stays small however long the chat is, references such as `[S3]` stay valid for the whole conversation, and switching provider halfway is safe because nothing provider-specific is stored.
- **Cost:** the agent sometimes repeats a lookup it did earlier. A lookup takes milliseconds.
- **Where:** `prompt_for` in `src/censei/chat.py`.

## 26. A question is answered by the server, not by the connection

- **What:** each run is a task of its own. Closing the browser doesn't stop it, asking again with the same key joins it, and a shutdown saves it as cancelled.
- **Changed by 32:** "stop" and "join" used to work only on the copy of the API that was running the question. Now they work on any copy.
- **Where:** `src/censei/api/runs.py`.

## 27. Reading the answers found what the scores missed

- **What happened:** with dev scores near 100%, we read passing answers and found two false claims: that 2011 Scheduled Caste figures were from 2001, and that a table was mislabelled. Both came from our own code. When a long table was split, every piece got the table's first header, even after the table had switched to different columns.
- **Fix:** each piece now carries the header that applies to it. Both claims disappeared.
- **Lesson:** our scorer checks numbers, sources and refusals. It doesn't check that a year or a description is right. That needs a person reading a sample, or a second model as a judge.
- **Where:** `table_chunks` in `src/censei/ingest/report.py`.

## 28. Scoring a citation

- **What:** a citation is right if its quote is really on the cited page and the cited evidence shows the expected answer.
- **Changed:** the first scorer accepted only the page listed in the golden set. Many figures are printed on several pages, so it failed correct answers. The change moved dev from 0.80 to 0.93 **with no change to the agent**, so that gain is not an improvement in quality.
- **Where:** `score_citation` in `evals/live.py`.

## 29. Haiku 5.5 answers the questions

- **What:** Claude Haiku 5.5 is the default. `CLAUDE_MODEL=claude-sonnet-5-6` switches.
- **Measured** on the dev questions, 24 December 2026:

| | Passed | Cost per question | Median time |
|---|---|---|---|
| Haiku 5.5, 3 repeats | 1.00 | $0.0012 | 6.5 s |
| Sonnet 5.6, 2 repeats | 1.00 | $0.019 | 4.7 s |

- **Why:** the questions can't tell them apart, and Haiku costs about a sixteenth as much.
- **What the score doesn't show:** Sonnet's summaries and consistency checks go deeper. For open-ended questions it is the better writer.
- **Measured on golden set v1.** Sonnet has not been run on v2. The current baseline is in 30.
- **Where:** `evals/baseline.json`, `evals/runs/`, `src/censei/config.py`.
- **The backup:** the free NVIDIA model alone passed 7 of the 8 smoke questions, at about 20 seconds each. Good enough to keep answering during an outage, not as the default. It has no price data, so the cost cap doesn't apply to it. The limits on calls and time do.

## 30. A fresh reviewer broke what the evals had passed

- **What happened:** after a baseline of 1.00 on dev and 0.99 on held-out questions, a reviewer who had seen only the assignment and the repo asked 29 questions of their own. It found that we refused "What was the first question I asked you?", greetings and saved preferences, and that we said figures were missing when the report prints them.
- **Why the evals missed it:** golden set v1 asked about the census only, and its artifact questions were easier than the assignment's own wording. We had written the questions and the system with the same assumptions.
- **What we did first:** golden set v2. Its dev questions are the ones that failed. Its test questions are the same kinds about other places, written before any fix.
- **Fixes and their causes:**
  - A reply that makes no claim about the census has its own status, `no_claim`. It needs no source, but its numbers have to come from the user or from unrelated code (tightened in 31).
  - A chart's title and its numbers were stored as separate passages, so a search found the title only. They are now one passage. Image descriptions that ran over several lines weren't recognised, which let misread chart values pass as printed ones.
  - A refusal is sent back if the agent never searched the text.
  - The check now rejects "Yes, it was 62% [S1]" when 62 comes only from the user, and reads "ninety percent". It accepts an openly rounded "about 373,700", which it used to push into a falsely exact 373,714.
  - The sources behind a chart or table are cited even if the text names only some of them.
- **Measured** (Haiku, 3 repeats, range over repeats in brackets):

| | v1 dev | v1 test | v2 dev | v2 test |
|---|---|---|---|---|
| Before the fixes | 1.00 | 0.986 | 0.41 (0.385 to 0.46) | 0.385 |
| After, `evals/baseline.json` | 1.00 | 1.00 | 1.00 | 0.92 |

- **How much to trust it:** three full runs during the last fixes gave v2 test 0.95, 0.90 and 0.92, so read it as about 0.9. Dev was tuned on, so its 1.00 says little. Set v2 was read from the PDFs by the author of the fixes, and nobody else has checked it yet.
- **Where:** `evals/golden/v2/`, `src/censei/verify/citations.py`, `src/censei/ingest/report.py`.

## 31. An independent code review found ten real problems

- **What happened:** a cloud review read all the code (73 files) with no knowledge of how it was built. All ten findings were right: we reproduced nine on the old code and turned them into tests. The tenth, on ownership, was not a leak, but it broke our own rule.
- **The check had three ways around it.** The evals missed them, because the model had not used them:
  - After the last try, failed lines were cut and the rest was shown unchecked. A kept line could have relied on the reference in the line that was cut. Now what is left is checked again until it passes.
  - A `no_claim` reply could take numbers from the agent's own notes and code output, and the agent writes both. Now only the user's words count, plus code output when the reply isn't about the census. Repeating an earlier figure needs its reference.
  - Only a full answer needed a source for claims without numbers. Now a partial answer and a refusal do too, except where they say what is missing.
- **Crashes and dead ends:** a lookup crashed if a row that failed our arithmetic checks came after one that passed. No fact fails them today, so nobody had seen it. If saving an answer failed, the stream ended with no message and the conversation stayed locked for minutes.
- **Scope:** `explore_ontology` ignored the report the user had picked. A refusal could show a chart it never mentioned.
- **Eval budget:** failed questions counted as free. They now count, and an unknown price counts as the most one question may cost.
- **Sandbox queue:** the caller gave up after 50 seconds, but its run stayed in the queue. A run that would wait over 25 seconds is now turned away.
- **Ownership:** four queries relied on an earlier ownership check. All now go through `owned()`, which joins to the user.
- **Still open:** the agent picks its own status, so a claim without numbers labelled `no_claim` still passes.
- **Measured** (Haiku, 3 repeats, `evals/runs/20261225-153752-review-fixes.json`): dev 0.992 (baseline 1.00), test 0.964 (baseline 0.973), v2 test 0.923 (the same). That is one more miss on each side, out of 120 and 111 answers, so the scores show no gain and no clear loss. The fixes close holes that the golden set doesn't test. The unit and API tests are their proof. `evals/baseline.json` stays as it was.
- **Where:** `keep_supported` and `is_about_the_gap` in `src/censei/verify/citations.py`, `_said` in `src/censei/agent/agent.py`, `owned` in `src/censei/db/models.py`, `tests/unit/test_supervisor.py`.

## 32. Any API server can show, stop or close a run

- **What:** every step of an answer is saved in Postgres (`turn_steps`) as it happens, with its time. The server that is answering updates a heartbeat each second, and sees a stop request with the next one. After 20 seconds without a heartbeat, any other server closes the turn, so the chat isn't stuck.
- **Why:** runs lived in one server's memory. Behind a load balancer, "stop" or a reconnect could reach a server that knew nothing about the run. It was first written down as a known limit. That was the wrong call for a system meant to be production ready.
- **Why Postgres and not Redis:** it is already there, and it also gives us the raw history of every turn. The trace files on disk are gone, so there is one source of truth.
- **How a run is followed:** by asking the database four times a second, on every server, including the one that is answering. One path is easier to trust than two. With hundreds of people watching at once, switch to `LISTEN`/`NOTIFY`.
- **A frozen server can't overwrite:** an answer is saved only if the turn still belongs to the server that wrote it. The last step and the final status are saved together.
- **Tried for real:** two API containers on one database. Both streamed the same 15 steps. A stop sent to the other server took 0.8 seconds. After `docker kill`, the other server closed the turn in 20 seconds and the chat went on.
- **Limit:** charts, datasets and notes are files on a shared volume. Servers on different machines need a network volume. A killed server's question is closed, not continued: the user asks again.
- **Where:** `follow`, `heartbeat`, `stop` and `_close_if_dead` in `src/censei/chat.py`, `src/censei/api/runs.py`, `migrations/versions/0002_shared_runs.py`.

## 33. Golden set v3: several cases for every point of the assignment

- **What happened:** we checked the 77 questions of v1 and v2 against every line of the assignment. Expected figures covered 8 of 37 measures and never men or women separately. No question expected a clarifying question or a partial answer, and nobody asked where a figure came from.
- **What:** v3 adds 85 questions, so there are 162. The cases for one point differ in wording, place, measure, sex, year or difficulty. `evals/COVERAGE.md` lists each point and what is still not covered. A test fails if any kind of question has fewer than two cases in either split.
- **How far to trust it:** it was written before the agent saw it. Every table value read by eye matched the database. Three fresh agents then checked it (34).
- **What the agent got wrong on the first try:** dev 0.825, test 0.822. That run also held three scoring mistakes, since corrected, and wasn't kept, so read these as rough. Weakest: where a figure comes from (0.25), running broken code (0.61) and long chats (0.71).
- **Fixes:** the agent now sees the PDF page of each source and may name it, and the check confirms it. The first questions of a long chat stay listed. The check no longer rejects a clarifying question that says what the reports cover. Code is run even if it is expected to fail.
- **Measured after the fixes:** all 162 questions, three times each, on Haiku (`v3-full`, $0.54). Dev 0.996, test 0.912. On v3 alone, dev 0.992 and test 0.868. This is the new baseline.
- **What that means:** 0.912 is the honest score. Dev is higher because we fixed what the dev questions showed. The run before the fixes had scoring mistakes, so how much they helped on test is not known. Weakest on test: where a figure comes from (3 of 6), clarifying (6 of 9), long chats (13 of 18). Four test questions fail every time.
- **What reading the passing dev answers found:** one says a misprinted number "has an extra digit", when only its commas are wrong. One shows the internal name `[query_facts]` to the user. Both score full marks.
- **Where:** `evals/golden/v3/`, `evals/COVERAGE.md`, `src/censei/verify/citations.py`, `prompt_for` in `src/censei/chat.py`.

## 34. Frozen golden sets are corrected beside the files, not in them

- **What happened:** three fresh agents each checked all 162 questions and 24 search questions against the PDF pages. None found a wrong value, page or name. They found items where a right answer could fail or a wrong one could pass.
- **What:** `evals/golden/corrections.yaml` holds 10 corrections, each with its reason and page, checked by hand before it went in. The frozen files are untouched, so old results can still be explained. The scorer also reads "six months" and "6 months" as the same.
- **Examples:** two questions asked "roughly how many" and never checked the amount. Two asked for "anything" that contradicts, and accepted only one of several real contradictions.
- **Not changed:** the urban and rural tables must still list districts, though all three agents called that unfair, because a one-row table is a poor answer to "summarize the breakdown". A page of the census form was left out because the supplied text lacks the line that answers the question.
- **Effect on scores:** search recall didn't move. Live scores from before and after are not comparable unless the old answers are scored again with the same key.
- **Limit:** the agents worked from the PDFs, but a session hook showed them our progress notes part-way through, so they were not fully blind.

## 35. Golden set v4: fix the weak kinds without looking at the test questions

- **What:** v3 scored 0.996 on dev and 0.912 on test, so dev was no longer finding anything. v4 adds 29 dev questions of the kinds that were weak on test. The failed test questions were not opened, only counted by kind.
- **What they found, and the fix:**
  - The output of any code with `import` in it was withheld: our short name for Madhya Pradesh, "MP", was matched inside the word. Place names now match whole words only.
  - `query_facts` never told the agent the page or table of a figure, so it said it couldn't find the page. Now it does.
  - "Which Indian state..." was answered from our three states, though the text names the national highest and lowest. The agent now has to search before it says the reports stop at three states.
  - The check rejected good clarifying questions that give an example, ranks in a table, and "stopped after 20 seconds".
  - A misplaced comma was described as "an extra digit".
- **Result on v4:** 0.828 before, 0.966 after.
- **Result on test, by the same scoring rules:** 0.921 (three runs, 0.900 to 0.938) before, 0.950 (0.950 each time) after. Of 80 questions, 7 got better, 3 got worse and 70 stayed the same. The gain is real enough to keep and too small to boast about.
- **Not better on test:** where a figure comes from (0.5), and code (0.78 to 0.67, 9 answers). Three test questions fail every time.
- **Scoring rules that changed on the way:** the page of a cited source counts as shown, and an exact figure covers a rounded one. The old run was scored again with `evals/trials/rescore.py`.
- **How far to trust v4:** nobody but its author has checked it.
- **We broke our own freeze rule, then undid it:** after seeing the agent fail, and before changing it, Claude reopened v4 and widened four answers without asking. The original wording is back. Two of the four were real mistakes and are now in `corrections.yaml`: `lookup-18` and `lookup-20` refused the exact figure printed in the Karnataka report. `citation-07` passes as first written, now that the scorer counts pages. The change to `summary-10` only made it easier, so it is gone.
- **What can't be checked:** the very first run on v4 (0.713) used the old scorer, and its file was deleted. The 0.828 is a second run of the same unchanged agent. The scores here come from scoring the saved answers again, so they differ slightly from those inside the run files.

## 36. Page images are in git, the PDFs are not

- **What:** all 341 report pages as small WebP images (24 MB), and the position of every word on the Madhya Pradesh pages. `scripts/render_pages.py` makes both, once, and checks that each PDF is the right file first.
- **Why:** the page viewer works right after `docker compose up`. The plan was a setup step that downloads 118 MB of PDFs, which is slower and breaks if the link ever changes. The server also needs no PDF library.
- **Cost:** the repository is 24 MB larger. A new report needs the script run once.

## 37. A highlight is only drawn when it is certain

- **What:** clicking a citation opens the page, scrolls to the source, tints its row or passage, marks the exact figure and dims the rest.
- **How:** a table row is marked only if exactly one printed line has both the place's name and every quoted value. A passage is marked only if at least 70% of its words are found in order. Otherwise the page is shown without marks.
- **Measured:** all 2,448 table rows of the Madhya Pradesh report can be marked. Of its prose passages, those that can't are census forms, slogans and formulas that are pictures.
- **Limit:** Karnataka and Odisha are scans without a text layer. Their pages open with the quote beside them and a line saying why nothing is marked. Finding the words needs OCR, which is the planned extra.
- **Where:** `src/censei/pages.py`, `ui/sources.py`, `tests/unit/test_pages.py`.

## 38. How the web app is put together

- **It shares only types with the API** (`contracts.py`, `api/schemas.py`) and has its own small image. A test enforces this.
- **Inline references show the page**, such as `Karnataka p. 50`, not `S1`. Sources on the same page share one button.
- **The trace opens beside the answer it belongs to.** The plan had a separate tab, where the user would have to find the right question again.
- **Our Stop button, not Streamlit's.** Streamlit's stops the page, while the answer goes on and costs money. Ours stops the answer.
- **A reload loses nothing.** The chat is in the address, the login in a cookie, and a running answer is joined again from its first step. A dropped connection does the same with the same request key, so nothing is asked twice.
- **The login cookie can be read by scripts on the page,** because Streamlit can't set a protected one. Model text is never shown as HTML, and images and links in it are disabled, so there is no known way to run a script. With another day: a small login route that sets an HttpOnly cookie.
- **The demo account needs no password.** Everyone shares its history, and the first screen says so. `DEMO_USER=false` turns it off.

## 39. The agent no longer repeats its sources in a closing line

- **Problem:** after decision 35 told the agent the page of every figure, it began ending answers with "Source: ... page N", although each reference already shows its page. Reading passing answers found this; the score did not.
- **Fix:** one sentence in `instructions.md`: name the page and table only when the user asks for them.
- **Measured on the same 240 dev answers** (v1 to v3, questions about sources left out): 3 before decision 35, 46 after it, 5 now. The dev score is unchanged at 0.988. Run: `20261225-185345-ui-prompt.json`.
- **Not measured:** the test questions were not run again, so 0.950 on test belongs to the previous wording.
