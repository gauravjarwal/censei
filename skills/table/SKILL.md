---
name: table
description: Build a table that the user can view and download.
---

# Build a table

1. Get the data with `query_facts`.
   - **A table "from this report" has a row for every district**, and the state's own row first. Put the state in both `places` and `districts_of`. A table of the state alone hides most of the report.
2. Shape it in `run_python`: one row for each place, one column for each figure. Save it with `save_table(df, title)`.
3. In the same code, print the table, so that the answer can cite its values.

## Example: "Build a table of the urban vs rural breakdown from this report"

Look up `measures: [population, residence_share], places: [Odisha], districts_of: [Odisha], residences: [rural, urban], years: [2011]`. Then:

```python
df = data["D1"]
df["column"] = df["residence"].str.title() + df["measure"].map(
    {"population": "", "residence_share": " (%)"}
)
table = df.pivot(index="place", columns="column", values="value")
table = table.loc[["Odisha", *table.drop("Odisha").sort_values("Urban (%)", ascending=False).index]]
table = table.reset_index().rename(columns={"place": "Place"})
table.columns.name = None
save_table(table, "Rural and urban population of Odisha and its districts, 2011")
print(table.to_string(index=False))
```

## Rules

- Use clear column names with units, such as `Literacy 2011 (%)`.
- Sort by what the user cares about. If they didn't say, sort by the main figure, largest first.
- Keep the printed precision. Don't round.

## Writing the answer

The table is shown to the user, so don't repeat it in the text. Write one or two sentences on what stands out, with references. Put the table's id, such as `A1`, in `artifacts`.
