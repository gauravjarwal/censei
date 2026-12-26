---
name: lookup
description: Answer a question about one or more printed figures, a ranking, or a definition.
---

# Look something up

1. **A figure for a district or state:** call `query_facts`. It knows everyday names, so pass the user's own words. If the user gives no year, use 2011.
2. **A ranking** ("highest", "lowest", "top five"): use `districts_of` with `sort`. The first rows are the answer. Don't look districts up one by one.
3. **Growth or change since 2001** in population, Scheduled Castes or Scheduled Tribes: the reports print the change itself, not the 2001 count. Look up `population_decadal_change`, `sc_decadal_change` or `st_decadal_change`, also for `rural` and `urban`.
4. **A state's figure for 2001 or earlier** that `query_facts` doesn't have: call `search_docs` with `include_charts`. The charts print state figures for each census back to 1951 or 1961. If they want the exact number and the chart rounds it, or no chart has it, work it out: the text prints how many people a state gained since 2001. Search for "decadal change 2001-2011 absolute: net addition, total increase of persons", and take that from the 2011 figure with `run_python`.
5. **A definition or an explanation:** call `search_docs`.
6. **India, another state, or "which state":** start with `search_docs`, not `query_facts`. The text quotes national figures and names the highest and lowest states, in the words "Among the States/UTs" or "in the country".
7. **A relationship** ("new districts", "coastal", "made up of"): start with `explore_ontology`, then look up the figures.

## Writing the answer

- One or two sentences. Lead with the figure, with its unit and year.
- Put the reference right after the figure: `Yadgir's literacy rate was 51.83% in 2011 [S1].`
- If a problem came back with the result, tell the user what it means for the answer.
