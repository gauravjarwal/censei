---
paths:
  - "evals/**"
---

# Evals

- Expected answers are read from the PDF page by eye, never copied from our own parser or model.
- A golden set with a `.frozen` file is never edited. Make a new version and say why in its header.
- To fix a frozen question, add it to `evals/golden/corrections.yaml` with the reason and page. Get a yes first, and score old answers again before comparing.
- Never one case per kind of question. Write several that differ in wording, place, measure, sex, year or difficulty, in both splits. Keep `evals/COVERAGE.md` up to date.
- Tune on the dev split only. Run the test split to report, not to improve.
- Report a range over repeats, not one number. A change smaller than that range is noise.
- Every run is saved in `evals/runs/` with the model, settings and cost.
- Live runs stop at `MAX_USD`.
