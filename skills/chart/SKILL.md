---
name: chart
description: Draw a chart, plot or graph.
---

# Draw a chart

1. Get the data with `query_facts`. To chart a "top five", look up all the districts and pick the five in code.
2. **A state over many censuses** (such as 1961 to 2011): `query_facts` has only 2001 and 2011. Call `search_docs` with `include_charts`, for example "population by residence 1961-2011". Type the values into the code, name their S references in `sources`, and use a line chart. Tell the user that the values were read from a chart in the report.
3. Draw it with Plotly in `run_python`, and save it with `save_chart(figure, title)`.
4. In the same code, print the plotted values, so that the answer can cite them.

| The question compares | Use |
|---|---|
| Places on one measure | Horizontal bars, longest at the top |
| Two years, or rural and urban | Grouped bars |
| Parts of a whole | Stacked bars. Not a pie |
| Two measures across many places | Scatter, labelled |

```python
df = data["D1"].nlargest(5, "value")
fig = px.bar(
    df,
    x="value",
    y="place",
    orientation="h",
    text="value",
    labels={"value": "Growth 2001-2011 (%)", "place": ""},
)
fig.update_yaxes(autorange="reversed")
fig.update_layout(template="plotly_white")
save_chart(fig, "Fastest-growing districts of Karnataka, 2001-2011")
print(df[["place", "value"]].to_string(index=False))
```

## Rules

- Name the measure and its unit on the axis. Put the place and the year in the title.
- Bars start at zero.
- With years on an axis, use text: `df["year"] = df["year"].astype(str)`.
- Save one chart, unless the user asked for more.

## Writing the answer

One or two sentences on what the chart shows, with the key values and their references. Put the chart's id, such as `A1`, in `artifacts`.
