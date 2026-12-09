"""Layer 2: automatic profiling.

Profiling describes the data; it does not judge it (that is validation, layer 3).
It works directly on the raw all-text tables, so it sees the data exactly as it
arrived, before any cleaning.

For every column it works out:
  - what type the values look like (numeric, date, boolean, text), and which values
    do NOT fit that type: this is how a footer note at the bottom of a price column,
    or a number Excel turned into a 1900 date, gets caught
  - missing values, distinct values, stray whitespace
  - numeric: min / max / mean / quantiles and outliers (IQR rule)
  - dates: format, frequency (daily ... annual), coverage, duplicates and gaps

For every table: rows, columns, exact duplicate rows, empty and constant columns,
candidate key columns and the main date column.

Heavy counting is done in DuckDB SQL, so the same code works on large tables.
Every number lands in a nested dict whose path is its fact ID, e.g.
  tables.raw_artprice__data.columns.column_1.nonconforming
The AI layer (layer 5) is only allowed to quote numbers through these IDs.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise

import duckdb
import pandas as pd

from dqp.sql import ident

# Date formats recognised in text values. Order matters only for reporting.
MONTH_NAMES = (r"(jan(uary|uari)?|feb(ruary|ruari)?|mar(ch)?|maart|mrt|apr(il)?|may|mei|jun(e|i)?|jul(y|i)?"
               r"|aug(ust|ustus)?|sep(t|tember)?|oct(ober)?|okt(ober)?|nov(ember)?|dec(ember)?)")  # English, Dutch
DATE_FORMATS: dict[str, str] = {
    # 2026-01-01 10:00, 2026-01-01T10:00:00.5, with a zone: ...Z, ...+01:00, ...+0100
    "iso_datetime": r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}(:?\d{2})?)?$",
    "iso_date": r"^\d{4}-\d{2}-\d{2}$",
    "year_month": r"^\d{4}-(0[1-9]|1[0-2])$",
    "year_quarter": r"^\d{4}-?Q[1-4]$",
    "year_m_month": r"^\d{4}M(0[1-9]|1[0-2])$",        # World Bank style: 1960M01
    # day-month-year or month-day-year with / . or - : 31/01/2024, 31.01.2024, 31-01-2024 (Dutch), 01/31/2024
    "slash_date": r"^\d{1,2}(/\d{1,2}/|\.\d{1,2}\.|-\d{1,2}-)\d{4}$",   # same separator twice
    # the same with a two-digit year: 01-02-26. 00-68 is 2000-2068, 69-99 is 1969-1999 (the POSIX rule)
    "short_year": r"^\d{1,2}(/\d{1,2}/|\.\d{1,2}\.|-\d{1,2}-)\d{2}$",
    # 1 Feb 2026, 01-Feb-2026, 1 februari 2026, 1-feb-26
    "day_month_name": r"(?i)^\d{1,2}[ -]" + MONTH_NAMES + r"\.?[ -]\d{2}(\d{2})?$",
    # February 1, 2026 / Feb 1 2026
    "month_name_day": r"(?i)^" + MONTH_NAMES + r"\.? \d{1,2},? \d{4}$",
}
DAY_MONTH = r"^\d{1,2}[/.-]\d{1,2}[/.-](\d{2}|\d{4})$"   # the numeric shapes whose order can be unclear
ZONE = r"(Z|[+-]\d{2}(:?\d{2})?)$"
LONG_WHOLE = r"[+-]?0*[1-9]\d{15,}"           # 16 or more significant digits, no decimals
FIRST_NUMBER, LAST_NUMBER, DAY_BEFORE_YEAR = r"^(\d+)", r"(\d+)$", r"(\d{1,2}),? \d{4}$"
DECIMAL_COMMA = r"^-?\d{1,3}(\.\d{3})*,\d+$|^-?\d+,\d+$"   # 1,50  or  1.234,50
BOOLEAN_VALUES = ("true", "false", "yes", "no", "y", "n")


@dataclass
class ProfileSettings:
    type_threshold: float = 0.95     # share of values that must fit a type to call the column that type
    outlier_iqr_k: float = 3.0       # outlier if below Q1 - k*IQR or above Q3 + k*IQR
    max_examples: int = 3            # example values kept per finding
    top_values: int = 5              # most frequent values kept for text columns
    row_expr: str = "rowid + 1"      # how example rows are numbered; "_row" for cleaned tables,
                                     # so row numbers always point at the line in the source file
    date_order: str | None = None    # day_first | month_first, for dates the values do not decide
    closed_days: str | list = "auto"  # auto (detected) | none | ["Sun", ...]: weekdays without rows by design




def lit(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


# ---------------------------------------------------------------- expressions

def _matches_date(v: str) -> str:
    return "(" + " OR ".join(f"regexp_full_match({v}, {lit(p)})" for p in DATE_FORMATS.values()) + ")"


def _month_number(name: str) -> str:
    """SQL: 1..12 for an English or Dutch month name or its abbreviation."""
    starts = [("jan",), ("feb",), ("mar", "maa", "mrt"), ("apr",), ("may", "mei"), ("jun",), ("jul",), ("aug",),
              ("sep",), ("oct", "okt"), ("nov",), ("dec",)]
    whens = " ".join(f"WHEN left(lower({name}), 3) IN ({', '.join(lit(x) for x in xs)}) THEN {i}"
                     for i, xs in enumerate(starts, start=1))
    return f"CASE {whens} END"


def _year(y: str) -> str:
    """SQL: a 2- or 4-digit year as a number; 00-68 -> 20xx, 69-99 -> 19xx, as %y does."""
    return f"(CASE WHEN length({y}) = 2 THEN CAST({y} AS INTEGER) + CASE WHEN CAST({y} AS INTEGER) <= 68 " \
           f"THEN 2000 ELSE 1900 END ELSE CAST({y} AS INTEGER) END)"


def _ymd(y: str, m: str, d: str) -> str:
    # through text, so 30 February is NULL (not a date) instead of an error
    return f"TRY_CAST(printf('%04d-%02d-%02d', {y}, {m}, CAST({d} AS INTEGER)) AS DATE)"


def _timestamp_expr(v: str) -> str:
    """A value with a zone (Z, +01:00) is converted to UTC; a value without one is kept as
    written. (DuckDB's plain cast drops the zone; a cast with zone uses the computer's zone
    for values that have none.)"""
    return f"""CASE WHEN regexp_matches({v}, {lit(ZONE)})
        THEN CAST(TRY_CAST({v} AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP)
        ELSE TRY_CAST({v} AS TIMESTAMP) END"""


def _date_expr(v: str, slash_month_first: bool) -> str:
    """SQL that turns a text value in any recognised format into a DATE (NULL if not a date)."""
    slash_fmt = "%m/%d/%Y" if slash_month_first else "%d/%m/%Y"
    short_fmt = "%m/%d/%y" if slash_month_first else "%d/%m/%y"
    f = DATE_FORMATS
    name = f"regexp_extract({v}, '[A-Za-z]+')"
    first_num = f"regexp_extract({v}, {lit(FIRST_NUMBER)}, 1)"
    last_num = f"regexp_extract({v}, {lit(LAST_NUMBER)}, 1)"
    year4 = f"CAST(regexp_extract({v}, {lit(LAST_NUMBER)}, 1) AS INTEGER)"
    day_before_year = f"regexp_extract({v}, {lit(DAY_BEFORE_YEAR)}, 1)"
    day_month_name = _ymd(_year(last_num), _month_number(name), first_num)
    month_name_day = _ymd(year4, _month_number(name), day_before_year)
    return f"""CASE
        WHEN regexp_full_match({v}, {lit(f['iso_datetime'])}) THEN TRY_CAST(substr({v}, 1, 10) AS DATE)
        WHEN regexp_full_match({v}, {lit(f['iso_date'])}) THEN TRY_CAST({v} AS DATE)
        WHEN regexp_full_match({v}, {lit(f['year_month'])}) THEN TRY_CAST({v} || '-01' AS DATE)
        WHEN regexp_full_match({v}, {lit(f['year_quarter'])})
             THEN make_date(CAST(substr({v}, 1, 4) AS INTEGER), (CAST(right({v}, 1) AS INTEGER) - 1) * 3 + 1, 1)
        WHEN regexp_full_match({v}, {lit(f['year_m_month'])})
             THEN make_date(CAST(substr({v}, 1, 4) AS INTEGER), CAST(substr({v}, 6, 2) AS INTEGER), 1)
        WHEN regexp_full_match({v}, {lit(f['slash_date'])})
             THEN CAST(try_strptime(replace(replace({v}, '.', '/'), '-', '/'), {lit(slash_fmt)}) AS DATE)
        WHEN regexp_full_match({v}, {lit(f['short_year'])})
             THEN CAST(try_strptime(replace(replace({v}, '.', '/'), '-', '/'), {lit(short_fmt)}) AS DATE)
        WHEN regexp_full_match({v}, {lit(f['day_month_name'])}) THEN {day_month_name}
        WHEN regexp_full_match({v}, {lit(f['month_name_day'])}) THEN {month_name_day}
    END"""


def _number_expr(v: str, decimal_comma: bool) -> str:
    if decimal_comma:  # 1.234,50 -> 1234.50 ; plain values like 7 still parse
        return f"COALESCE(TRY_CAST({v} AS DOUBLE), TRY_CAST(replace(replace({v}, '.', ''), ',', '.') AS DOUBLE))"
    return f"TRY_CAST({v} AS DOUBLE)"


def _fits(kind: str, v: str, slash_month_first: bool = False) -> str:
    """SQL condition: does trimmed value v fit the inferred type?"""
    if kind == "numeric":
        return f"TRY_CAST({v} AS DOUBLE) IS NOT NULL"
    if kind == "numeric_decimal_comma":
        return f"(TRY_CAST({v} AS DOUBLE) IS NOT NULL OR regexp_full_match({v}, {lit(DECIMAL_COMMA)}))"
    if kind == "date":
        return f"({_date_expr(v, slash_month_first)}) IS NOT NULL"
    if kind == "boolean":
        return f"lower({v}) IN ({', '.join(lit(b) for b in BOOLEAN_VALUES)})"
    return "TRUE"


# ---------------------------------------------------------------- columns

def _infer_type(c: dict, threshold: float) -> tuple[str, float, str | None]:
    """Pick the type most values fit. Returns (type, share that fits, dominant date format)."""
    n = c["non_null"]
    if n == 0:
        return "empty", 0.0, None
    date_counts = {k: c[f"fmt_{k}"] for k in DATE_FORMATS}
    dominant_fmt = max(date_counts, key=date_counts.get)
    shares = {
        "date": sum(date_counts.values()) / n,
        "numeric": c["numeric"] / n,
        "numeric_decimal_comma": (c["numeric"] + c["decimal_comma"]) / n if c["decimal_comma"] else 0.0,
        "boolean": c["boolean"] / n,
    }
    # a plain number column is 'numeric', not 'numeric_decimal_comma'
    if shares["numeric"] >= threshold:
        shares["numeric_decimal_comma"] = 0.0
    best = max(shares, key=shares.get)
    if shares[best] >= threshold:
        return best, shares[best], dominant_fmt if best == "date" else None
    if shares[best] >= 0.5:
        return "mixed", shares[best], dominant_fmt if best == "date" else None
    return "text", 1.0, None


def profile_column(con, table: str, column: str, n_rows: int, s: ProfileSettings) -> dict:
    v = f"trim({ident(column)})"
    fmt_counts = ",\n".join(
        f"COUNT(*) FILTER (WHERE regexp_full_match({v}, {lit(p)})) AS fmt_{k}" for k, p in DATE_FORMATS.items())
    base = con.execute(f"""
        SELECT COUNT({ident(column)}) AS non_null,
               COUNT(DISTINCT {ident(column)}) AS distinct_values,
               COUNT(*) FILTER (WHERE {ident(column)} <> {v}) AS whitespace,
               COUNT(*) FILTER (WHERE TRY_CAST({v} AS DOUBLE) IS NOT NULL) AS numeric,
               COUNT(*) FILTER (WHERE TRY_CAST({v} AS DOUBLE) IS NULL
                                  AND regexp_full_match({v}, {lit(DECIMAL_COMMA)})) AS decimal_comma,
               COUNT(*) FILTER (WHERE lower({v}) IN ({', '.join(lit(b) for b in BOOLEAN_VALUES)})) AS boolean,
               COUNT(*) FILTER (WHERE regexp_full_match({v}, {lit(DAY_MONTH)})
                                  AND TRY_CAST(regexp_extract({v}, '^(\\d+)', 1) AS INTEGER) > 12) AS slash_day_first,
               COUNT(*) FILTER (WHERE regexp_full_match({v}, {lit(DAY_MONTH)})
                                  AND TRY_CAST(regexp_extract({v}, '^\\d+[/.-](\\d+)', 1) AS INTEGER) > 12) AS slash_month_first,
               {fmt_counts}
        FROM {ident(table)}
    """).fetchdf().iloc[0].to_dict()
    c = {k: int(val) for k, val in base.items()}

    kind, share, date_fmt = _infer_type(c, s.type_threshold)
    out: dict = {
        "inferred_type": kind,
        "type_share": round(share, 4),
        "rows": n_rows,
        "non_null": c["non_null"],
        "nulls": n_rows - c["non_null"],
        "null_share": round((n_rows - c["non_null"]) / n_rows, 4) if n_rows else 0.0,
        "distinct_values": c["distinct_values"],
        "whitespace_values": c["whitespace"],
        "nonconforming": 0,
        "nonconforming_examples": [],
    }
    # the values decide when they can (13/02 is day first, 02/13 month first); else the setting;
    # else day first, and the profile says it was not decided
    decided_by_values = c["slash_month_first"] > 0 or c["slash_day_first"] > 0
    if decided_by_values:
        slash_month_first = c["slash_month_first"] > 0 and c["slash_day_first"] == 0
    else:
        slash_month_first = s.date_order == "month_first"

    # Values that do not fit the column's type. For 'mixed' we report against the dominant type.
    check_kind = kind
    if kind == "mixed":
        check_kind = max(("date", "numeric", "boolean"),
                         key=lambda k: {"date": sum(c[f"fmt_{f}"] for f in DATE_FORMATS),
                                        "numeric": c["numeric"], "boolean": c["boolean"]}[k])
        out["mixed_dominant_type"] = check_kind
    if check_kind in ("numeric", "numeric_decimal_comma", "date", "boolean"):
        cond = f"{ident(column)} IS NOT NULL AND NOT ({_fits(check_kind, v, slash_month_first)})"
        out["nonconforming"] = con.execute(f"SELECT COUNT(*) FROM {ident(table)} WHERE {cond}").fetchall()[0][0]
        out["nonconforming_examples"] = [
            {"row": int(r), "value": val} for r, val in con.execute(
                f"SELECT {s.row_expr} AS r, {ident(column)} FROM {ident(table)} WHERE {cond} ORDER BY r LIMIT {s.max_examples}"
            ).fetchall()]

    if kind in ("numeric", "numeric_decimal_comma"):
        out["numeric"] = _numeric_stats(con, table, column, v, kind == "numeric_decimal_comma", s)
    elif kind == "date":
        used = {k: c[f"fmt_{k}"] for k in DATE_FORMATS if c[f"fmt_{k}"]}
        out["date"] = _date_stats(con, table, column, v, slash_month_first, s)
        out["date"]["format"] = date_fmt
        # timestamps with a real time of day must stay timestamps when typed: casting
        # them to DATE would silently merge lines that differ only by their time
        out["date"]["has_time"] = bool(con.execute(
            f"SELECT COUNT(*) FROM {ident(table)} WHERE regexp_full_match({v}, {lit(DATE_FORMATS['iso_datetime'])}) "
            f"AND NOT regexp_matches({v}, '[ T]00:00(:00(\\.0+)?)?(Z|[+-]00(:?00)?)?$')").fetchall()[0][0])
        out["date"]["zones"] = con.execute(
            f"SELECT COUNT(*) FROM {ident(table)} WHERE regexp_full_match({v}, {lit(DATE_FORMATS['iso_datetime'])}) "
            f"AND regexp_matches({v}, {lit(ZONE)})").fetchall()[0][0]
        out["date"]["slash_month_first"] = slash_month_first
        out["date"]["formats_used"] = used
        if ("slash_date" in used or "short_year" in used) and not decided_by_values:
            out["date"]["ambiguous_day_month"] = True   # every value has day and month <= 12
            out["date"]["date_order"] = s.date_order or "day_first"
            out["date"]["date_order_from"] = "setting" if s.date_order else "default"
            # a written value whose day and month differ, to ask about: 01/02/2026, not 01/01/2026
            parts = f"string_split(regexp_replace({v}, '[.-]', '/', 'g'), '/')"
            ex = con.execute(f"SELECT {v} FROM {ident(table)} WHERE regexp_full_match({v}, "
                             f"{lit(DAY_MONTH)}) AND {parts}[1]::INT <> {parts}[2]::INT "
                             f"ORDER BY {s.row_expr} LIMIT 1").fetchall()
            out["date"]["example"] = ex[0][0] if ex else None
    elif kind in ("text", "boolean", "mixed"):
        out["top_values"] = [
            {"value": val, "count": int(n)} for val, n in con.execute(
                f"SELECT {ident(column)}, COUNT(*) __dqp_n FROM {ident(table)} WHERE {ident(column)} IS NOT NULL "
                f"GROUP BY 1 ORDER BY __dqp_n DESC, 1 LIMIT {s.top_values}").fetchall()]
        lengths = con.execute(f"SELECT MIN(length({ident(column)})), MAX(length({ident(column)})) FROM {ident(table)}").fetchall()[0]
        out["length_min"], out["length_max"] = lengths
    return out


def _numeric_stats(con, table, column, v, decimal_comma, s) -> dict:
    x = _number_expr(v, decimal_comma)
    src = f"(SELECT {s.row_expr} AS row, {x} AS x FROM {ident(table)}) t WHERE x IS NOT NULL AND isfinite(x)"
    r = con.execute(f"""
        SELECT COUNT(*), MIN(x), MAX(x), AVG(x), STDDEV_SAMP(x),
               quantile_cont(x, [0.01, 0.25, 0.5, 0.75, 0.99]),
               COUNT(*) FILTER (WHERE x = 0), COUNT(*) FILTER (WHERE x < 0),
               COUNT(*) FILTER (WHERE x <> trunc(x))
        FROM {src}""").fetchall()[0]
    n, mn, mx, mean, std, qs, zeros, negatives, fractions = r
    # whole numbers with more digits than a DOUBLE keeps exactly (about 15): read from the text
    # as HUGEINT (38 digits) so 12345678901234567890 does not become 12345678901234567000
    long_rows = con.execute(
        f"SELECT {s.row_expr}, {v} FROM {ident(table)} WHERE regexp_full_match({v}, {lit(LONG_WHOLE)}) "
        f"ORDER BY {s.row_expr}").fetchall()
    stats = {"count": n, "min": mn, "max": mx, "mean": mean, "std": std,
             # whole numbers only: typed as integers, so 3 is not 3.0 (long ones as HUGEINT, exact)
             "integers": bool(n) and not fractions and (max(abs(mn), abs(mx)) < 1e15 or bool(long_rows)),
             "long_digits": len(long_rows),
             "long_examples": [{"row": r_, "value": x_} for r_, x_ in long_rows[: s.max_examples]],
             "p01": None, "p25": None, "median": None, "p75": None, "p99": None,
             "zeros": zeros, "negatives": negatives, "outliers": 0, "outlier_examples": []}
    if not n:
        return stats
    stats.update(dict(zip(["p01", "p25", "median", "p75", "p99"], qs, strict=True)))
    iqr = stats["p75"] - stats["p25"]
    if iqr > 0:
        lo, hi = stats["p25"] - s.outlier_iqr_k * iqr, stats["p75"] + s.outlier_iqr_k * iqr
        stats["outlier_bounds"] = [lo, hi]
        stats["outliers"] = con.execute(f"SELECT COUNT(*) FROM {src} AND (x < {lo} OR x > {hi})").fetchall()[0][0]
        stats["outlier_examples"] = [
            {"row": int(row), "value": val} for row, val in con.execute(
                f"SELECT row, x FROM {src} AND (x < {lo} OR x > {hi}) "
                f"ORDER BY abs(x - {stats['median']}) DESC LIMIT {s.max_examples}").fetchall()]
    stats["missing_code"] = _missing_code(con, src, n, mn, mx, s)
    return {k: (round(val, 6) if isinstance(val, float) else val) for k, val in stats.items()}


# Numbers that data providers write for "no value": NOAA's -9.99, survey 999, a -1 count.
MISSING_CODES_LOW = (-0.99, -1, -9, -9.9, -9.99, -99, -99.9, -99.99, -999, -999.9, -999.99, -9999, -9999.9, -99999)
MISSING_CODES_HIGH = (999, 9999, 99999, 999999, 9999999, 99999999)


def _missing_code(con, src: str, n: int, mn, mx, s) -> dict | None:
    """A value that stands for "missing": a known code that is the column's lowest (or
    highest) value, occurs at least 3 times, and stands apart from every other value:
    the only negative value (for -1: every other value is 1 or more, so -1/0/1 columns
    are left alone), or more than ten times the next highest value."""
    for code, low in ((mn, True), (mx, False)):
        if code is None or code not in (MISSING_CODES_LOW if low else MISSING_CODES_HIGH):
            continue
        k, nxt = con.execute(f"SELECT COUNT(*) FILTER (WHERE x = {code}), "
                             f"{'MIN' if low else 'MAX'}(x) FILTER (WHERE x <> {code}) FROM {src}").fetchall()[0]
        if k < 3 or nxt is None or n - k < 3:
            continue
        apart = (nxt >= (1 if code == -1 else 0)) if low else (nxt > 0 and code > 10 * nxt)
        if apart:
            rows = [r[0] for r in con.execute(f"SELECT row FROM {src} AND x = {code} ORDER BY row "
                                              f"LIMIT {s.max_examples}").fetchall()]
            return {"value": code, "count": k, "next": nxt, "rows": rows}
    return None


FREQUENCIES = [  # (name, median gap range in days)
    ("daily", 0.5, 1.5), ("weekly", 6, 8), ("monthly", 27, 32),
    ("quarterly", 85, 95), ("annual", 360, 370),
]


DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DAY_NAMES = dict(zip(DAYS, ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"], strict=True))


def days_text(days: list[str]) -> str:
    """['Sat', 'Sun'] -> 'Saturday and Sunday'."""
    names = [DAY_NAMES.get(d, d) for d in days]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def open_days(start, end, weekmask: str) -> pd.DatetimeIndex:
    """The days from start to end (both included) that fall on the weekmask's days."""
    return pd.bdate_range(start, end, freq="C", weekmask=weekmask)


def _period_index(d: pd.Series, freq: str) -> pd.Series:
    if freq == "monthly":
        return d.dt.year * 12 + d.dt.month
    if freq == "quarterly":
        return d.dt.year * 4 + (d.dt.month - 1) // 3
    if freq == "annual":
        return d.dt.year
    if freq == "weekly":
        return (d - pd.Timestamp("1970-01-05")).dt.days // 7
    return (d - pd.Timestamp("1970-01-01")).dt.days   # daily


def _date_stats(con, table, column, v, slash_month_first, s) -> dict:
    expr = _date_expr(v, slash_month_first)
    total, distinct = con.execute(
        f"SELECT COUNT(d), COUNT(DISTINCT d) FROM (SELECT {expr} AS d FROM {ident(table)})").fetchall()[0]
    dates = pd.Series(pd.to_datetime([r[0] for r in con.execute(
        f"SELECT DISTINCT {expr} AS d FROM {ident(table)} WHERE d IS NOT NULL ORDER BY d").fetchall()]))

    out = {"min": None, "max": None, "distinct_dates": distinct, "duplicate_dates": total - distinct,
           "duplicate_examples": [], "frequency": "unknown", "expected_periods": None,
           "missing_periods": None, "largest_gap": None}
    if out["duplicate_dates"]:
        out["duplicate_examples"] = [
            {"date": str(d), "count": int(n)} for d, n in con.execute(
                f"SELECT d, COUNT(*) n FROM (SELECT {expr} AS d FROM {ident(table)}) WHERE d IS NOT NULL "
                f"GROUP BY d HAVING n > 1 ORDER BY n DESC, d LIMIT {s.max_examples}").fetchall()]
    if dates.empty:
        return out
    out["min"], out["max"] = str(dates.iloc[0].date()), str(dates.iloc[-1].date())
    if len(dates) < 3:
        return out

    median_gap = dates.diff().dt.days.median()
    freq = next((name for name, lo, hi in FREQUENCIES if lo <= median_gap <= hi), "irregular")
    weekmask = None
    stated = s.closed_days if isinstance(s.closed_days, list) else None
    if freq == "daily" and stated:
        # the settings say which days are closed: used as said, never guessed
        weekmask = " ".join(d for d in DAYS if d not in stated)
        out["closed_days"], out["closed_days_from"] = stated, "setting"
    elif freq == "daily" and not (dates.dt.day_of_week >= 5).any() and s.closed_days != "none":
        freq, weekmask = "business_daily", "Mon Tue Wed Thu Fri"
    elif freq == "daily" and s.closed_days != "none":
        # a weekday with no row in three or more weeks is a closed day (a shop shut on Sundays),
        # not a gap; documented in the note so it is never hidden
        chances = pd.date_range(dates.iloc[0], dates.iloc[-1]).day_of_week.value_counts()
        seen = set(dates.dt.day_of_week)
        closed = [d for d in range(7) if d not in seen and chances.get(d, 0) >= 3]
        if closed:
            weekmask = " ".join(DAYS[d] for d in range(7) if d not in closed)
            out["closed_days"], out["closed_days_from"] = [DAYS[d] for d in closed], "detected"
    out["frequency"] = freq
    out["median_gap_days"] = float(median_gap)
    if freq == "irregular":
        return out

    if weekmask:
        out["weekmask"] = weekmask
        expected = len(open_days(dates.iloc[0], dates.iloc[-1], weekmask))
        steps = pd.Series([len(open_days(a, b, weekmask)) - 1 for a, b in pairwise(dates)])
        out["note"] = ("public holidays count as missing business days" if freq == "business_daily" else
                       f"{days_text(out['closed_days'])} counted as closed, not as gaps, as the settings say"
                       if out.get("closed_days_from") == "setting" else
                       f"no rows on any {days_text(out['closed_days'])} between {out['min']} and {out['max']}: "
                       "counted as closed days, not as gaps")
    else:
        idx = _period_index(dates, freq).drop_duplicates().reset_index(drop=True)
        expected = int(idx.iloc[-1] - idx.iloc[0] + 1)
        steps = idx.diff().iloc[1:].reset_index(drop=True)

    distinct_periods = len(dates) if weekmask else len(_period_index(dates, freq).unique())
    out["expected_periods"] = expected
    out["missing_periods"] = max(expected - distinct_periods, 0)
    if len(steps) and steps.max() > 1:
        i = int(steps.idxmax())
        out["largest_gap"] = {"missing_periods": int(steps.max() - 1),
                              "after": str(dates.iloc[i].date()), "before": str(dates.iloc[i + 1].date())}
    return out


# ---------------------------------------------------------------- tables

def profile_table(con: duckdb.DuckDBPyConnection, table: str, s: ProfileSettings | None = None) -> dict:
    s = s or ProfileSettings()
    # _row is lineage (row number in the source file), not data
    columns = [r[0] for r in con.execute(f"DESCRIBE {ident(table)}").fetchall() if r[0] != "_row"]
    n_rows = con.execute(f"SELECT COUNT(*) FROM {ident(table)}").fetchall()[0][0]

    cols = {c: profile_column(con, table, c, n_rows, s) for c in columns}

    col_list = ", ".join(ident(c) for c in columns)
    dup = con.execute(f"""SELECT COALESCE(SUM(__dqp_n - 1), 0), COUNT(*) FROM
        (SELECT {col_list}, COUNT(*) __dqp_n FROM {ident(table)} GROUP BY ALL HAVING COUNT(*) > 1)""").fetchall()[0]

    # rows that become copies once extra spaces are removed ('North ' and 'North'): a trim
    # step would make them duplicates, so a duplicates step is worth proposing too
    dup_trimmed = int(dup[0])
    if any(p["whitespace_values"] for p in cols.values()):
        types = dict(con.execute(f"SELECT column_name, column_type FROM (DESCRIBE {ident(table)})").fetchall())
        trimmed = ", ".join(f"trim({ident(c)}) AS {ident(c)}" if types.get(c) == "VARCHAR" else ident(c)
                            for c in columns)
        dup_trimmed = int(con.execute(f"""SELECT COALESCE(SUM(__dqp_n - 1), 0) FROM
            (SELECT {col_list}, COUNT(*) __dqp_n FROM (SELECT {trimmed} FROM {ident(table)}) GROUP BY ALL
             HAVING COUNT(*) > 1)""").fetchall()[0][0])

    date_cols = [c for c, p in cols.items() if p["inferred_type"] == "date"]
    main_date = max(date_cols, key=lambda c: (cols[c]["non_null"], -columns.index(c)), default=None)

    return {
        "row_expr": s.row_expr,
        "rows": n_rows,
        "columns": len(columns),
        "duplicate_rows": int(dup[0]),
        "duplicate_row_groups": int(dup[1]),
        "duplicate_rows_trimmed": dup_trimmed,
        "empty_columns": [c for c, p in cols.items() if p["inferred_type"] == "empty"],
        "constant_columns": [c for c, p in cols.items() if p["distinct_values"] == 1],
        "candidate_keys": [c for c, p in cols.items() if n_rows and p["nulls"] == 0 and p["distinct_values"] == n_rows],
        "main_date_column": main_date,
        "type_counts": pd.Series([p["inferred_type"] for p in cols.values()]).value_counts().to_dict(),
        "columns_profile": cols,
    }
