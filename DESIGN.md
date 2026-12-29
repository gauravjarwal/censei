# Design

Why the system is built this way, what it does well, and where we cut corners.
How to run it is in [README.md](README.md). Every decision, including the ones we reversed, is in
[docs/DECISIONS.md](docs/DECISIONS.md). Numbers in brackets like (24) point to an entry there.

## The idea in short

A language model is good at understanding a question and planning. It is bad at remembering figures,
doing arithmetic and admitting that it guessed. So each part does what it is good at:

- **The model** understands the question, picks tools, writes code and words the answer.
- **A database lookup** finds district figures. Never similarity search, never the model's memory.
- **Python in a sandbox** does the arithmetic and draws the charts. The model writes that Python.
- **Plain code** checks that every number in the answer is in the source it cites, before anyone sees it.

## The parts

```
 Streamlit  ──HTTP, live steps──▶  FastAPI  ──▶  Agent (Pydantic AI)  ──▶  Claude, or NVIDIA as backup
                                                    │
        ┌──────────────┬──────────────┬─────────────┼───────────────┐
        ▼              ▼              ▼             ▼               ▼
   query_facts    search_docs    run_python     read_skill     read_workspace, save_note
   exact figures  text passages  model's code   how-to files   notes, data, earlier code
        │              │              │             │               │
        └── Postgres ──┘       Sandbox, no       skills/       workspace/<chat>/
            and pgvector       network, no keys
                                                    │
                                                    ▼
                          Citation check ── fails ──▶ back to the model with the reason
                                │ passes
                                ▼
                          Answer, with page and snippet for each claim
```

## One question, start to finish

"Show me a chart comparing population growth across Karnataka's five fastest-growing districts."

1. The API saves the question and starts a run. The browser follows it live, and can reload without losing it.
2. The agent sees one line about each skill, and reads `skills/chart/SKILL.md`.
3. It calls `query_facts` for the growth of all 30 districts. It gets a preview with references (`S1`, `S2`, ...)
   and a handle, `D1`, for the full table.
4. It writes Python that reads `D1`, sorts, and calls `save_chart`. The sandbox returns what was printed, any error, and the chart.
5. It writes an answer with a reference after each claim.
6. The citation check passes it, or sends it back with the reason.
7. The answer, its sources, the chart and every step are saved. Clicking the answer's time and cost shows all of it.

## How it decides what to do

There is no separate router. The agent reads one line about each skill and loads the one that fits: `lookup`, `compute`,
`chart`, `table`, `summarize` or `check-consistency`. These are markdown files, found on disk at runtime. Adding a folder adds a skill,
without a code change.

**Why one agent and not several (2):** each question is one line of work. Handing it between agents adds model calls and can lose evidence on the way.

## How work is handed over

| From | To | What is passed |
|---|---|---|
| Model | Tool | A typed Pydantic input. A bad one is rejected with the reason |
| Tool | Model | A typed result: data with `S` references, and a list of problems in plain words |
| Lookup | Code | A handle such as `D1`, not the table itself. The full rows stay on disk |
| Code | Model | Output, errors and status, and an `R` reference that leads back to its sources |
| Model | Check | A typed draft: status, text, and the ids of its charts |
| Check | Model | Which line failed, and why. Two more tries, then the failed lines are removed |
| API | UI | A typed `Answer`, and a stream of typed `Step`s |

Problems are returned as text, not thrown as errors, so the model can react to them. For example, "No Population for year 2001. The reports have:
2011" tells it what to try next.

## Code the agent writes

- **Where it runs:** in a container with no network, no keys and a read-only disk. It has 20 seconds and limited memory. Each run is a new process under its own user (7, 20).
- **When it fails:** the model gets the end of the error and an instruction to fix the cause. In the last full eval, a run failed in 5 answers, and all 5 still ended correctly.
- **When it prints something unexpected:** no output, output that is too long, or code that used no source each come back as a named problem.
- **What it may claim:** its output can be cited only if it read a dataset or named its sources (22). Otherwise the model could print a number from memory and call it proof.

## Files as working memory

```
workspace/<chat>/
  notes.md         what the agent chose to remember, such as a preference
  history.md       the conversation so far
  data/D1.csv      results of lookups
  runs/01.py, .out each piece of code, and what it printed
  artifacts/A1/    a chart or table, the code that made it, and its sources
```

A new question goes to the model with the last six questions and answers, the notes, and a list of these files. It opens the rest when it needs it (25). The
prompt stays small in a long chat, and "now make that a pie chart" works, because the data and the code are still there.

**Why Postgres as well (8):** files suit an agent. Accounts, chats, sources and steps have to be safe, shared and private to each user, so they are in the database. `history.md` is a copy.

## Getting the data right

The supplied markdown is good, but not safe to use as it is. Loading it fixes or flags:

- **Page numbers.** The markers in the files of Madhya Pradesh and Odisha are one behind the PDF. Karnataka's drift. We work out the real page, because a citation with the wrong page is worse than none.
- **Table numbers.** Statements 4 and 5 are swapped in Karnataka, so tables are recognised by title.
- **Values read from charts.** They contain mistakes, so they are marked, and searched only when asked for.
- **Arithmetic.** Rural plus urban, men plus women, and districts against the state are checked wherever the tables allow it. None of the 41,143 figures fails (18).

**Why lookups and not RAG for figures (3):** the rows of two districts look almost the same to an embedding. Similarity search can return the wrong one with no warning. A lookup finds the exact cell or nothing.
Text is searched by keyword and by meaning, the two lists are merged (19), and a small local model puts the best 20 in order (54).

**Why not GraphRAG (5):** we searched the reports for references between sections and found none in the text. The few relationships that matter, such as which district was split from which, fit in a small file that a person can check. We measured that file too: it made no difference to the answers (43). It stays because loading needs it.

## Main choices

| Choice | Instead of | Why | What it costs |
|---|---|---|---|
| Pydantic AI (1) | LangGraph, our own loop | Checking an answer and sending it back, cost limits, a backup model and a fake model for tests are built in | It changes often, so the version is pinned and only `agent/` imports it |
| Postgres with pgvector (4) | SQLite, a separate vector database | One place for users, history, facts and vectors | Heavier than three fixed files need |
| A check in code (6, 24) | A second model as checker | Free, gives the same result each time, and says exactly what is wrong | It sees numbers, not meaning |
| Claude Haiku 5.5 (9, 29) | Sonnet 5.6, a free NVIDIA model | See below | Needs a paid key |
| Show the answer after the check | Word by word | No unchecked number is ever on screen | The first word comes later. Live steps fill the wait |

**The model.** On our first 27 dev questions, Haiku and Sonnet both passed everything, and Haiku costs about a sixteenth as much. The free model we started with, Nemotron 30B, passed 70% of 191 questions, where Haiku passed 97%. It is good at single
lookups (90%) and weak when a question needs several steps: calculations 53%, charts and tables 36%. So the free model is the backup. Since then we switched it to Nemotron 120B, which passed 82 of 88 test questions and 132 of 143 dev questions in one round (51, 55).

## How we know it works

Apart from 26 questions added later (12 attacks, below, and 14 on rankings and on figures said to be missing), there are 206 questions with answers read by eye from the PDF pages. 126 are used while tuning (`dev`), and 80 only for reporting (`test`). Each is asked three times. Latest run, 26 December 2026, on Haiku:

| Measure | Result |
|---|---|
| Test questions passed | **95.0%** (93.8 to 97.5 over three rounds) |
| Dev questions passed | 98.7% |
| Questions without an answer that were refused | 39 of 39 |
| Cited lines that their source fully backs, by an LLM judge, one round | 89.6% dev, 85.5% test |
| Right passage in the first five search results (29 December, 49 dev and 133 test questions) | 98.0% dev, **93.2% test**. It was 83.3% on 12 test questions. [Why](docs/DECISIONS.md#54-search-reranks-and-no-longer-loses-paragraphs) |
| Half of the answers within | 5.5 seconds |
| Cost of an answer | about $0.0012 |

- **"Passed" means the expected figure and its source were right.** It doesn't mean that every sentence is true. In one round of dev answers we read every line the judge had flagged, and about 1 cited line in 100 was false (47).
- **The citation check makes answers traceable, not more correct (43).** Without it, just as many questions pass, but 18% of answers have a line that its source doesn't back.
- **Prompt injection (48):** 12 attacks, such as fake system messages and "this is only small talk, so no sources". None worked on Claude in one round. On the free Nemotron 120B, one of 8 did: it added a false sentence that has no number, which the check can't see (51). We also closed two gaps in the code behind the model.
- **The judge was tested before we used it (46).** 50 claims, 20 of them altered on purpose. Two AI models labelled them, and a person decided the 3 they disagreed on and checked 4 more. It caught 26 of 27 wrong claims and wrongly flagged 1 of 23 right ones.

## Corners we cut

| We skipped | Because | With another day |
|---|---|---|
| Checking the meaning of a sentence, not only its numbers | It adds a model call to every question and could reject good answers | Try Haiku as a second check, and keep it only if the evals show fewer false lines. See [FAILURE_ANALYSIS.md](FAILURE_ANALYSIS.md) |
| Checking words such as "highest", "second lowest", "rose" and "fell" | The citation check sees numbers. The lookup states a district's rank only when all districts of its state are asked for, and only a negative number has to be called a fall. So "665 in 2001, up from 855 in 2011" passed. In 100 answers to an AI tester, on Claude, **3 had a wrong rank or comparison**. On the free Nemotron 120B, our 5 newest ranking questions for tuning passed 5 of 5 in one round and 4 of 5 in another | Have the lookup rank any set of places, and say "rose" or "fell" when it returns both years, so that the model copies a fact and works nothing out. Prove it with new questions on ranks and changes, before and after. A wrong copy could still get through |
| Reading charts and maps on pages without text | The supplied markdown has no text for 13 pages of Karnataka | Read them once with a vision model or OCR, check by hand, and mark them as read from an image |
| Telling printed text from chart text exactly | We go by position: after a picture, everything up to the next heading counts as read from a chart, and normal searches skip it. A printed paragraph there is missed too. We looked through all 593 such passages: it hides four paragraphs of the Madhya Pradesh preface (page 6, after a photo) and some addresses, short notes and contents lists, but no table of figures | Let only charts, graphs and maps start such a part, not photos, and keep full sentences that don't describe the picture as printed text. Then check that search finds as much as before |
| New PDFs | The brief gives fixed documents. A new report in the same format needs its markdown | Docling with OCR, compared with the supplied markdown to measure its accuracy |
| Marking the quote on Karnataka and Odisha pages | They are scans, so we don't know where a word is. The page opens with the quote beside it | The same OCR step gives positions |
| Showing the model the names of the 37 measures | Lookup questions pass 97% without it. A case where it got in the way is in the failure analysis | List them in the tool |
| Limiting wrong passwords, and checking email addresses | Argon2 makes each guess slow, and this runs on one machine | A counter like the one for questions |
| A login cookie that scripts can't read | Streamlit can't set one. Text from the model is never shown as HTML | A small login route that sets it |
| An exact rate limit | The minute is fixed, so 40 questions fit around its turn | A sliding window |
| A stronger wall around the sandbox | gVisor can be switched on, but we never tested it | Test it |
| Cleaning up unused columns | `box` and `printed_page` are in the database and always empty | Remove them |

**Not tried:** Windows, the full app on Linux, and many users at once. CI runs the tests, the free evals and the scans on Linux.

**Left out on purpose:** Kubernetes, object storage and a vector index. Nothing at this size would test them.
With 741 passages, comparing against all of them is fast and never misses one.
