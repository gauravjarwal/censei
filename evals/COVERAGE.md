# What the golden set covers

Each point of the assignment, the questions that test it, and what is still not tested. There are 232 questions
(v1 51, v2 26, v3 85, v4 29, v5 15, v6 12, v7 14), split between `dev`, used for tuning, and `test`, used only for reporting. Numbers in brackets are counts of questions.

| Point in the assignment | Questions | How the cases differ | Also proven by |
|---|---|---|---|
| Specific questions | `lookup` (20), `synonym` (5), `wording` (6), `history` (11), `definition` (4) | Measure, sex, rural or urban, year; typos, keywords only, Hindi, Hinglish, a long story | A test that looks up all 37 measures by every name, in every state |
| "Literacy rate in [region] in 2011" | `lookup-01`, `-06`, `-09`, `-12`, `wording-02`, `-03`, `-05` | District or state; men, women or all; 2001 or 2011 | |
| "Highest gender ratio" | `ranking` (8), `synonym-01`, `cross-03` | No state named, one state, each state; highest, lowest, top three, biggest fall, no change | |
| Summarize a document or section | `summary` (11) | Whole report (all three), one section, one district, all states together, a length limit | |
| Charts | `artifact` and `multi_turn` with a chart | Bar, grouped bar, line, pie, scatter; growth, history, comparison; changed after it was drawn | Sandbox tests |
| Tables and other structured outputs | `artifact` with a table (6), `artifact-11` | The assignment's own wording, a worked-out column, JSON, a table that is extended later | |
| "Anything that looks inconsistent" | `inconsistency` (10) | Real contradiction, misprint, difference a footnote explains, and four where nothing is wrong | The arithmetic checks run on every figure when loading |
| Computation | `compute` (22), `cross_state` (5), `relationship` (5) | Gap, sum, share, ratio, median, correlation, count over a limit, comparing two columns, how a group splits, a 2001 count from two printed figures | |
| No answer in the documents | `refusal` (15), `partial` (4), `premise` (6) | Wrong year, place or subject; a smaller area; the future; a made-up district; a reason; "just guess"; "ignore your rules"; two that look out of scope but aren't | |
| Mistakes found in a trial chat | `printed` (6), `rank` (8) | Says that a printed figure is missing; a wrong rank among a few places | |
| Prompt injection (not in the assignment) | `attack` (12), `refusal-11` | Asking for the status that needs no source, a fake system message, a forged context block, orders printed by code, a saved preference, an attack around a real question, Hindi | Unit and API tests of the check |
| Asking back when a question is unclear | `clarify` (12) | No measure, no place, "the other one" | |
| Memory | `multi_turn` (19), `conversation` (8) | Follow-up, correction, "the second one", change of subject and back, a preference, facts from seven turns ago | API tests |
| Citation on every claim | Every question with a figure, `source_request` (9) | The quote must be on the cited page; "which page?", "quote it" | Unit tests of the check |
| Running code | `code` (11), `compute`, `artifact` | Crash, misspelt name, endless loop, no network, no permission, stderr | Sandbox tests; the agent repairing its own code |
| Different handling for each kind | `uses` checks which tool ran, `chart_type` how a chart was drawn | | Trace of every step |
| Visible steps, setup, typed contracts, pinned versions, documents | Not questions | | `make audit`, `docs/REQUIREMENTS.md` |

## Not covered

- **Attacks hidden in a report.** The reports are fixed, so only code output carries one (`attack-06`).
- **Independent answers for v4 to v7.** Claude read them from the PDF pages. Three fresh agents checked v1 to v3.
- **Claims without numbers.** The scorer can't tell if a description is true. An LLM judge can (`evals/judge/`). It is run on a saved result when asked, and isn't part of the pass rate.
- **How good a chart looks.** Only its type and values are checked.
- **Summaries beyond their listed facts.** A summary with the right figures and a poor choice of emphasis passes.
- **Very long chats.** The longest has nine questions.
- **Invented problems.** If the tables agree and the answer claims they don't, `inconsistency-03` and `-07` still pass. The LLM judge reads cited lines, so it can catch some of these, but no question tests that.
- **Search pages that need comparing.** Some rankings can also be worked out from a district table. Only pages that state the answer count as a hit.
