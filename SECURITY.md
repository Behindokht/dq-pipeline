# Security and sensitive data

## Where your data goes

**On your own computer** (`pip install dq-pipeline`, then `dqp run` or `dqp gui`), the data does not
leave the computer, with two exceptions you switch on yourself:

- **An AI summary.** Only when an API key is set (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
  `GEMINI_API_KEY`) and the summary is not `provider: none`. The model then receives the fact pack,
  not the rows: dataset, table and column names, check names and result lines (counts, column names
  and date ranges; a rule that cannot run passes on the database's error message, which can quote one
  value), your cleaning reasons, and for headline columns their latest, lowest and highest value with
  dates and the change over a year.
  With `report: show_values: false` the headline values are left out. The provider's own terms
  decide what happens to what it receives. Without a key, or with `summary: provider: none`, nothing
  is sent.
- **Google Sheets.** Reading a sheet needs a public link ("anyone with the link"), so a sheet with
  sensitive data should not be shared that way; export it and use the file instead.

`dqp gui` opens a page that only this computer can reach (127.0.0.1). Streamlit's usage statistics
are switched off. There is no other network traffic.

**What stays on disk:** the run writes the data to `outputs/<dataset>/`: the DuckDB file holds every
table, `report.html` shows values unless `report: show_values: false`, and exports are plain files.
They are not encrypted. Delete the folder when you no longer need it, and keep it out of version
control and shared drives as you would the source file.

**On the public demo** (https://dq-pipeline.streamlit.app) the file goes to a server run by Streamlit
(Snowflake), is processed there and deleted when the session ends, after an hour at the latest. Each
session's SQL can only reach its own folder and no AI model is used (see `src/dqp/hosted.py`), but all
visitors share one server process, and the server is not ours. **Do not upload personal or
confidential data to the demo**; the page says so too.

## What has and has not been checked

Tested, in the test suite: the hosted-mode lock against reading other files or other sessions'
uploads, writing files, network access, installing extensions, settings files pointing elsewhere,
oversized uploads and workbooks, endless queries; the summary checker against prompt injection
through column names and cleaning reasons; formula injection in exports; that the local GUI is
reachable only from this computer.

Not done: an independent security review or penetration test. The code is open, so anyone can read
what it does.

## Reporting a problem

Please report security problems privately, through GitHub's "Report a vulnerability" (Security tab
of the repository), not in a public issue.
