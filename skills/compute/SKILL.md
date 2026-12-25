---
name: compute
description: Answer a question that needs arithmetic, counting, filtering or comparing, using Python.
---

# Work something out

1. Get every input first with `query_facts`, in one call if possible. Note the dataset handle, such as `D1`.
2. Write the calculation in `run_python`, with that handle in `datasets`. Never do arithmetic in your head, not even a subtraction or a count.
3. Print each number the answer needs, with a label. A number that isn't printed can't be cited.

```python
df = data["D1"]
rates = df.set_index("place")["value"]
print("highest:", rates.idxmax(), rates.max())
print("lowest:", rates.idxmin(), rates.min())
print("gap:", round(rates.max() - rates.min(), 2))
```

Each dataset has the columns `ref, place, state, measure, year, residence, sex, value`.
To compare years or residences, pivot: `df.pivot(index="place", columns="year", values="value")`.

## If the code fails

Read the last line of `stderr`, fix that cause, and run it again. If the same thing fails twice, print `df.head()` and `df.dtypes` and look before trying a third time.

## Rules for census figures

- Never add up or average rates, ratios or percentages across places. Recalculate them from counts.
- A state's own row isn't a district. Leave it out when counting or ranking districts.

- A 2001 count worked back from 2011 and a printed percentage change is an estimate, because the percentage is rounded. Print it rounded to two or three digits, and write "about 3.7 lakh".
- Two estimates that are close may be in either order. Say so.

## Writing the answer

State the result first, then the figures behind it. Cite `R1` for what the code worked out, and `S1` for printed figures.
