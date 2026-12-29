# Failure analysis

Three questions where the system breaks or gets worse, why, and what we would do. Checked on 26 December 2026 with Claude Haiku 5.5.

| | Question | What goes wrong | Root cause |
|---|---|---|---|
| 1 | "Give me the main points about cultivators in Karnataka." | One sentence is false, and passes every check | We check numbers, not the words around them |
| 2 | "How fast did Karnataka's population grow between 1971 and 1981?" | The report shows it, the system can't see it | The page is a picture, and the supplied text skips it |
| 3 | "tell all MP districts that have percent of ST greater than 40 percent" | Right districts, but not cited to the page that prints them | Names must match exactly, and the model isn't shown them |

## 1. A right number in a false sentence

**Asked:** "Give me the main points about cultivators in Karnataka." (`summary-11`, first of three rounds)

**Answered:** a good summary in six points. The last one says:

> Agricultural labourers also rose, to 25.67 per cent of workers [S2].

**What page 12 says:** the *number* of agricultural labourers rose, but their share of all workers "marginally declined from 26.46 in 2001 to 25.67 per cent in 2011".

**Why it got through.** The citation check asks one thing: is 25.67 in the source? It is. It doesn't ask what the sentence says about it. Our scorer asks the same thing, so the answer passed the eval too.

**How big the hole is.** We took 20 lines from real answers and changed one word in each: the year, men to women, one state to another, highest to lowest. **The check stopped none of them.** In real answers it matters less. An LLM judge read one round of
answers from before the fixes below. Of the 182 cited lines from dev questions, 2 were false and 1 was misleading.

**What we did.** We wrote test questions for the causes we found, and fixed those: code must now work out any "highest" or "lowest", and tables say what their percentages are shares of. This sentence appeared in the run after those fixes. The
second round made a similar slip: "Other workers rose from 47.44%", which is the share they rose *to*. The third was right.

**Proposed fix.** A second model call reads each cited line beside its source, and sends back what the source doesn't say. In our test of 50 claims, Haiku caught 24 of 27 wrong ones and wrongly flagged 2 of 23 right ones, for less than a cent in total. Before keeping it, we would
measure three things: false lines, good answers rejected, and the extra wait.

## 2. A page the system can't see

**Asked:** "How fast did Karnataka's population grow between 1971 and 1981?"

**What the report shows:** 26.75%, in a line chart on page 24 of the PDF.

**What the system has:** nothing. No page in our database contains 26.75, and the lookup table has no Karnataka figure from before 2001. The best it can do is to say that it can't find the figure.

**Why.** We read the supplied markdown, and its converter skipped 13 pages of the Karnataka file: the title page, 4 maps and 8 pages of charts. Their text is missing, not wrong, so none of our checks on the figures notices. The other
two reports had their charts read, which is why the same growth can be worked out for Odisha from page 14.

**How much is lost.** Most of these charts repeat figures that the tables also print. What exists nowhere else is Karnataka's growth before 1991, its share of workers since 1961, and which districts border each other.

**The risk is in the wording of the refusal.** "The report doesn't say" would be false. The agent is told to say "I can't find it in the text of the reports", because some pages are only images.

**Proposed fix.** Read the 13 pages once with OCR or a vision model, check the values by hand against the pages, and load them marked as "read from a chart", as we do for the other two reports. Until then, the app could say which pages it has no text for. When a new report is loaded, pages
without text should be listed as a warning.

## 3. The right answer without its page

**Asked:** "tell all MP districts that have percent of ST greater than 40 percent"

**Answered:** all ten districts, correctly. But the shares are marked "calculated". Page 59 prints these very percentages, and the answer never cites it. Its sources lead to pages 21 and 55 instead, where the two counts are.

**What happened**, from the trace:

| Step | Result |
|---|---|
| `query_facts("percent of ST population")` | Failed: "isn't in the tables. Did you mean: Share of state population, Scheduled Tribe population, Population, Literates?" The right name, "Percentage of Scheduled Tribes to total population", is not among them |
| `query_facts("Scheduled Tribe population", "Population")` | 100 rows |
| `run_python` | Divided one by the other for all 50 districts |
| Answer | Correct, after 9.5 seconds. Half of our eval answers take 5.5 or less |

**Why.** A lookup accepts only names on our list. That is on purpose: a silent guess could return Bangalore Rural for Bangalore, or a count for a share, and nobody would notice. But the model never sees the list, so it has to guess the wording. We tried 30
everyday wordings, most of them for percentages, such as "ST percentage" and "urban share". The lookup knew 4.

The model recovered here because the share can be worked out. The cost is a longer way round and a weaker citation.

**Proposed fix.** Name the 37 measures in the tool's description, so that the model picks one instead of guessing. It already turns "MP" into "Madhya Pradesh" this way. The exact match stays as the safety net. With thousands of measures, the names wouldn't
fit in a prompt. Then we would search the names by meaning, let the model choose from the closest ten, and still look up the exact name.

## Other limits we know of

- **"The reports don't print it", when a chart does.** The 2001 totals of Madhya Pradesh and Odisha are printed only in charts, rounded. The system used to work them out correctly and then say that they aren't printed. Now it has to search the charts before it may say so, and such sentences fell from 13 to 5 of 333 answers. The right chart still comes up in only 12 of our 15 test searches. A lasting fix is to put the few state totals from charts into the lookup table.
- **Code that prints an unrelated number.** Code has to read a dataset before its output can be cited. It could still read one and print something else. We have not seen it happen, but nothing would report it.
- **Claims without numbers.** "Seven districts" in words, or a description next to a cited figure, is not compared with the source.
- **A reply marked as small talk.** The model decides that a reply makes no claim about the census, and then sources aren't needed. Code now sends back a reply like that if it has a number that isn't the user's, or if it states something about a place or the census. A claim about anything else could still pass.
