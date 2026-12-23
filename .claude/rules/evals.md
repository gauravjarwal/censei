---
paths:
  - "evals/**"
---

# Evals

- Expected answers are read from the PDF page by eye, never copied from our own parser or model.
- A golden set with a `.frozen` file is never edited. Make a new version and say why in its header.
- Tune on the dev split only. Run the test split to report, not to improve.
- Report a range over repeats, not one number. A change smaller than that range is noise.
- Every run is saved in `evals/runs/` with the model, settings and cost.
- Live runs stop at `MAX_USD`.
