# Case study: a data quality pipeline that shows its work

## The problem

Most data I have worked with arrived as spreadsheets: a download from a data provider, an export
from a till, a sheet someone keeps by hand. Before any analysis, someone has to find out what is
wrong with it, fix what can be fixed, and decide what to do with the rest. Usually that happens in
Excel, by hand, and leaves no trace: a deleted footer row, a duplicate removed, a date read the wrong
way round. When the numbers later look odd, nobody can say what was done to the data.

AI summaries make this worse in a new way. A language model asked to describe a dataset writes
fluent text with numbers in it, and some of those numbers are wrong. The reader cannot tell which.

So the question was: can a tool take a messy file, clean it, and explain what it found, while every
change and every number in the explanation can be traced back to the data?

## What I built

dq-pipeline reads CSV, Excel and Google Sheets into DuckDB and runs six layers: input, profiling,
validation, cleaning, an AI summary and a report. It runs from the command line, from a step-by-step
browser interface, in GitHub Actions on every push, and as a public demo.

## The decisions that shaped it

**Raw means raw.** Every value is loaded as text, exactly as it arrived. `001` stays `001`, `1,50`
stays `1,50`. Typing happens later, in a step that is logged and counts what could not be read.
*Cost:* one more layer of tables and views. *Gain:* when a number looks wrong, the original text is
still there to compare with.

**Cleaning is configuration, and every step needs a reason.** Removing footer rows, duplicates or
test entries is a line in a YAML file with a `reason` written by a person. A step without a reason is
an error. Removed rows are not deleted: they move to a `rejected_` table with the step that removed
them. *Cost:* the tool cannot "just fix" a file. *Gain:* the cleaning log reads like an audit trail.

**Validate twice.** Checks run on arrival and again after cleaning. Only the second result decides
the verdict, but the first is kept as a record of what the source looked like.

**The tool proposes, the person decides.** `dqp init` looks at a file and writes everything it can
see (delimiter, header rows, sheets, missing-value markers) and proposes the rest as comments to
accept: codes to keep as text, rows to set aside, rules that hold today. When it cannot know (is
`03-04-2024` the 3rd of April or the 4th of March?), it asks instead of guessing.

**The AI never types a number.** The pipeline first computes every number the summary may use,
each with an ID (`final.fail`, `clean1.rows_removed`). The model writes placeholders like
`{{final.fail}}` and the code fills in the values. A checker then rejects any draft that contains a
number of its own, refers to a fact that does not exist, leaves out a required fact, or says all is
well when the run did not pass. A rejected draft falls back to a template that writes the same
facts in fixed sentences.

## What the real data showed

I tested it on three datasets, because synthetic data never has the problems real data has.

- **Online Retail II** (1 million transactions from a UK online shop). The first week of December
  2010 is in both yearly sheets: 22,523 lines. A rule proves the two copies identical before one is
  set aside. 11,812 lines are exact duplicates, 232,662 have no customer ID. Monthly totals are
  checked against the daily totals, the daily totals against the transactions, and the monthly net
  sales against a separate pandas calculation: equal within £0.01 over 24 months.
- **My MSc thesis data** (six source files). The Artprice download has a contact note and a
  description under the data, and Excel had turned two numbers next to them into dates in 1900.
  Nobody told the profiler where the data ends: it found those rows because they don't fit their
  column's type. Two rules tie my master sheet back to the raw downloads; the art index matches the
  source in all 112 quarters.
- **A copper market panel** (800 months). One real gap: October 2025 has no inflation-adjusted price
  because there was no US CPI release during the federal shutdown. The rule allows exactly that month
  and would flag any other.

## Where I was wrong

The most useful findings were mistakes in my own work that the checks caught.

- The first monthly mart of Online Retail included December 2011, which ends on the 9th. The headline
  numbers compared it with full months and showed a refund rate of "+1153%". Only complete months go
  in now, and a rule guards it.
- Typing first turned a timestamp column into a date, which merged lines that differed only by the
  minute. Timestamps with a time of day now stay timestamps.
- My first REIT mart included a quarter that held only January.
- With a real model (Gemini), at first only 0 to 1 of 5 first drafts passed the checker. The model
  wrote "percent" after values that already carried a % sign, and "because of" before a recorded
  reason. I changed the instructions, not the checker. Afterwards 4 to 5 of 5 passed, varying by run.
  Passing the checker is still not the same as being right: one accepted text called a warning a
  failure. The checker tests facts and claims, not every word, and the guide says so.

## Making it safe to put online

A public demo means strangers upload files to a server I am responsible for. On a laptop, letting a
rule be any SQL is a feature; on a server it is a hole, because DuckDB SQL can read any file the
server can. Hosted mode locks each session's database to its own folder, with no network and no
extensions, and settings locked so a query cannot unlock them. It refuses settings files that point
anywhere else, caps upload sizes (including workbooks that unpack to gigabytes), stops runs after
three minutes and never uses the server's API key. Each of these has a test that tries the attack.
While writing them I found that the Google Sheets box would read any server path typed into it,
locally as well as hosted; it now accepts only Google Sheets links.

## What I would do next

- Compare value distributions between runs, not only shapes and counts.
- Limit how many sessions the demo runs at once; today the limits are per session.
- Make the AI summary read less like a list of fields, without loosening what the checker enforces.

## In numbers

486 tests on Linux, Windows and macOS, test coverage above 90%, three real datasets run on every
push, a weekly test against a real language model, and a public demo:
https://dq-pipeline.streamlit.app
