"""`dqp init <file>`: write a starter config by looking at the file.

What it decides (and writes as active settings):
  - csv or excel, from the file's content (so data.xlsx.xlsx or data.csv.xls work)
  - CSV: delimiter, header, lines to skip, encoding
  - Excel: which sheets hold a table, and on which row(s) each table's header is
    (title lines above it, headers spread over several rows), missing-value markers

What it only proposes (written as comments, for a person to accept):
  - columns to keep as text (IDs and codes that look numeric)
  - cleaning steps, e.g. removing footer rows or duplicates; a person must write the reason
  - validation rules suggested by the current data; keep only those that must always hold

Nothing is cleaned or judged automatically: init proposes, the person decides.

  detect.py   what kind of file, and how it is laid out
  suggest.py  profile once, then propose text columns, cleaning steps and rules
  render.py   the proposals as a YAML config a person can read and edit
"""

from dqp.init.detect import InitError, detect_csv, detect_excel, detect_header_rows, detect_type
from dqp.init.render import build_config, write_config
from dqp.init.suggest import Analysis, Suggestion, analyse, profile_source, suggest

__all__ = ["Analysis", "InitError", "Suggestion", "analyse", "build_config", "detect_csv", "detect_excel",
           "detect_header_rows", "detect_type", "profile_source", "suggest", "write_config"]
