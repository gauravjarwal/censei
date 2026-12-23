---
name: run-evals
description: Run the evals and compare with the baseline. Use after changing a prompt, skill, tool, model setting or retrieval.
---

# Run evals

The commands arrive in phases 2 and 4. If one doesn't exist yet, say so. Don't invent a result.

1. `make eval-fast` first. It is free. Stop and fix if it fails.
2. `make eval-smoke` for a quick check with the real model.
3. `make eval` for a result worth reporting. State the expected cost before starting.
4. Compare with `evals/baseline.json`. Report each category, the range over repeats, and the cost.
5. Read every new failure and name its cause: retrieval, tool choice, code, citation or model.
6. Update the baseline only when the change is kept, and say what moved.
