"""Export the cleaned data of a finished run.

    dqp export outputs/my_sales                     CSV, every staging table and mart
    dqp export outputs/my_sales --format xlsx       one workbook, a sheet per table
    dqp export outputs/my_sales --format parquet --tables marts

Writes to outputs/<dataset>/export/ (or --out) plus export_manifest.json, which
records the run, its validation result and the rows of every file.

Data that failed validation after cleaning is not exported unless --allow-failed
is given: the same rule as the summary, failed data does not move on silently.
The _row column (line number in the source file) is dropped unless
--keep-row-numbers is given.

Text that starts like a formula (= + - @) is a risk when the file is opened in a
spreadsheet program. The Excel export writes every text value as text, so it can never
run as a formula. CSV keeps the values as they are and counts such cells in the
manifest; --escape-formulas puts a ' in front of them (the usual defence: Excel hides
the ' but the value in the file changes, so it is only done on request).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from dqp import hosted
from dqp.sql import ident

FORMATS = ("csv", "xlsx", "parquet")
EXCEL_MAX_ROWS = 1_048_575          # Excel's limit minus the header row
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")      # what spreadsheet programs may read as a formula
FORMULA_SQL = r"^[=+\-@\t\r]"
RESERVED_SHEETS = {"history"}        # Excel refuses a sheet called History


class ExportError(ValueError):
    pass


def _tables(con, which: str, include_rejected: bool) -> list[str]:
    names = [r[0] for r in con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_type = 'BASE TABLE' ORDER BY table_name"
    ).fetchall()]
    prefixes = {"staging": ("stg_",), "marts": ("mart_",), "all": ("stg_", "mart_")}[which]
    if include_rejected:
        prefixes = prefixes + ("rejected_",)
    return [n for n in names if n.startswith(prefixes)]


def export_run(run_dir: str | Path, fmt: str = "csv", tables: str = "all", out: str | Path | None = None,
               allow_failed: bool = False, keep_row_numbers: bool = False,
               include_rejected: bool = False, escape_formulas: bool = False) -> dict:
    run_dir = Path(run_dir)
    log_file = run_dir / "run_log.json"
    if not log_file.exists():
        raise ExportError(f"{run_dir}: no finished run here (run_log.json missing); run `dqp run <config>` first")
    log = json.loads(log_file.read_text(encoding="utf-8"))
    if log.get("status") != "success":
        raise ExportError(f"{run_dir}: the last run did not finish ({log.get('error', 'unknown error')})")
    status = log["validation"]["status"]
    if status == "failed" and not allow_failed:
        raise ExportError(f"{run_dir}: validation after cleaning failed, so the data is not exported. "
                          f"Open report.html to see why, or pass --allow-failed to export it anyway")
    if fmt not in FORMATS:
        raise ExportError(f"unknown format {fmt!r}; use one of {FORMATS}")

    db = run_dir / f"{log['dataset']}.duckdb"
    out = Path(out) if out else run_dir / "export"
    out.mkdir(parents=True, exist_ok=True)
    con = hosted.connect(db, read_only=True)
    try:
        names = _tables(con, tables, include_rejected)
        if not names:
            raise ExportError(f"{run_dir}: no {tables} tables to export")
        files = []
        if fmt == "xlsx":
            files = _to_excel(con, names, out / f"{log['dataset']}.xlsx", keep_row_numbers)
        else:
            for t in names:
                cols = _columns(con, t, keep_row_numbers, escape=escape_formulas and fmt == "csv")
                target = out / f"{t}.{fmt}"
                opts = "(HEADER, DELIMITER ',')" if fmt == "csv" else "(FORMAT PARQUET)"
                con.execute(f"COPY (SELECT {cols} FROM {ident(t)}) TO '{_sql_path(target)}' {opts}")
                rows = con.execute(f"SELECT COUNT(*) FROM {ident(t)}").fetchall()[0][0]
                files.append({"table": t, "file": target.name, "rows": rows,
                              "cells_like_formulas": _formula_cells(con, t, keep_row_numbers)})
    finally:
        con.close()

    manifest = {"dataset": log["dataset"], "run_id": log["run_id"], "run_started_at": log["started_at"],
                "validation_after_cleaning": status, "exported_despite_failure": status == "failed",
                "format": fmt, "row_numbers_kept": keep_row_numbers,
                "formulas_escaped": bool(escape_formulas and fmt == "csv"), "files": files}
    (out / "export_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    manifest["out"] = str(out)
    return manifest


def _described(con, table: str, keep_row_numbers: bool) -> list[tuple[str, str]]:
    cols = [(r[0], r[1]) for r in con.execute(f"DESCRIBE {ident(table)}").fetchall()]
    return [(c, t) for c, t in cols if keep_row_numbers or c != "_row"]


EXACT_ONLY_AS_TEXT = ("HUGEINT", "UHUGEINT")     # more digits than a spreadsheet (or pandas) keeps


def frame_columns(con, table: str, keep_row_numbers: bool = True) -> str:
    """SELECT list for a table going into pandas (Excel, the GUI): HUGEINT columns, numbers
    with more than 15 digits, go as text, because pandas and Excel would round them."""
    return _columns(con, table, keep_row_numbers, as_text=EXACT_ONLY_AS_TEXT)


def _columns(con, table: str, keep_row_numbers: bool, escape: bool = False, as_text: tuple = ()) -> str:
    out = []
    for c, t in _described(con, table, keep_row_numbers):
        if t in as_text:
            out.append(f"CAST({ident(c)} AS VARCHAR) AS {ident(c)}")
        elif escape and t == "VARCHAR":
            out.append(f"CASE WHEN regexp_matches({ident(c)}, '{FORMULA_SQL}') "
                       f"THEN chr(39) || {ident(c)} ELSE {ident(c)} END AS {ident(c)}")
        else:
            out.append(ident(c))
    return ", ".join(out)


def _formula_cells(con, table: str, keep_row_numbers: bool) -> int:
    """How many text cells start with = + - @ (or a tab or carriage return)."""
    text = [c for c, t in _described(con, table, keep_row_numbers) if t == "VARCHAR"]
    if not text:
        return 0
    sums = " + ".join(f"COUNT(*) FILTER (WHERE regexp_matches({ident(c)}, '{FORMULA_SQL}'))" for c in text)
    return int(con.execute(f"SELECT {sums} FROM {ident(table)}").fetchall()[0][0])


def _sheet_names(tables: list[str]) -> list[str]:
    """Excel sheet names: at most 31 characters, none of []:*?/\\, not starting or ending
    with ', unique regardless of case, and not History."""
    used, out = set(), []
    for t in tables:
        base = re.sub(r"[\[\]:*?/\\]", "_", t).strip("'")[:31] or "sheet"
        if base.lower() in RESERVED_SHEETS:
            base = base[:30] + "_"
        name, k = base, 2
        while name.lower() in used:
            suffix = f"_{k}"
            name, k = base[:31 - len(suffix)] + suffix, k + 1
        used.add(name.lower())
        out.append(name)
    return out


def _sql_path(p: Path) -> str:
    return str(p).replace("'", "''")


def _to_excel(con, names: list[str], target: Path, keep_row_numbers: bool) -> list[dict]:
    import pandas as pd

    files = []
    sizes = {t: con.execute(f"SELECT COUNT(*) FROM {ident(t)}").fetchall()[0][0] for t in names}
    too_big = [f"{t} ({n:,} rows)" for t, n in sizes.items() if n > EXCEL_MAX_ROWS]
    if too_big:
        raise ExportError(f"{', '.join(too_big)}: more rows than an Excel sheet can hold "
                          f"({EXCEL_MAX_ROWS:,} plus the header); export as csv or parquet instead")
    with pd.ExcelWriter(target, engine="openpyxl") as xw:
        for t, sheet in zip(names, _sheet_names(names), strict=True):
            df = con.execute(f"SELECT {frame_columns(con, t, keep_row_numbers)} FROM {ident(t)}").df()
            df.to_excel(xw, sheet_name=sheet, index=False)
            files.append({"table": t, "file": f"{target.name} [{sheet}]", "rows": len(df),
                          "cells_like_formulas": _text_as_text(xw.sheets[sheet], df)})
    return files


def _text_as_text(ws, df) -> int:
    """openpyxl stores any string that starts with = as a formula. Mark such cells as text
    again; the value itself is not changed. Returns how many text cells look like formulas."""
    from pandas.api.types import is_object_dtype, is_string_dtype

    risky = 0
    for j, col in enumerate(df.columns, start=1):
        if not (is_object_dtype(df[col]) or is_string_dtype(df[col])):     # pandas 2: object; 3: str
            continue
        for i, v in enumerate(df[col].tolist(), start=2):
            if isinstance(v, str) and v.startswith(FORMULA_START):
                risky += 1
                cell = ws.cell(row=i, column=j)
                if cell.data_type == "f":
                    cell.data_type = "s"
    return risky
