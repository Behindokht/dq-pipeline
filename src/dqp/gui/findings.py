"""The result in plain words: what still needs a look after the fixes, what was fixed.

Each finding says what is the matter, shows a few example rows, and says what the
person can do about it. Built only from the run log's checks and cleaning log, so it
says nothing the checks did not find.
"""

from __future__ import annotations

import re

ORDER = {"FAIL": 0, "ERROR": 0, "WARN": 1}
A_KIND = {"numeric": "a number", "date": "a date", "timestamp": "a date with a time", "boolean": "yes/no",
          "integer": "a whole number"}
UNIT = {"daily": "day", "weekly": "week", "monthly": "month", "quarterly": "quarter", "annual": "year"}


def n(count: int, word: str, plural: str | None = None) -> str:
    """1 row, 2 rows."""
    return f"{count:,} {word if count == 1 else plural or word + 's'}"


def _rows(examples: list[dict], limit: int = 3) -> list[str]:
    """Example rows as 'row 5: sales = x'."""
    out = []
    for ex in examples[:limit]:
        row = ex.get("_row", ex.get("row"))
        rest = {k: v for k, v in ex.items() if k not in ("_row", "row")}
        if "rows" in rest:                                       # a group of rows
            rows = rest.pop("rows")
            lead = ", ".join(f"{v}" for k, v in rest.items() if k not in ("n", "count"))
            out.append((f"{lead}: " if lead else "") + "rows " + ", ".join(map(str, rows[:6])))
            continue
        vals = (_short(rest["value"]) if list(rest) == ["value"]
                else ", ".join(f"{k.removeprefix('raw ')} = {_short(v)}" for k, v in rest.items()))
        out.append(f"row {row}: {vals}" if row is not None else vals)
    return out


def _short(v) -> str:
    if not isinstance(v, str):
        return f"{v:g}" if isinstance(v, float) else str(v)
    return repr(v if len(v) <= 40 else v[:37] + "...")


def _col(name: str) -> str:
    """The column a check's name is about: the last quoted name in it."""
    found = re.findall(r"'([^']+)'", name)
    return found[-1] if found else ""


def explain(c: dict) -> dict:
    """One check that did not pass after the fixes, in plain words."""
    k, f, name, ex = c["kind"], c["failing"], c["name"], c.get("examples") or []
    col = _col(name)
    if c["status"] == "ERROR":
        return {"title": f"The check “{name}” could not run", "examples": [str(c["detail"])],
                "advice": "Change it or untick it under Extra checks (Step by step)."}
    if k == "values_fit_type":
        kind = name.rsplit(" are ", 1)[-1]
        return {"title": f"{n(f, 'value')} in {col} {'is' if f == 1 else 'are'} not {A_KIND.get(kind, kind)}",
                "examples": _rows(ex),
                "advice": "Correct them in the source file. If the column holds codes rather than amounts, keep it "
                          "as text (Fixes)."}
    if k == "not_null":
        cols = name.split(": ", 1)[-1]
        return {"title": f"{n(f, 'row')} {'has' if f == 1 else 'have'} no value in {cols}", "examples": _rows(ex),
                "advice": "Fill them in in the source file, or untick this check if a value may be missing."}
    if k == "unique":
        cols = name[name.find("(") + 1:name.rfind(")")] if "(" in name else name
        return {"title": f"{n(f, 'row')} repeat{'s' if f == 1 else ''} a {cols} that already occurred",
                "examples": _rows(ex),
                "advice": "If these are copies, remove them (Fixes: remove rows that appear twice); otherwise "
                          "check why the value repeats."}
    if k == "between":
        return {"title": f"{n(f, 'value')} {'is' if f == 1 else 'are'} outside the range in “{name}”",
                "examples": _rows(ex),
                "advice": "Check these values in the source file; if the range is too narrow, change the check."}
    if k == "allowed":
        return {"title": f"{n(f, 'value')} {'is' if f == 1 else 'are'} not in the list for “{name}”",
                "examples": _rows(ex), "advice": "Correct them in the source, or add them to the list."}
    if k in ("expr", "sql"):
        return {"title": f"{n(f, 'row')} {'breaks' if f == 1 else 'break'} the check “{name}”", "examples": _rows(ex),
                "advice": "Look at these rows in the source file. If the check is too strict, change or untick it "
                          "under Extra checks."}
    if k == "no_duplicate_rows":
        return {"title": f"{n(f, 'row')} {'is an exact copy' if f == 1 else 'are exact copies'} of another row",
                "examples": _rows(ex),
                "advice": "Remove them with the fix “remove rows that appear twice”, unless two identical rows "
                          "can both be right."}
    if k == "no_duplicate_dates":
        return {"title": f"{n(f, 'date')} in {col} appear{'s' if f == 1 else ''} on more than one row",
                "examples": [f"{x.get('date')}: {n(x.get('count', 2), 'row')}" for x in ex[:3]],
                "advice": "Normal for orders or transactions (then untick this check). If each date should have one "
                          "row, look for copies."}
    if k == "no_missing_periods":
        m = re.search(r"\((\w+)\)", name)
        unit = UNIT.get(m.group(1), "period") if m else "period"
        return {"title": f"{n(f, unit)} without any rows in {col}",
                "examples": [f"{n(x['missing_periods'], unit)} between {x['after']} and {x['before']}"
                             for x in ex[:3] if "after" in x],
                "advice": f"Check the source for missing data. If these are {unit}s you're closed, say so under "
                          "How it's read."}
    if k == "no_missing_codes":
        value = next((v for x in ex for kk, v in x.items() if kk not in ("row", "_row")), "")
        return {"title": f"{n(f, 'value')} in {col} {'is' if f == 1 else 'are'} {value}, which looks like a code "
                         f"for 'no value'", "examples": [f"rows {', '.join(str(x.get('row')) for x in ex[:6])}"],
                "advice": "Use the fix that makes them empty, so they don't count in sums and averages."}
    if k == "no_empty_columns":
        return {"title": f"Column {col} is completely empty", "examples": [],
                "advice": "Nothing is lost if it is removed from the source file."}
    if k == "table_not_empty":
        return {"title": "The table has no rows", "examples": [], "advice": "Check that the right file was used."}
    if k == "date_order_known":
        return {"title": f"The dates in {col} could be read two ways (3 April or 4 March?)", "examples": [],
                "advice": "Say how they are written under How it's read (Step by step)."}
    return {"title": name, "examples": [str(c.get("detail", ""))] if c.get("detail") else [],
            "advice": "See the details below."}


def findings(log: dict) -> list[dict]:
    """What still needs a look after the fixes, most serious first."""
    flagged = [c for c in log["checks"].values()
               if c["stage"] == "staging" and c["status"] in ORDER and c["kind"] != "drift"]
    flagged.sort(key=lambda c: (ORDER[c["status"]], -(c.get("failing") or 0)))
    tables = {c["table"] for c in flagged}
    out = []
    for c in flagged:
        f = explain(c)
        f["level"] = "problem" if c["status"] in ("FAIL", "ERROR") else "look"
        f["table"] = c["table"].removeprefix("stg_").removeprefix("mart_") if len(tables) > 1 else ""
        out.append(f)
    return out


def fixed(log: dict) -> list[str]:
    """What the fixes did, one plain line each (only steps that changed something)."""
    out = []
    for e in log.get("cleaning_log", []):
        removed, changed, a = e.get("rows_removed") or 0, e.get("values_changed") or 0, e["action"]
        if not (removed or changed):
            continue
        what = {
            "drop_rows": f"Removed {n(removed, 'row')} that {'was' if removed == 1 else 'were'} not data",
            "drop_duplicates": f"Removed {n(removed, 'row')} that appeared twice",
            "trim_whitespace": f"Removed extra spaces in {n(changed, 'value')}",
            "replace": f"Made {n(changed, 'value')} empty (a code for 'no value')",
            "snake_case": f"Simplified {n(changed, 'column name')}",
            "parse_numbers": f"Read {n(changed, 'value')} as numbers",
            "rename": "Renamed columns",
        }.get(a)
        if a in ("type_cast", "load_typed"):   # typing: values that could not be read are findings
            continue
        out.append(what or f"{a}: {n(removed, 'row')} removed, {n(changed, 'value')} changed")
    return out
