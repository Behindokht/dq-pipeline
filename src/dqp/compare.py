"""Compare a run with an earlier one.

Every successful run writes state.json: what the cleaned tables looked like (rows,
columns, types, empty shares, ranges) and how each check ended. The next run reads
it before anything is overwritten and lists what changed: a table or column that
appeared or went, a type that changed, a row count or empty share that moved more
than the config allows, dates that moved back, checks that got worse.

By default the differences are only reported (report section, comparison.json, run
log). With comparison: as_checks: true they also become WARN checks after cleaning,
so they count towards the verdict. A pinned schema (dqp pin-schema) is always a
check: the person asked for those columns and types.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from dqp.validation.checks import CheckResult

STATE_VERSION = 1
STATE_FILE = "state.json"
WORSE = {"PASS": 0, "INFO": 0, "WARN": 1, "FAIL": 2, "ERROR": 2}


# ---------------------------------------------------------------- state of one run

def _column_state(cp: dict) -> dict:
    out = {"type": cp.get("inferred_type"), "null_share": cp.get("null_share"),
           "distinct": cp.get("distinct_values")}
    if cp.get("date"):
        out["first"], out["last"] = cp["date"].get("min"), cp["date"].get("max")
    if cp.get("numeric"):
        out["min"], out["max"] = cp["numeric"].get("min"), cp["numeric"].get("max")
    return out


def run_state(log: dict, stg_profiles: dict, checks: dict) -> dict:
    """What the cleaned data looked like in this run, for the next run to compare with."""
    return {
        "state_version": STATE_VERSION,
        "dataset": log["dataset"],
        "run_id": log["run_id"],
        "finished_at": log.get("finished_at") or log.get("started_at"),
        "config_sha256": log["config_sha256"],
        "dqp_version": log["dqp_version"],
        "inputs": {ld["table"]: {"rows": ld["rows"], "sha256": ld["sha256"]}
                   for ld in log["loads"] if ld.get("table")},
        "tables": {t: {"rows": p["rows"],
                       "columns": {c: _column_state(cp) for c, cp in p["columns_profile"].items()}}
                   for t, p in stg_profiles.items()},
        "checks": {cid: c["status"] for cid, c in checks.items() if c["origin"] != "comparison"},
        "verdict": (log.get("validation") or {}).get("status"),
    }


def load_state(path: str | Path) -> dict:
    """Read state.json from a run folder or from the file itself."""
    path = Path(path)
    file = path / STATE_FILE if path.is_dir() else path
    if not file.exists():
        raise FileNotFoundError(f"no earlier run to compare with at {path}: {file.name} not found "
                                f"(it is written by every successful run of this version)")
    try:
        state = json.loads(file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{file} is not a run state file: {exc}") from exc
    if not isinstance(state, dict) or "tables" not in state or "state_version" not in state:
        raise ValueError(f"{file} is not a run state file (written as state.json by dqp run)")
    if state["state_version"] > STATE_VERSION:
        raise ValueError(f"{file} was written by a newer dq-pipeline; update dqp to compare with it")
    return state


def find_baseline(baseline, out_dir: Path, dataset: str) -> tuple[dict | None, str]:
    """The earlier run to compare with, and a sentence on which one (or why none)."""
    if baseline == "none":
        return None, "comparison switched off (comparison: baseline: none)"
    if baseline == "previous":
        file = out_dir / STATE_FILE
        if not file.exists():
            return None, "no earlier run in this output folder: this run is the first to compare with"
        state = load_state(file)
    else:
        state = load_state(baseline)
    if state.get("dataset") != dataset:
        return None, (f"the earlier run is of dataset {state.get('dataset')!r}, not {dataset!r}: "
                      f"not compared")
    return state, f"compared with run {state['run_id']} of {state.get('finished_at') or 'an unknown time'}"


# ---------------------------------------------------------------- what changed

def _f(level: str, kind: str, table: str | None, text: str, column: str | None = None,
       values: bool = False) -> dict:
    """One difference. level: warn (worth a look) or change (for the record).
    values: the text shows data values, so a value-free report leaves it out."""
    return {"level": level, "kind": kind, "table": table, "column": column, "text": text, "values": values}


def _share(x) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def compare(before: dict, after: dict, row_change: float = 0.2, null_rise: float = 0.1) -> dict:
    out: list[dict] = []
    notes: list[str] = []

    same_inputs = before.get("inputs") == after["inputs"]
    same_config = before.get("config_sha256") == after["config_sha256"]
    if same_inputs:
        notes.append("the input files are the same as in the earlier run")
    else:
        changed = sorted(t for t in after["inputs"]
                         if (before.get("inputs") or {}).get(t, {}).get("sha256") != after["inputs"][t]["sha256"])
        notes.append("input files that changed since the earlier run: " + (", ".join(changed) or "none"))
    if not same_config:
        notes.append("the config changed since the earlier run, so some differences may come from the settings")

    b_tables, a_tables = before["tables"], after["tables"]
    for t in sorted(set(b_tables) - set(a_tables)):
        out.append(_f("warn", "table_removed", t, f"table {t} was in the earlier run and is gone now"))
    for t in sorted(set(a_tables) - set(b_tables)):
        out.append(_f("change", "table_added", t, f"table {t} is new ({a_tables[t]['rows']:,} rows)"))

    for t in sorted(set(a_tables) & set(b_tables)):
        b, a = b_tables[t], a_tables[t]
        rb, ra = b["rows"], a["rows"]
        if ra != rb:
            moved = abs(ra - rb) / max(rb, 1)
            level = "warn" if moved > row_change else "change"
            out.append(_f(level, "rows", t, f"rows went from {rb:,} to {ra:,} ({(ra - rb) / max(rb, 1):+.1%})"
                          + (f", more than the {row_change:.0%} allowed" if level == "warn" else "")))
        for c in sorted(set(b["columns"]) - set(a["columns"])):
            out.append(_f("warn", "column_removed", t, f"column {c} is gone", c))
        for c in sorted(set(a["columns"]) - set(b["columns"])):
            out.append(_f("change", "column_added", t, f"column {c} is new ({a['columns'][c]['type']})", c))
        for c in sorted(set(a["columns"]) & set(b["columns"])):
            cb, ca = b["columns"][c], a["columns"][c]
            if cb["type"] != ca["type"]:
                out.append(_f("warn", "type_changed", t, f"column {c} was read as {cb['type']}, now as {ca['type']}", c))
            nb, na = cb.get("null_share"), ca.get("null_share")
            if nb is not None and na is not None and na - nb > null_rise:
                out.append(_f("warn", "nulls", t, f"empty values in {c} rose from {_share(nb)} to {_share(na)}, "
                                                  f"more than the {null_rise * 100:g} points allowed", c))
            if cb.get("last") and ca.get("last") and cb["type"] == ca["type"] == "date":
                if ca["last"] < cb["last"]:
                    out.append(_f("warn", "dates", t, f"the latest date in {c} moved back from {cb['last']} to "
                                                      f"{ca['last']}", c))
                elif ca["last"] > cb["last"]:
                    out.append(_f("change", "dates", t, f"{c} now runs to {ca['last']} (was {cb['last']})", c))
                if ca.get("first") and cb.get("first") and ca["first"] > cb["first"]:
                    out.append(_f("warn", "dates", t, f"the earliest date in {c} moved from {cb['first']} to "
                                                      f"{ca['first']}: older rows are missing now", c))
            ranges = (cb.get("min"), ca.get("min"), cb.get("max"), ca.get("max"))
            if (cb["type"] == ca["type"] == "numeric" and None not in ranges
                    and (ca["min"] < cb["min"] or ca["max"] > cb["max"])):
                out.append(_f("change", "range", t, f"{c} now ranges {_num(ca['min'])} to {_num(ca['max'])} "
                                                        f"(was {_num(cb['min'])} to {_num(cb['max'])})", c, values=True))

    for cid in sorted(set(after["checks"]) & set(before.get("checks") or {})):
        sb, sa = before["checks"][cid], after["checks"][cid]
        if WORSE[sa] > WORSE[sb]:
            out.append(_f("warn", "check_worse", _table_of(cid), f"check {cid} was {sb}, now {sa}"))
        elif WORSE[sa] < WORSE[sb]:
            out.append(_f("change", "check_better", _table_of(cid), f"check {cid} was {sb}, now {sa}"))
    for cid in sorted(set(after["checks"]) - set(before.get("checks") or {})):
        if WORSE[after["checks"][cid]]:
            out.append(_f("change", "check_new", _table_of(cid), f"new check {cid}: {after['checks'][cid]}"))

    return {"baseline": {k: before.get(k) for k in ("run_id", "finished_at", "dqp_version", "config_sha256")},
            "notes": notes, "findings": out,
            "counts": {lvl: sum(f["level"] == lvl for f in out) for lvl in ("warn", "change")},
            "thresholds": {"row_change": row_change, "null_rise": null_rise}}


def _num(x) -> str:
    return f"{x:,.0f}" if float(x).is_integer() else f"{x:,.4g}"


def _table_of(check_id: str) -> str:
    return check_id.split(".")[1] if check_id.count(".") >= 2 else ""


def drift_checks(comparison: dict, tables: list[str]) -> list[CheckResult]:
    """One WARN check per cleaned table: nothing changed beyond the allowed limits."""
    results = []
    for t in tables:
        found = [f for f in comparison["findings"] if f["level"] == "warn"
                 and (f["table"] == t or f["table"] == t.removeprefix("stg_"))]
        r = CheckResult(check_id="", table=t, name="no unexpected change since the earlier run",
                        origin="comparison", kind="drift", severity="warn", stage="staging",
                        failing=len(found), checked=None,
                        detail=("; ".join(f["text"] for f in found[:3]) + (" ..." if len(found) > 3 else ""))
                        if found else f"compared with run {comparison['baseline']['run_id']}",
                        examples=[{"change": f["text"]} for f in found[:5] if not f["values"]])
        results.append(r.settle())
    for f in comparison["findings"]:
        if f["kind"] == "table_removed":
            r = CheckResult(check_id="", table=f["table"], name="table still produced", origin="comparison",
                            kind="drift", severity="warn", stage="staging", failing=1, detail=f["text"])
            results.append(r.settle())
    return results


# ---------------------------------------------------------------- pinned schema

def pin_schema(state: dict) -> dict:
    """The columns and types of the cleaned tables, to be kept from now on."""
    return {"dataset": state["dataset"], "pinned_from_run": state["run_id"],
            "tables": {t: {c: cs["type"] for c, cs in ts["columns"].items()}
                       for t, ts in state["tables"].items()}}


def write_schema(state: dict, path: Path) -> Path:
    head = (f"# Columns and types of {state['dataset']}, pinned from run {state['run_id']}.\n"
            "# Each run checks its cleaned tables against this file: a missing column or a changed type FAILs,\n"
            "# a new column WARNs. Edit it by hand, or pin again with: dqp pin-schema <config>\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(head + yaml.safe_dump(pin_schema(state), sort_keys=False, allow_unicode=True), encoding="utf-8")
    return path


def load_schema(path: str | Path) -> dict:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"pinned schema {path} not found; write it with: dqp pin-schema <config>")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("tables"), dict):
        raise ValueError(f"{path} is not a pinned schema: it needs a 'tables:' section")
    for t, cols in data["tables"].items():
        if not isinstance(cols, dict):
            raise ValueError(f"{path}: table {t} needs 'column: type' lines")
    return data


def schema_checks(schema: dict, stg_profiles: dict) -> list[CheckResult]:
    results = []
    for t, pinned in schema["tables"].items():
        prof = stg_profiles.get(t)
        if prof is None:
            r = CheckResult(check_id="", table=t, name="columns and types as pinned", origin="comparison",
                            kind="schema", severity="fail", stage="staging", failing=1,
                            detail=f"pinned table {t} was not produced by this run")
            results.append(r.settle())
            continue
        now = {c: cp.get("inferred_type") for c, cp in prof["columns_profile"].items()}
        problems = [f"{c} is missing" for c in pinned if c not in now]
        problems += [f"{c} was {pinned[c]}, now {now[c]}" for c in pinned if c in now and now[c] != pinned[c]]
        r = CheckResult(check_id="", table=t, name="columns and types as pinned", origin="comparison",
                        kind="schema", severity="fail", stage="staging", failing=len(problems), checked=len(pinned),
                        detail="; ".join(problems) if problems else f"{len(pinned)} pinned columns, all present "
                                                                     f"with their pinned type",
                        examples=[{"column": p} for p in problems[:5]])
        results.append(r.settle())
        extra = [c for c in now if c not in pinned]
        r = CheckResult(check_id="", table=t, name="no columns beyond the pinned ones", origin="comparison",
                        kind="schema", severity="warn", stage="staging", failing=len(extra), checked=len(now),
                        detail=("new: " + ", ".join(extra)) if extra else "none")
        results.append(r.settle())
    return results
