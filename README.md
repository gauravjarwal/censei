# Censei

Ask questions about three Indian census reports (Karnataka, Madhya Pradesh and Odisha, 2011) and get
answers, summaries, charts and tables. Each claim shows the page it came from, and code checks that
its numbers are in that source.

## Run it

You need [Docker](https://docs.docker.com/get-started/get-docker/) with Compose, and one model key:
[Anthropic](https://platform.claude.com/) (recommended) or [NVIDIA](https://build.nvidia.com/)
(free, but clearly weaker). On our 191 test questions:

| | Claude Haiku 5.5 | NVIDIA Nemotron 30B |
|---|---|---|
| Passed | 97% | 70% |
| Typical time per answer | 5 s | 35 s |
| Cost per question | about $0.001 | free |

"Passed" means that the expected figure and its page were right. It doesn't mean that every sentence is true: code checks
the numbers, not the words around them. [What we found when we checked the words](docs/DECISIONS.md#47-we-check-numbers-not-sentences)

The free model is now Nemotron 3.5 Super 120B. On 29 December it passed 82 of the 88 test questions it could be asked (93%) and 132 of 143 dev questions (92%), each asked once. On the 79 test questions that Claude was asked too, it passed 94% and Claude 95%, but Claude's run was before the last search change. [Details](docs/DECISIONS.md#55-the-chatbot-measured-again-with-the-new-search)
If NVIDIA refuses it because its limit is used up, Qwen4 35B answers instead.

With both keys, NVIDIA only answers when Claude can't be reached. [Why Claude](docs/DECISIONS.md#29-haiku-55-answers-the-questions)

```sh
cp .env.example .env        # then put your key in it
docker compose up --build
```

Open **http://localhost:8501** and click **Try it now**. The first start builds the images and
downloads the embedding model. If something is missing, the page says what it is and how to fix it.

To stop it, press Ctrl+C or run `docker compose down`. Chats are kept. `docker compose down -v`
deletes them.

## Work on it

You also need [uv](https://docs.astral.sh/uv/) and `make`.

| Command | Does |
|---|---|
| `make setup` | Install the locked dependencies |
| `make check` | Lint, types, all tests, and the check that every requirement has proof |
| `make eval-fast` | Check ingestion and search. Free |
| `make eval-smoke` | Ask 8 questions for real. About a cent |
| `make eval` | Ask every question three times. Stops at `MAX_USD` |

## Read more

| File | Holds |
|---|---|
| [DESIGN.md](DESIGN.md) | Why it is built this way, how well it works, and the corners we cut |
| [FAILURE_ANALYSIS.md](FAILURE_ANALYSIS.md) | Three questions where it breaks, why, and how to fix it |
| [docs/TECH_SPEC.md](docs/TECH_SPEC.md) | How it is built |
| [docs/DECISIONS.md](docs/DECISIONS.md) | What was chosen, why, and what was rejected |
| [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) | Each requirement and its proof |
| [evals/COVERAGE.md](evals/COVERAGE.md) | What the test questions cover, and what they don't |
