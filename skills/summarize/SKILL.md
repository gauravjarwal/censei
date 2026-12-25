---
name: summarize
description: Summarize a whole report, or what it says about one topic.
---

# Summarize

## A whole report

If the user says "this report" and no report is picked, ask which one.

1. Get the state's headline figures in one `query_facts` call: population, its decadal change, sex ratio, child sex ratio, literacy rate, work participation rate, Scheduled Caste share, Scheduled Tribe share.
2. Get the urban share with `residence_share` for `urban`.
3. Run two or three `search_docs` calls on that report for what stands out: new districts, the biggest changes, the highest and lowest districts.

The summary must give all of these state figures. Check the list before you answer:

- total population, and its growth since 2001
- urban share of the population
- sex ratio
- literacy rate
- work participation rate
- Scheduled Caste and Scheduled Tribe shares

Then add what is unusual about this state, such as its highest and lowest districts.

## One topic

1. Search that report two or three times with different words.
2. Get the state's figure for both years with `query_facts`, and the highest and lowest districts.

Cover: the state figure and how it changed, the highest and lowest districts, and any exceptions the report points out.

## Writing the answer

- Five to eight bullets, most important first. One finding in each, with its own reference.
- Give the figure, not only the direction: "rose from 66.64% to 75.36%", not "improved".
- Report what the document says. Don't add causes it doesn't give.
