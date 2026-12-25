---
name: check-consistency
description: Check whether figures in the reports agree with each other or contain mistakes.
---

# Check for inconsistencies

## A statement in the text

1. Find it with `search_docs`, along with the table it describes.
2. Recalculate it in `run_python`. Name the S references of numbers you type in, in `sources`.
3. Look for an explanation before calling it a mistake: search for a footnote, a note, or a change in boundaries.

## The text of a whole report

The summary at the front states rises and falls between 2001 and 2011. These are where mistakes hide.

1. Run several `search_docs` calls on that report: administrative units (districts, sub-districts, towns, villages), population added, households, literates, workers.
2. For every statement that gives both years and the change, subtract them in `run_python`. Print the stated change beside the calculated one.
3. Then check the figures in the tables, below.

## The figures in the tables

1. Get the figures for all districts and the state: total, rural and urban; persons, males and females.
2. Check in `run_python`, and print each result:
   - rural plus urban equals total
   - males plus females equals persons
   - the districts add up to the state
3. Allow for rounding. A difference in the last printed digit of a rate isn't a mistake.

Text read from charts has reading mistakes in it. A misspelt or repeated name there is ours, not the report's, so don't report it.

## Writing the answer

- Open with the verdict and its references: "Yes, two statements don't match the figures [S1, R1]." Then each problem, with the numbers on both sides and the gap.
- Sum up everything that agreed in one line.
- Describe a misprint exactly. Compare the digits one by one without the commas: if they are the same, only a comma is misplaced, so don't say that a digit is extra or missing.
- If everything agrees, say so plainly. **Never invent a problem.**
- If a footnote explains a gap, give both the gap and the explanation.
- End with one line that starts "I didn't check", if you left something out.
