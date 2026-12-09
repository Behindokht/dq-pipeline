"""Turn the profile facts into short plain-language highlights.

These are deterministic sentences built from the computed numbers, with no LLM
involved. They tell a human where to look first. Each highlight carries the fact
IDs it was built from, so it can be traced back.

Highlights are observations, not verdicts: whether 48 missing months is a problem
depends on the dataset, and that judgement belongs to validation rules (layer 3).
"""

from __future__ import annotations

A_KIND = {"numeric": "a number", "date": "a date", "timestamp": "a date with a time", "boolean": "yes/no",
          "text": "text"}
PERIOD = {"daily": "days", "weekly": "weeks", "monthly": "months", "quarterly": "quarters", "annual": "years",
          "yearly": "years"}


def _fmt_examples(examples: list[dict], key: str = "value", limit: int = 2) -> str:
    shown = []
    for e in examples[:limit]:
        val = str(e[key])
        val = val if len(val) <= 40 else val[:37] + "..."
        shown.append(f"row {e['row']}: {val!r}" if "row" in e else repr(val))
    return "; ".join(shown)


def build_highlights(table: str, prof: dict) -> list[dict]:
    out: list[dict] = []

    def add(level: str, text: str, *facts: str):
        out.append({"table": table, "level": level, "text": text,
                    "facts": [f"tables.{table}.{f}" for f in facts]})

    cols = prof["columns_profile"]

    if prof["duplicate_rows"]:
        add("attention", f"{prof['duplicate_rows']} row(s) are exact copies of another row", "duplicate_rows")

    for name, c in cols.items():
        base = f"columns_profile.{name}"
        kind = c["inferred_type"]
        if kind == "empty":
            add("info", f"column {name!r} is completely empty", f"{base}.inferred_type")
            continue
        if c["nonconforming"]:
            expected = c.get("mixed_dominant_type", kind).replace("numeric_decimal_comma", "numeric")
            add("attention",
                f"{name!r}: {c['nonconforming']} value(s) are not {A_KIND.get(expected, expected)} "
                f"({_fmt_examples(c['nonconforming_examples'])})",
                f"{base}.nonconforming")
        if kind == "mixed":
            add("attention", f"{name!r} mixes kinds of values: only {c['type_share']:.0%} are "
                             f"{A_KIND.get(c['mixed_dominant_type'], c['mixed_dominant_type'])}", f"{base}.type_share")
        if kind == "numeric_decimal_comma":
            add("info", f"{name!r} uses a comma as the decimal mark (e.g. 1,50)", f"{base}.inferred_type")
        if c["whitespace_values"]:
            add("info", f"{name!r}: {c['whitespace_values']} value(s) have extra spaces at the start or end",
                f"{base}.whitespace_values")

        d = c.get("date")
        if d:
            if d.get("ambiguous_day_month") and d.get("date_order_from") != "setting":
                add("attention", f"{name!r}: dates like 03/04/2024 could be 3 April or 4 March; read as "
                                 f"3 April (day first) until you say which order the file uses",
                    f"{base}.date.ambiguous_day_month")
            if d.get("zones") and d.get("has_time"):
                all_zoned = d["zones"] == c["non_null"]
                add("info" if all_zoned else "attention",
                    f"{name!r}: {d['zones']} time(s) carry a time zone and are converted to UTC"
                    + ("" if all_zoned else "; the others have no zone and are kept as written, so the column mixes both"),
                    f"{base}.date.zones")
            if len(d.get("formats_used", {})) > 1:
                add("info", f"{name!r}: dates are written in more than one way: {', '.join(d['formats_used'])}",
                    f"{base}.date.formats_used")
            if d["duplicate_dates"] and name == prof["main_date_column"]:
                add("attention", f"{name!r}: {d['duplicate_dates']} date(s) appear on more than one row",
                    f"{base}.date.duplicate_dates")
            if d.get("missing_periods"):
                gap = d.get("largest_gap") or {}
                unit = PERIOD.get(d["frequency"], "periods")
                extra = (f"; the longest gap is {gap['missing_periods']} {unit} between {gap['after']} and "
                         f"{gap['before']}" if gap else "")
                add("info", f"{name!r} ({d['min']} to {d['max']}): "
                            f"{d['missing_periods']} of {d['expected_periods']} {unit} have no rows{extra}",
                    f"{base}.date.missing_periods", f"{base}.date.expected_periods")
        num = c.get("numeric") or {}
        code = num.get("missing_code")
        if code:
            add("attention",
                f"{name!r}: {code['count']} value(s) are exactly {_num(code['value'])} (rows "
                f"{', '.join(map(str, code['rows'][:3]))}{' ...' if code['count'] > 3 else ''}), while every other value "
                + (f"is {_num(code['next'])} or more" if code["value"] < 0 else f"is {_num(code['next'])} or less")
                + ": looks like a code for 'no value', not a real number",
                f"{base}.numeric.missing_code")
        if num.get("long_digits"):
            add("attention" if not num.get("integers") else "info",
                f"{name!r}: {num['long_digits']} number(s) with more than 15 digits "
                f"({_fmt_examples(num['long_examples'])}); "
                + ("read exactly, but a spreadsheet keeps only 15 digits of a number: if these are IDs, keep the "
                   "column as text" if num.get("integers") else "with decimals as well, so the last digits are lost"),
                f"{base}.numeric.long_digits")

    # Mostly-empty and outlier columns are summarised, not listed one by one,
    # so a 186-column sheet doesn't produce 186 lines.
    sparse = sorted(((c["null_share"], n) for n, c in cols.items()
                     if c["inferred_type"] != "empty" and c["null_share"] >= 0.5), reverse=True)
    if sparse:
        names = ", ".join(f"{n!r} ({share:.0%})" for share, n in sparse[:3])
        more = f" and {len(sparse) - 3} more" if len(sparse) > 3 else ""
        add("info", f"{len(sparse)} column(s) are at least half empty: {names}{more}",
            *[f"columns_profile.{n}.null_share" for _, n in sparse])

    with_outliers = sorted(((c["numeric"]["outliers"], n) for n, c in cols.items()
                            if c.get("numeric", {}).get("outliers")), reverse=True)
    if with_outliers:
        names = ", ".join(f"{n!r} ({k})" for k, n in with_outliers[:3])
        more = f" and {len(with_outliers) - 3} more" if len(with_outliers) > 3 else ""
        add("info", f"{len(with_outliers)} number column(s) have values far above or below the rest: "
                    f"{names}{more}",
            *[f"columns_profile.{n}.numeric.outliers" for _, n in with_outliers])

    if prof["constant_columns"]:
        names = ", ".join(repr(c) for c in prof["constant_columns"][:3])
        add("info", f"{len(prof['constant_columns'])} column(s) hold the same value in every row: {names}",
            "constant_columns")
    return out


def _num(x) -> str:
    return f"{x:g}" if isinstance(x, float) else str(x)
