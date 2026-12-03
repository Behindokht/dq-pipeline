"""Layer 4: traceable cleaning, raw -> staging.

For every raw table the pipeline builds a staging table:

  raw_<t>       all text, exactly as loaded                (never changed)
  stg_<t>       typed, cleaned by the steps in the config  (+ _row lineage column)
  rejected_<t>  every row removed by a step, as it was in the raw table,
                with the step number, action and reason

Rules this module follows:
  - Every change is a logged step with a reason, row counts before and after,
    the number of values changed, and examples. The log is written to
    cleaning.json and _dqp_cleaning_log.
  - Rows are never deleted silently: removed rows move to rejected_<t>.
  - Values that could not be read as their column's type become NULL in
    staging. That is not hidden either: the automatic last step 'type_cast'
    counts them per column, with the original value and row number.
  - _row is the row number in the source table, so any staging row can be
    traced back to its line in the original file.
  - Gaps are not filled unless a fill_forward step says so, with a reason,
    and then a <column>_filled flag marks every filled value.
  - A cleaning step that cannot run (unknown column, bad SQL) stops the run:
    half-cleaned data must not move on to the mart and the summary.
"""

from __future__ import annotations

import re
import unicodedata

import duckdb

from dqp.config import CleaningStep
from dqp.sql import ident, text

ROW = "_row"


class CleaningError(ValueError):
    pass


def short_name(raw_table: str) -> str:
    return raw_table.removeprefix("raw_")


def snake(name: str) -> str:
    """lower_snake_case that keeps the letters and digits of any script (Persian, Greek,
    Chinese, accents); everything else becomes one underscore."""
    s = "".join(ch if unicodedata.category(ch)[0] in "LNM" else "_" for ch in unicodedata.normalize("NFC", name))
    s = re.sub(r"_+", "_", s.strip("_")).lower()
    if not s:
        s = "column"
    if s[0].isdigit():
        s = "c_" + s
    return s


def snake_map(columns: list[str]) -> dict[str, str]:
    """Old name -> tidy name for every column, with no two columns ending up the same.
    A column that is already tidy keeps its name; a column that would clash gets _2, _3 ...
    in file order. Used by both `init` (to predict) and the cleaning step (to do it)."""
    out = {c: c for c in columns if snake(c) == c}
    used = set(out.values())
    for c in columns:
        if c in out:
            continue
        base = new = snake(c)
        k = 2
        while new in used:
            new, k = f"{base}_{k}", k + 1
        used.add(new)
        out[c] = new
    return {c: out[c] for c in columns}


def _columns(con, table: str) -> dict[str, str]:
    """Column name -> type, without the lineage column."""
    return {r[0]: r[1] for r in con.execute(f"DESCRIBE {ident(table)}").fetchall() if r[0] != ROW}


def _count(con, table: str) -> int:
    return con.execute(f"SELECT COUNT(*) FROM {ident(table)}").fetchall()[0][0]


def _short(value, width: int = 60):
    if isinstance(value, str) and len(value) > width:
        return value[: width - 3] + "..."
    return value


def build_staging(con: duckdb.DuckDBPyConnection, raw_table: str, typed_view: str,
                  steps: list[CleaningStep], max_examples: int = 3) -> dict:
    t = short_name(raw_table)
    stg, rej = f"stg_{t}", f"rejected_{t}"
    log: list[dict] = []

    con.execute(f"CREATE OR REPLACE TABLE {ident(stg)} AS SELECT * FROM {ident(typed_view)} ORDER BY {ROW}")
    con.execute(f"""CREATE OR REPLACE TABLE {ident(rej)} AS
        SELECT NULL::INTEGER AS _step, NULL::VARCHAR AS _action, NULL::VARCHAR AS _reason,
               rowid + 1 AS {ROW}, * FROM {ident(raw_table)} LIMIT 0""")

    raw_cols = list(_columns(con, raw_table))
    lineage: dict[str, str | None] = {c: c for c in raw_cols}   # staging column -> raw column
    set_to_null: dict[str, set[str]] = {}                       # values a replace step nulled on purpose

    types = _columns(con, stg)
    typed = {k: sum(v == k for v in types.values()) for k in ("DOUBLE", "DATE", "BOOLEAN", "VARCHAR")}
    log.append(_entry(stg, 0, "load_typed", "cast each column to the type profiling inferred",
                      rows_before=_count(con, raw_table), rows_after=_count(con, stg),
                      details=f"{typed['DOUBLE']} numeric, {typed['DATE']} date, {typed['BOOLEAN']} boolean, "
                              f"{typed['VARCHAR']} text column(s)"))

    for i, step in enumerate(steps, start=1):
        before = _count(con, stg)
        try:
            entry = _apply(con, stg, rej, raw_table, step, i, lineage, set_to_null, max_examples)
        except duckdb.Error as exc:
            raise CleaningError(f"{stg}, cleaning step {i} ({step.kind}): {str(exc).splitlines()[0]}") from None
        entry.update(table=stg, step=i, action=step.kind, rows_before=before, rows_after=_count(con, stg))
        entry["rows_removed"] = before - entry["rows_after"]
        log.append(entry)

    losses = _cast_losses(con, stg, raw_table, lineage, set_to_null, max_examples)
    if losses:
        total = sum(v["count"] for v in losses.values())
        n = _count(con, stg)
        log.append(_entry(stg, len(steps) + 1, "type_cast",
                          f"values that could not be read as their column's type are NULL in {stg}; "
                          f"the original text is kept in {raw_table}",
                          rows_before=n, rows_after=n, values_changed=total, columns=list(losses),
                          details="; ".join(f"{c}: {v['count']} not {v['type']}" for c, v in losses.items()),
                          examples=[e for v in losses.values() for e in v["examples"]][:max_examples]))

    return {"raw_table": raw_table, "staging_table": stg, "rejected_table": rej,
            "rows_raw": _count(con, raw_table), "rows_staging": _count(con, stg), "rows_rejected": _count(con, rej),
            "lineage": lineage, "cast_losses": losses, "log": log}


def _entry(table, step, action, reason, rows_before=None, rows_after=None, values_changed=0,
           columns=None, details="", examples=None) -> dict:
    return {"table": table, "step": step, "action": action, "reason": " ".join(str(reason).split()),
            "rows_before": rows_before, "rows_after": rows_after,
            "rows_removed": (rows_before - rows_after) if rows_before is not None else 0,
            "values_changed": values_changed, "columns": columns or [], "details": details,
            "examples": examples or []}


def _require(con, stg: str, cols: list[str]) -> None:
    have = _columns(con, stg)
    missing = [c for c in cols if c not in have]
    if missing:
        raise CleaningError(f"{stg}: unknown column(s) {missing}; columns are {list(have)}")


def _reject(con, stg, rej, raw_table, ids_sql: str, step: int, action: str, reason: str, max_examples: int) -> list:
    """Move the rows whose _row is returned by ids_sql from staging to rejected (as raw text)."""
    con.execute(f"CREATE OR REPLACE TEMP TABLE _ids AS {ids_sql}")
    con.execute(f"""INSERT INTO {ident(rej)} SELECT ?, ?, ?, r.rowid + 1, r.* FROM {ident(raw_table)} r
                    WHERE r.rowid + 1 IN (SELECT {ROW} FROM _ids)""", [step, action, " ".join(reason.split())])
    con.execute(f"DELETE FROM {ident(stg)} WHERE {ROW} IN (SELECT {ROW} FROM _ids)")
    con.execute("DROP TABLE _ids")
    cur = con.execute(f"SELECT * EXCLUDE (_step, _action, _reason) FROM {ident(rej)} WHERE _step = ? "
                      f"ORDER BY {ROW} LIMIT {max_examples}", [step])
    names = [d[0] for d in cur.description]
    # show the row number plus the first few non-empty raw values: enough to recognise the row
    examples = []
    for r in cur.fetchall():
        rec = dict(zip(names, r, strict=True))
        shown = {ROW: rec.pop(ROW)}
        for k, v in rec.items():
            if v is not None and len(shown) < 4:
                shown[k] = _short(v)
        examples.append(shown)
    return examples


def _apply(con, stg, rej, raw_table, step: CleaningStep, i: int, lineage: dict, set_to_null: dict,
           max_examples: int) -> dict:
    kind = step.kind

    if kind == "rename":
        _require(con, stg, list(step.rename))
        for old, new in step.rename.items():
            con.execute(f"ALTER TABLE {ident(stg)} RENAME COLUMN {ident(old)} TO {ident(new)}")
            lineage[new] = lineage.pop(old)
        return _entry(stg, i, kind, "column names", columns=list(step.rename.values()),
                      details=", ".join(f"{o} -> {n}" for o, n in step.rename.items()))

    if kind == "snake_case":
        current = list(_columns(con, stg))
        mapping = {c: n for c, n in snake_map(current).items() if n != c}
        clashes = [(c, n) for c, n in mapping.items() if n != snake(c)]
        for k, old in enumerate(mapping):          # two steps, so that swapped names cannot collide
            con.execute(f"ALTER TABLE {ident(stg)} RENAME COLUMN {ident(old)} TO {ident('__dqp_tmp_' + str(k))}")
        for k, (old, new) in enumerate(mapping.items()):
            con.execute(f"ALTER TABLE {ident(stg)} RENAME COLUMN {ident('__dqp_tmp_' + str(k))} TO {ident(new)}")
            lineage[new] = lineage.pop(old)
        shown = list(mapping.items())[:6]
        return _entry(stg, i, kind, "consistent lower_snake_case column names, easy to use in SQL",
                      columns=list(mapping.values()),
                      details=f"{len(mapping)} column(s) renamed" + (": " + ", ".join(f"{o!r} -> {n}" for o, n in shown)
                                                                     + (" ..." if len(mapping) > 6 else "") if mapping else "")
                      + ("; same name after tidying, so numbered: " + ", ".join(f"{o!r} -> {n}" for o, n in clashes) if clashes else ""))

    if kind == "trim_whitespace":
        changed, cols = 0, []
        for c, typ in _columns(con, stg).items():
            if typ != "VARCHAR":
                continue
            n = con.execute(f"UPDATE {ident(stg)} SET {ident(c)} = trim({ident(c)}) WHERE {ident(c)} <> trim({ident(c)})").fetchall()[0][0]
            if n:
                changed += n
                cols.append(c)
        return _entry(stg, i, kind, "leading/trailing spaces are formatting, not data",
                      values_changed=changed, columns=cols, details=f"{changed} value(s) trimmed in {len(cols)} column(s)")

    if kind == "drop_rows":
        d = step.drop_rows
        examples = _reject(con, stg, rej, raw_table, f"SELECT {ROW} FROM {ident(stg)} WHERE {d.where}",
                           i, kind, d.reason, max_examples)
        return _entry(stg, i, kind, d.reason, details=f"rows where {d.where}", examples=examples)

    if kind == "drop_duplicates":
        d = step.drop_duplicates
        cols = d.columns or list(_columns(con, stg))
        _require(con, stg, cols)
        part = ", ".join(ident(c) for c in cols)
        ids = (f"SELECT {ROW} FROM (SELECT {ROW}, row_number() OVER (PARTITION BY {part} ORDER BY {ROW}) AS rn "
               f"FROM {ident(stg)}) WHERE rn > 1")
        examples = _reject(con, stg, rej, raw_table, ids, i, kind, d.reason, max_examples)
        return _entry(stg, i, kind, d.reason, columns=d.columns or [],
                      details=("duplicates on " + ", ".join(cols) if d.columns else "exact duplicates")
                              + "; the first occurrence is kept", examples=examples)

    if kind == "replace":
        r = step.replace
        _require(con, stg, [r.column])
        typ = _columns(con, stg)[r.column]
        changed, examples = 0, []
        for old, new in r.values.items():
            match = f"{ident(r.column)} = ?" if typ == "VARCHAR" else f"{ident(r.column)} = TRY_CAST(? AS {typ})"
            rows = [x[0] for x in con.execute(f"SELECT {ROW} FROM {ident(stg)} WHERE {match} ORDER BY {ROW}", [old]).fetchall()]
            if rows:
                con.execute(f"UPDATE {ident(stg)} SET {ident(r.column)} = ? WHERE {match}", [new, old])
                changed += len(rows)
                examples += [{ROW: x, "from": old, "to": new} for x in rows[:max_examples]]
            if new is None:
                set_to_null.setdefault(r.column, set()).add(str(old))
        return _entry(stg, i, kind, r.reason, values_changed=changed, columns=[r.column],
                      details=f"{changed} value(s) replaced in {r.column}", examples=examples[:max_examples])

    if kind == "drop_columns":
        d = step.drop_columns
        _require(con, stg, d.columns)
        for c in d.columns:
            con.execute(f"ALTER TABLE {ident(stg)} DROP COLUMN {ident(c)}")
            lineage.pop(c, None)
        return _entry(stg, i, kind, d.reason, columns=d.columns, details=f"dropped {', '.join(d.columns)}")

    if kind == "fill_forward":
        f = step.fill_forward
        _require(con, stg, [f.column, f.order_by])
        flag = f"{f.column}_filled"
        c, o = ident(f.column), ident(f.order_by)
        limit = f"AND k <= {f.limit}" if f.limit else ""
        con.execute(f"ALTER TABLE {ident(stg)} ADD COLUMN {ident(flag)} BOOLEAN DEFAULT FALSE")
        con.execute(f"""CREATE OR REPLACE TEMP TABLE _fill AS
            WITH g AS (SELECT {ROW}, {c} AS v, {o} AS o, COUNT({c}) OVER (ORDER BY {o}, {ROW}) AS grp FROM {ident(stg)}),
                 h AS (SELECT {ROW}, v, grp, FIRST_VALUE(v) OVER (PARTITION BY grp ORDER BY o, {ROW}) AS fill,
                              ROW_NUMBER() OVER (PARTITION BY grp ORDER BY o, {ROW}) - 1 AS k FROM g)
            SELECT {ROW}, fill FROM h WHERE v IS NULL AND grp > 0 {limit}""")
        n = _count(con, "_fill")
        examples = [{ROW: r, "filled_with": v} for r, v in
                    con.execute(f"SELECT {ROW}, fill FROM _fill ORDER BY {ROW} LIMIT {max_examples}").fetchall()]
        con.execute(f"UPDATE {ident(stg)} SET {c} = _fill.fill, {ident(flag)} = TRUE FROM _fill WHERE {ident(stg)}.{ROW} = _fill.{ROW}")
        con.execute("DROP TABLE _fill")
        lineage[flag] = None
        return _entry(stg, i, kind, f.reason, values_changed=n, columns=[f.column, flag],
                      details=f"{n} missing value(s) in {f.column} filled from the previous value"
                              + (f" (at most {f.limit} in a row)" if f.limit else "") + f"; marked in {flag}",
                      examples=examples)

    if kind == "parse_numbers":
        pn = step.parse_numbers
        _require(con, stg, pn.columns)
        _number_function(con)
        types, read, unreadable, examples, notes = _columns(con, stg), 0, 0, [], []
        for c in pn.columns:
            # text still in staging: read it there (earlier steps count); a column typing already
            # made numeric lost its formatted values, so read those from the raw table
            raw_c = lineage.get(c)
            if types[c] != "VARCHAR" and raw_c is None:
                raise CleaningError(f"{c} is not text and has no source column to read the written values from")
            src = f"s.{ident(c)}" if types[c] == "VARCHAR" else f"r.{ident(raw_c)}"
            con.execute(f"""CREATE OR REPLACE TABLE {ident(stg)} AS
                SELECT s.* REPLACE (__dqp_number({src}::VARCHAR, {text(pn.decimal)}) AS {ident(c)})
                FROM {ident(stg)} s JOIN {ident(raw_table)} r ON r.rowid + 1 = s.{ROW} ORDER BY s.{ROW}""")
            n_read, n_bad = con.execute(f"""SELECT COUNT(s.{ident(c)}),
                COUNT(*) FILTER (WHERE s.{ident(c)} IS NULL AND trim(r.{ident(raw_c)}) <> '')
                FROM {ident(stg)} s JOIN {ident(raw_table)} r ON r.rowid + 1 = s.{ROW}""").fetchall()[0]
            read, unreadable = read + n_read, unreadable + n_bad
            examples += [{ROW: r_, "column": c, "written": v, "number": x} for r_, v, x in con.execute(
                f"""SELECT s.{ROW}, r.{ident(raw_c)}, s.{ident(c)} FROM {ident(stg)} s
                    JOIN {ident(raw_table)} r ON r.rowid + 1 = s.{ROW}
                    WHERE s.{ident(c)} IS NOT NULL AND trim(r.{ident(raw_c)}) <> CAST(s.{ident(c)} AS VARCHAR)
                    ORDER BY s.{ROW} LIMIT {max_examples}""").fetchall()]
            if con.execute(f"SELECT COUNT(*) FROM {ident(raw_table)} WHERE strpos({ident(raw_c)}, '%') > 0"
                           ).fetchall()[0][0]:
                notes.append(f"{c}: % removed, 12% is read as 12, not 0.12")
        return _entry(stg, i, kind, pn.reason, values_changed=read, columns=pn.columns,
                      details=f"{read} value(s) read as numbers, decimal mark {pn.decimal!r}"
                              + (f"; {unreadable} could not be read and are empty (see type_cast)" if unreadable else "")
                              + ("; " + "; ".join(notes) if notes else ""),
                      examples=examples[:max_examples])

    raise CleaningError(f"unknown cleaning step {kind!r}")   # unreachable: config validation prevents it


def _number_function(con) -> None:
    """parse_number as a DuckDB function: the same reader dqp init used to propose the step."""
    from dqp.cleaning.numbers import parse_number
    try:
        con.create_function("__dqp_number", parse_number, ["VARCHAR", "VARCHAR"], "DOUBLE",
                            null_handling="special", side_effects=False)
    except duckdb.Error as exc:            # already there on this connection
        if "already" not in str(exc):
            raise


def _cast_losses(con, stg, raw_table, lineage, set_to_null, max_examples) -> dict:
    out = {}
    for c, typ in _columns(con, stg).items():
        rc = lineage.get(c)
        if rc is None or typ == "VARCHAR":
            continue
        excluded = set_to_null.get(c, set())
        # nulled on purpose by a replace step: the same text, or the same value once typed ('-01' is -1)
        texts = ", ".join("'" + v.replace("'", "''") + "'" for v in excluded)
        typed = ", ".join(f"TRY_CAST('{v.replace(chr(39), chr(39) * 2)}' AS {typ})" for v in excluded)
        raw_v = f"trim(r.{ident(rc)})"
        excl = (f"AND NOT ({raw_v} IN ({texts}) OR COALESCE(TRY_CAST({raw_v} AS {typ}) IN ({typed}), FALSE))"
                if excluded else "")
        where = (f"FROM {ident(stg)} s JOIN {ident(raw_table)} r ON r.rowid + 1 = s.{ROW} "
                 f"WHERE s.{ident(c)} IS NULL AND r.{ident(rc)} IS NOT NULL AND trim(r.{ident(rc)}) <> '' {excl}")
        n = con.execute(f"SELECT COUNT(*) {where}").fetchall()[0][0]
        if n:
            ex = con.execute(f"SELECT s.{ROW}, r.{ident(rc)} {where} ORDER BY s.{ROW} LIMIT {max_examples}").fetchall()
            out[c] = {"count": n, "type": {"DOUBLE": "numeric", "DATE": "a date", "BOOLEAN": "boolean"}.get(typ, typ),
                      "examples": [{ROW: r, "column": c, "raw value": _short(v)} for r, v in ex]}
    return out


def build_mart(con: duckdb.DuckDBPyConnection, name: str, sql: str) -> str:
    """Materialise a mart. Keeps _row if the query selects it (lineage to the
    source file); otherwise numbers the rows."""
    table = f"mart_{name}"
    try:
        cols = [r[0] for r in con.execute(f"DESCRIBE ({sql})").fetchall()]
        if ROW in cols:
            con.execute(f"CREATE OR REPLACE TABLE {ident(table)} AS {sql}")
        else:
            con.execute(f"CREATE OR REPLACE TABLE {ident(table)} AS SELECT row_number() OVER () AS {ROW}, * FROM ({sql})")
    except duckdb.Error as exc:
        raise CleaningError(f"mart {name!r} could not be built: {str(exc).splitlines()[0]}") from None
    return table
