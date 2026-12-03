"""What kind of file it is and how it is laid out: CSV delimiter, encoding, header and
lines to skip; Excel header rows per sheet. Only looks, never changes anything."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import pandas as pd

from dqp.profiling.profiler import DATE_FORMATS

SCAN_ROWS = 60


PLACEHOLDERS = ("…", "..", "...", "-", "--", "n/a", "N/A", "NA", "#N/A", "null", "NULL", "?", "None", "NaN", "nan")
CLEAR_NA = {"n/a", "N/A", "#N/A", "null", "NULL", "NaN", "nan"}     # mean "missing" in any column


BUILTIN_NA = {"…", "..", "n/a", "N/A", "#N/A"}


ID_NAME = re.compile(r"(^|[\s_])(id|code|invoice|number|nr|no|zip|postcode|sku|iban|account|ean)($|[\s_])",
                     re.IGNORECASE)


_DATE_RES = [re.compile(p) for p in DATE_FORMATS.values()]


class InitError(ValueError):
    pass


def detect_type(path: Path) -> str:
    head = path.read_bytes()[:8]
    if head.startswith(b"PK"):                         # xlsx / xlsm are zip files
        return "excel"
    if head.startswith(b"\xd0\xcf\x11\xe0"):           # legacy .xls (OLE2)
        return "excel"
    return "csv"


def _encoding(path: Path) -> str:
    raw = path.read_bytes()[: 2 << 20]
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    try:
        raw.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError as exc:
        # a multi-byte character cut at the 2 MB boundary is still utf-8
        if exc.start >= len(raw) - 3:
            return "utf-8"
        return "latin-1"


DELIMITERS = (",", ";", "\t", "|")


def detect_csv(path: Path) -> dict:
    """Delimiter: the candidate that appears the same number of times on most lines.
    Lines above the first such line are title lines to skip. A footer line with a
    different number of fields does not change the outcome."""
    enc = _encoding(path)
    with open(path, encoding=enc, errors="replace", newline="") as f:
        physical = [ln.rstrip("\r\n") for _, ln in zip(range(400), f, strict=False)]   # at most 400 lines
    lines, open_record = [], None
    for ln in physical:                       # a quoted cell may hold a line break: one record, many lines
        if open_record is not None:
            open_record += "\n" + ln
        elif ln.strip():
            open_record = ln
        else:
            continue
        if open_record.count('"') % 2 == 0:
            lines.append(open_record)
            open_record = None
    if open_record is not None:
        lines.append(open_record)
    lines = lines[:200]
    if not lines:
        raise InitError(f"{path}: the file is empty")
    best = None
    for d in DELIMITERS:
        counts = [_count_outside_quotes(ln, d) for ln in lines]
        common = max(set(counts), key=counts.count)
        if common == 0:
            continue
        share = counts.count(common) / len(counts)
        key = (share, common)
        if best is None or key > best[0]:
            best = (key, d, counts, common)
    if best is None:
        if any("\x00" in ln for ln in lines):
            raise InitError(f"{path}: this looks like a binary file, not a CSV file")
        # no delimiter anywhere: a file with a single column (a list of values)
        first = _split(lines[0], ",")
        header = sum(_kind(v) == "text" for v in first) >= 0.5 * len(first)
        return {"delimiter": ",", "header": header, "encoding": enc}
    _, delim, counts, common = best
    skip_records = next(i for i, c in enumerate(counts) if c == common)
    skip = sum(ln.count("\n") + 1 for ln in lines[:skip_records])      # records -> physical lines
    first = _split(lines[skip], delim)
    header = sum(_kind(v) == "text" for v in first) >= 0.5 * len(first)
    settings = {"delimiter": delim, "header": header, "encoding": enc}
    notes = []
    if skip:
        settings["skip_rows"] = skip
        above = _split(lines[skip_records - 1], delim)
        if (not header and common + 1 > len(above) >= (common + 1) / 2
                and sum(_kind(v) == "text" for v in above) == len(above)):
            notes.append(f"line {skip} looks like the column names ({', '.join(a.strip() for a in above)}) but names "
                         f"{len(above)} of the {common + 1} columns, so the file itself is inconsistent: read without "
                         f"it, as column0 to column{common}. Check which column has no name, then give them names "
                         f"with a rename step")
        else:
            notes.append(f"skipped {skip} line(s) above the table, e.g. {lines[0][:60]!r}")
    rows = [_split(ln, delim) for ln in lines[skip + (1 if header else 0):] if ln.strip()]
    names = first if header else [f"column {i + 1}" for i in range(len(first))]
    markers, also = csv_markers(names, rows)
    if markers:
        settings["na_values"] = markers
        notes += [f"missing-value marker(s) {markers}: read as empty"] + [
            f"column {c!r} is text and holds {m!r}, which will also become empty there" for c, m in also]
    if notes:
        settings["_notes"] = notes
    return settings


def csv_markers(names: list[str], rows: list[list[str]]) -> tuple[list[str], list[tuple[str, str]]]:
    """Markers that stand for a missing value: any of PLACEHOLDERS in a column whose other
    values are numbers or dates (there one marker turns the column into text), and the
    unambiguous ones (N/A, NULL ...) in any column. Also: text columns where a chosen marker
    occurs, because na_values applies to the whole file and those cells become empty too."""
    found, text_hits = set(), []
    columns = []
    for j, name in enumerate(names):
        vals = [r[j].strip() for r in rows if j < len(r)]
        hits = {v for v in vals if v in PLACEHOLDERS}
        rest = [_kind(v) for v in vals if v and v not in PLACEHOLDERS]
        typed = bool(rest) and sum(k in ("num", "date") for k in rest) >= 0.8 * len(rest)
        found |= hits if typed else hits & CLEAR_NA
        columns.append((name, hits, typed))
    for name, hits, typed in columns:
        if not typed:
            text_hits += [(name, m) for m in sorted(hits & found - CLEAR_NA)]
    return sorted(found), text_hits


def _count_outside_quotes(line: str, d: str) -> int:
    n, quoted = 0, False
    for ch in line:
        if ch == '"':
            quoted = not quoted
        elif ch == d and not quoted:
            n += 1
    return n


def _split(line: str, d: str) -> list[str]:
    import csv
    return next(csv.reader([line], delimiter=d))


def _kind(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "empty"
    if isinstance(v, (dt.date, dt.datetime, pd.Timestamp)):
        return "date"
    if isinstance(v, bool):
        return "text"
    if isinstance(v, (int, float)):
        return "num"
    s = str(v).strip()
    if not s:
        return "empty"
    if any(r.fullmatch(s) for r in _DATE_RES):
        return "date"
    try:
        float(s.replace(",", ""))
        return "num"
    except ValueError:
        return "text"


def detect_header_rows(grid: pd.DataFrame) -> tuple[list[int] | None, str]:
    """Find the header row(s) above the first block of data rows.

    A data row has at least half the table's width filled, mostly with numbers or dates,
    and the next rows look the same. The block is then extended upward over sparse rows
    that are still mostly numbers or dates. The header is the nearest non-empty row above it,
    mostly text; rows above that are added while they are text over several columns
    (group labels of a multi-row header). Single-cell rows are titles and stop the search."""
    kinds = [[_kind(v) for v in row] for row in grid.itertuples(index=False)]
    lengths = [[len(str(v).strip()) for v, k in zip(row, kr, strict=True) if k != "empty"]
               for row, kr in zip(grid.itertuples(index=False), kinds, strict=True)]
    filled = [sum(k != "empty" for k in r) for r in kinds]
    width = max(filled, default=0)
    if width == 0:
        return None, "empty sheet"

    def typed_share(i):
        return sum(k in ("num", "date") for k in kinds[i]) / max(filled[i], 1)

    def text_share(i):
        return sum(k == "text" for k in kinds[i]) / max(filled[i], 1)

    def data_like(i):
        return filled[i] >= max(2, 0.5 * width) and typed_share(i) >= 0.5

    n = len(kinds)
    # two data rows in a row start the block: a small table (two regions and a totals row
    # of formulas) is still a table
    start = next((i for i in range(n) if data_like(i)
                  and ((i + 1 < n and data_like(i + 1))
                       or sum(data_like(j) for j in range(i + 1, min(i + 4, n))) >= min(2, n - i - 1))), None)
    if start is None:
        return _text_table(filled, width, lengths)
    # the first data rows of a series are often sparse (a level but no return yet):
    # walk up over rows that are mostly numbers or dates, however few cells they fill
    while start > 0 and (filled[start - 1] == 0 or typed_share(start - 1) >= 0.5):
        if filled[start - 1] == 0 and (start - 2 < 0 or typed_share(start - 2) < 0.5 or filled[start - 2] == 0):
            break                       # a blank line between header and data: stop at the data
        start -= 1
    while filled[start] == 0:
        start += 1
    h = start - 1
    while h >= 0 and filled[h] == 0:
        h -= 1
    if h < 0 or filled[h] < 2 or text_share(h) < 0.5:
        return [max(start - 1, 0)] if start > 0 else [0], "no clear header row; check the column names"
    rows = [h]
    k = h - 1

    def group_label(i):
        # text over the data columns; a single cell counts only if it is not in the first
        # column (a title sits in the first column, a group label above the data)
        first_col = next((j for j, x in enumerate(kinds[i]) if x != "empty"), 0)
        return (text_share(i) >= 0.8 and filled[i] <= filled[rows[0]]
                and (filled[i] >= 2 or (filled[i] == 1 and first_col > 0)))
    while k >= 0 and filled[k] > 0 and group_label(k):
        rows.insert(0, k)
        k -= 1
    note = f"header on row {rows[0] + 1}" if len(rows) == 1 else \
        f"header spread over rows {rows[0] + 1}-{rows[-1] + 1}"
    if rows[0] > 0:
        note += f", {rows[0]} line(s) above it skipped"
    return rows, note


def _text_table(filled: list[int], width: int, lengths: list[list[int]]) -> tuple[list[int] | None, str]:
    """Fallback for tables that are mostly text (customer lists, deal stages, owners):
    the header is the first row of at least 2 filled cells that is followed by rows
    filled about as wide. Notes are not a table: one or two cells per line, or long
    sentences rather than short labels, IDs and names."""
    import statistics
    full = max(2, int(0.6 * width + 0.5))
    n = len(filled)

    def short(i):
        return bool(lengths[i]) and statistics.median(lengths[i]) <= 40
    for r in range(n):
        if filled[r] < full or not short(r):
            continue
        below = [filled[j] >= full and short(j) for j in range(r + 1, min(r + 4, n))]
        if len(below) >= 2 and sum(below) >= 2:
            note = f"text table, header assumed on row {r + 1}"
            return [r], note + (f", {r} line(s) above it skipped" if r else "")
    return None, "no block of numeric or dated rows and no text table: looks like notes"


def detect_excel(path: Path) -> tuple[list[dict], list[str]]:
    from dqp.connectors.excel_file import sheet_visibility

    book = pd.ExcelFile(path, engine=_engine())
    specs, notes = [], []
    visibility = sheet_visibility(path)
    for sheet in book.sheet_names:
        grid = pd.read_excel(book, sheet_name=sheet, header=None, nrows=SCAN_ROWS, dtype=object)
        rows, why = detect_header_rows(grid)
        if rows is None:
            notes.append(f"sheet {sheet!r} left out: {why}")
            continue
        body = grid.iloc[rows[-1] + 1:]
        markers = sorted({str(v).strip() for v in body.to_numpy().ravel()
                          if isinstance(v, str) and v.strip() in PLACEHOLDERS} - BUILTIN_NA)
        hidden = visibility.get(sheet, "visible") != "visible"
        specs.append({"sheet": sheet, "header_rows": rows if len(rows) > 1 else rows[0],
                      "na_values": markers, "note": why, "hidden": hidden})
        if hidden:
            notes.append(f"sheet {sheet!r} is {visibility[sheet]} in the workbook: left out. Hidden sheets often hold "
                         f"lookups or old versions; to include it, add it under sheets")
        else:
            notes.append(f"sheet {sheet!r}: {why}" + (f"; missing-value marker(s) {markers}" if markers else ""))
    if specs and all(s["hidden"] for s in specs):         # only hidden sheets hold tables: use them, said
        for s in specs:
            s["hidden"] = False
        notes.append("every sheet with a table is hidden: they are read all the same")
    if not specs:
        raise InitError(f"{path}: no sheet looks like a table ({'; '.join(notes)})")
    return specs, notes


def _engine():
    try:
        import python_calamine  # noqa: F401
        return "calamine"
    except ImportError:
        return None
