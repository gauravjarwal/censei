# Censei

A chatbot for three Indian census reports from 2011: Karnataka, Madhya Pradesh and Odisha. It answers questions,
summarises, and makes charts and tables. Answers show the page and snippet they come from, and code checks the
figures against them.

## Run it

You need [Docker](https://docs.docker.com/get-started/get-docker/) with Compose. Nothing else: a free NVIDIA key is included.

```sh
docker compose up --build
```

Open **http://localhost:8501** and click **Try it now**. The first build takes the longest, because it downloads the search
models. If something is missing, the page says what it is and how to fix it.

Stop it with Ctrl+C or `docker compose down`. Chats are kept until you run `docker compose down -v`.

**The model** is Nemotron 3.5 Super 120B. If NVIDIA refuses it because of its limits, Qwen4 35B answers. The free tier
can refuse both for a while. Half of the answers take less than half a minute, and hard ones up to a few minutes. If
you also set an Anthropic key, Claude Haiku 5.5 answers instead. It is several times faster and costs about $0.001 a
question.

**To use your own key,** copy `.env.example` to `.env`, put the key in it, and start again. Do this if answers say that
the model provider is busy: everyone who uses the included key shares its limits. An
[NVIDIA key](https://build.nvidia.com/) is free.

## Try these

- What was the literacy rate in Yadgir in 2011?
- Which Karnataka district had the highest gender ratio?
- Show me a chart comparing population growth across Odisha's districts. *Then:* now only the top five.
- Summarize the key findings in the Madhya Pradesh report.
- What was the literacy rate in Yadgir in 2021? *(not in the reports)*

**To see what happened,** click the time under an answer. It shows every model call, every tool with its input and result,
the code that ran and what it printed.

## How good is it?

It passed 93% of the 88 test questions we could score, which we didn't use for tuning. What that means, and where it still
fails, is in [DESIGN.md](DESIGN.md).

## Work on it

You also need [uv](https://docs.astral.sh/uv/) and `make`. The commands that ask questions need a key in `.env`.

| Command | Does |
|---|---|
| `make setup` | Install the locked dependencies |
| `make check` | Lint, types, tests, and a check that each requirement has proof |
| `make eval-fast` | Test loading and search, without an LLM |
| `make eval-smoke` | Ask 8 questions for real |
| `make eval` | Ask all 232 questions three times. Takes many hours on the free model |

| Folder | Holds |
|---|---|
| `src/censei/agent/`, `src/censei/tools/` | The agent and its tools |
| `skills/` | The instructions it reads at runtime |
| `src/censei/verify/` | The citation check |
| `src/censei/ingest/`, `src/censei/retrieval/` | Loading the reports, and search |
| `src/censei/sandbox/` | Where generated code runs |
| `src/censei/api/`, `ui/` | FastAPI and Streamlit |
| `evals/`, `tests/` | Questions with known answers and saved results, and the tests |
| `docs/` | Each point of the assignment, with its proof |
