"""Profile the file once and propose: which columns are text, which cleaning steps and
which rules fit what the data shows. A proposal only; the person decides."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from dqp import hosted
from dqp.config import CONFIG_VERSION, DatasetConfig, slugify
from dqp.connectors import load_source
from dqp.init.detect import ID_NAME, InitError, detect_csv, detect_excel, detect_type
from dqp.profiling import ProfileSettings, profile_table
from dqp.sql import ident, ident_if_needed
from dqp.sql import text as text_lit

SUGGESTED_REASON = " (reason suggested by dq-pipeline, accepted)"
UNIT = {"daily": "day", "weekly": "week", "monthly": "month", "quarterly": "quarter", "annual": "year"}


@dataclass
class Suggestion:
    """One proposal for the config. `config` is exactly what goes into the YAML:
    a list of column names (text_columns), one cleaning step, one rule, or
    {check: setting} (generic). `note` says in plain words why it is proposed."""
    section: str                 # text_columns | cleaning | rules | generic
    table: str                   # table name as the config uses it ('' for generic)
    config: object
    note: str = ""
    needs_reason: bool = False   # a person has to write the reason (cleaning steps that remove rows)
    needs_choice: str = ""       # a question the data cannot answer, e.g. which mark is the decimal mark
    subject: str = ""            # the column as in the file, when one table gets a step of one kind per column

    @property
    def default_reason(self) -> str:
        """A reason to start from, for steps that need one. The person can keep it or
        write their own; a kept one is marked in the log (SUGGESTED_REASON)."""
        if not self.needs_reason:
            return ""
        kind, v = next(iter(self.config.items()))
        if kind == "drop_rows":
            return ("totals of other rows: counted again they would double the numbers" if "totals row" in self.note
                    else "the rows under the data are notes, not data")
        if kind == "drop_duplicates":
            return "exact copies of another row: each record is counted once"
        if kind == "replace":
            return f"{', '.join(map(str, v['values']))} stands for 'no value' in this column, not a real number"
        return "suggested from what the file shows"

    @property
    def id(self) -> str:
        digest = hashlib.sha1(yaml.safe_dump(self.config, sort_keys=True).encode()).hexdigest()[:8]
        return f"{self.section}:{self.table}:{digest}"


@dataclass
class Analysis:
    dataset: str
    source: dict                 # the source block of the config (the sheet link for Google Sheets)
    local_path: Path             # the file that was read (the downloaded copy for Google Sheets)
    label: str                   # how to name the input in text: 'sales.csv', 'the Google Sheet'
    notes: list[str]
    profiles: dict               # raw table -> profile
    suggestions: list[Suggestion] = field(default_factory=list)
    final_names: dict = field(default_factory=dict)   # raw table -> {column: name after suggested cleaning}
    date_order: str | None = None                     # day_first | month_first, once a person said so
    hidden_sheets: list = field(default_factory=list) # sheet specs left out because hidden in the workbook
    closed_days: str | list | None = None             # None: as detected; "none"; or ["Sun", ...] a person set

    @property
    def detected_closed_days(self) -> list[str] | None:
        """The weekdays without rows, when every daily date column agrees on them."""
        found = {tuple(cp["date"]["closed_days"]) for p in self.profiles.values()
                 for cp in p["columns_profile"].values() if (cp.get("date") or {}).get("closed_days")}
        return list(next(iter(found))) if len(found) == 1 else None

    @property
    def ambiguous_dates(self) -> list[str]:
        """Date columns whose values do not tell day from month (01/02/2026, no day above 12)."""
        return [f"{t.removeprefix('raw_')}.{c}" for t, p in self.profiles.items()
                for c, cp in p["columns_profile"].items() if (cp.get("date") or {}).get("ambiguous_day_month")]

    def date_example(self) -> str:
        for p in self.profiles.values():
            for cp in p["columns_profile"].values():
                if (cp.get("date") or {}).get("ambiguous_day_month"):
                    return str(cp["date"].get("example") or cp["date"]["min"])
        return ""

    def config(self, accepted: list[Suggestion] | None = None, description: str | None = None) -> dict:
        """The config as a dict, with the given suggestions switched on."""
        cfg: dict = {"config_version": CONFIG_VERSION, "dataset": self.dataset}
        if description:
            cfg["description"] = description
        cfg["sources"] = [self.source]
        if self.date_order or self.ambiguous_dates:
            cfg["profiling"] = {"date_order": self.date_order or "?"}   # '?': not answered yet, does not load
        closed = self.closed_days if self.closed_days is not None else self.detected_closed_days
        if closed:                     # stated, so next month's file is not guessed again
            cfg.setdefault("profiling", {})["closed_days"] = closed
        for s in accepted or []:
            if s.section == "text_columns":
                cfg.setdefault("text_columns", {}).setdefault(s.table, []).extend(s.config)
            elif s.section == "cleaning":
                cfg.setdefault("cleaning", {}).setdefault(s.table, []).append(s.config)
            elif s.section == "rules":
                cfg.setdefault("validation", {}).setdefault("rules", []).append({"table": s.table, **s.config})
            elif s.section == "generic":
                cfg.setdefault("validation", {}).setdefault("generic", {}).update(s.config)
        return cfg


def analyse(path: str | Path, name: str | None = None, download_dir: str | Path = "data/downloads") -> Analysis:
    """Read a file (or a Google Sheets link), detect how it is laid out, profile it
    and propose text columns, cleaning steps and rules. Nothing is written."""
    sheet_url = str(path) if str(path).startswith("https://docs.google.com/spreadsheets/") else None
    if sheet_url:
        from dqp.connectors.gsheet import GSheetError, fetch
        try:
            p, fetched = fetch(sheet_url, Path(download_dir))
        except GSheetError as exc:
            raise InitError(str(exc)) from None
        title = name or "google_sheet"
    else:
        p, fetched = Path(path), []
        if hosted.active():                # a typed path must not reach the server's own files
            hosted.check_path(p, "the file")
        if not p.is_file():
            raise InitError(f"file not found: {p}")
        title = None
    ftype = detect_type(p)
    dataset = name or title or slugify(re.sub(r"(\.[A-Za-z0-9]+)+$", "", p.name)) or "dataset"
    if not re.match(r"^[a-z]", dataset):
        dataset = "d_" + dataset
    src_name = dataset[:40]
    notes: list[str] = fetched + [f"{p.name}: read as {ftype}"]

    hidden_sheets: list = []
    if ftype == "csv":
        settings = detect_csv(p)
        csv_notes = settings.pop("_notes", [])
        source = {"name": src_name, "type": "csv", "path": str(path), **settings}
        notes.append(f"delimiter {settings['delimiter']!r}, encoding {settings['encoding']}, "
                     f"header {'yes' if settings['header'] else 'no'}")
        notes += csv_notes
    else:
        all_specs, sheet_notes = detect_excel(p)
        notes += sheet_notes
        specs = [s for s in all_specs if not s["hidden"]]
        hidden_sheets = [{"sheet": s["sheet"], "header_rows": s["header_rows"]} for s in all_specs if s["hidden"]]
        markers = sorted({m for s in specs for m in s["na_values"]})
        source = {"name": src_name, "type": "excel", "path": str(p if sheet_url else path),
                  "sheets": [{"sheet": s["sheet"], "header_rows": s["header_rows"]} for s in specs]}
        if markers:
            source["na_values"] = markers

    an = Analysis(dataset, source, p, "the Google Sheet" if sheet_url else p.name, notes, {})
    an.hidden_sheets = hidden_sheets
    an.profiles = profile_source(an.source, dataset, notes)
    if sheet_url:                                          # the config names the sheet, not the copy
        an.source = {"name": src_name, "type": "gsheet", "url": sheet_url,
                     **{k: v for k, v in source.items() if k in ("sheets", "na_values")}}
    an.suggestions, an.final_names = suggest(an.profiles)
    return an


def profile_source(source: dict, dataset: str, notes: list[str] | None = None,
                   date_order: str | None = None, closed_days: str | list | None = None) -> dict:
    """Load one source block (csv or excel) into memory and profile its tables."""
    cfg = DatasetConfig.model_validate({"dataset": dataset, "sources": [source]})   # fails loudly if init got it wrong
    con = hosted.connect()
    try:
        loads = load_source(cfg.sources[0], con)
        settings = ProfileSettings(date_order=date_order, closed_days=closed_days or "auto")
        profiles = {ld.table: profile_table(con, ld.table, settings) for ld in loads if ld.table}
        for t, prof in profiles.items():
            _footer_facts(con, t, prof)
            _totals_facts(con, t, prof)
            _number_facts(con, t, prof)
    finally:
        con.close()
    if notes is not None:
        notes += [f"{ld.table}: {ld.rows:,} rows x {ld.columns} columns" for ld in loads if ld.table]
        notes += [f"{ld.table}: the file has a header but no data rows; nothing to check until rows are added"
                  for ld in loads if ld.table and ld.rows == 0]
    return profiles


def _footer_facts(con, table: str, prof: dict) -> None:
    """For a table with footer rows under the data: which rows they are and how many
    empty and unreadable values they hold per column, so rules can be suggested for
    the data without them."""
    col = _footer_column(prof)
    if not col:
        return
    rows = sorted({e["row"] for e in prof["columns_profile"][col]["nonconforming_examples"]})
    cols = list(prof["columns_profile"])
    sel = ", ".join(f"COUNT(*) FILTER (WHERE {ident(c)} IS NULL OR trim({ident(c)}) = '')" for c in cols)
    counts = con.execute(f"SELECT {sel} FROM {ident(table)} WHERE rowid + 1 IN ({', '.join(map(str, rows))})"
                         ).fetchall()[0]
    prof["footer"] = {"column": col, "rows": rows, "nulls": dict(zip(cols, counts, strict=True)),
                      "nonconforming": {c: sum(e["row"] in rows for e in p.get("nonconforming_examples", []))
                                        for c, p in prof["columns_profile"].items()}}


# a label that starts with one of these words: Total, Subtotal, Grand total, Totaal, Som, Summe ...
TOTALS = r"^\s*(grand\s*|eind)?(sub\s*)?(totals?|totaal|totalen|totale|sum|som|summe|gesamt|insgesamt)\b"


def _totals_facts(con, table: str, prof: dict, max_rows: int = 200_000) -> None:
    """Rows that add up other rows (Total, Subtotal, Totaal ...) in a text column. Counted
    as data, any sum over the column counts them twice. A candidate row must leave the
    other text columns empty, so a product called 'Total Gym' is not taken for a total.
    Where the numbers allow, says whether the row equals the sum of the rows it closes."""
    cols = prof["columns_profile"]
    footer = set(prof.get("footer", {}).get("rows", []))
    text = [c for c, p in cols.items() if p["inferred_type"] in ("text", "mixed")]
    best = None
    for c in text:
        others = [o for o in text if o != c]
        empty_others = " AND ".join(f"({ident(o)} IS NULL OR trim({ident(o)}) = '')" for o in others) or "TRUE"
        found = con.execute(
            f"SELECT rowid + 1, trim({ident(c)}) FROM {ident(table)} WHERE regexp_matches(lower({ident(c)}), "
            f"{text_lit(TOTALS)}) AND {empty_others} ORDER BY rowid").fetchall()
        found = [(r, v) for r, v in found if r not in footer]
        if found and (best is None or len(found) > len(best[1])):
            best = (c, found, others)
    if not best:
        return
    c, found, others = best
    totals = {"column": c, "rows": [r for r, _ in found], "examples": found[:3], "other_text": others, "matches": []}
    numeric = [n for n, p in cols.items() if p["inferred_type"] == "numeric"]
    if numeric and prof["rows"] <= max_rows:
        sel = ", ".join(f"TRY_CAST(trim({ident(n)}) AS DOUBLE)" for n in numeric)
        rows = con.execute(f"SELECT rowid + 1, {sel} FROM {ident(table)} ORDER BY rowid").fetchall()
        total_rows, start = set(totals["rows"]), 0
        for i, row in enumerate(rows):
            if row[0] not in total_rows:
                continue
            block = [r for r in rows[start:i] if r[0] not in total_rows and r[0] not in footer]
            data = [r for r in rows[:i] if r[0] not in total_rows and r[0] not in footer]
            for scope, part in (("the rows above it", data), ("the rows since the previous total", block)):
                same = [n for j, n in enumerate(numeric, 1) if row[j] is not None and part
                        and abs(sum(r[j] or 0 for r in part) - row[j]) <= 1e-6 * max(1.0, abs(row[j]))]
                if same:
                    totals["matches"].append({"row": row[0], "of": scope, "columns": same, "rows_summed": len(part)})
                    break
            start = i + 1
    prof["totals"] = totals


def _number_facts(con, table: str, prof: dict, sample: int = 5000) -> None:
    """Text columns (or number columns with unreadable values) that hold numbers written for
    people: € 1.234,50, 12%, (1200). The finding goes into the column's profile for suggest()."""
    from dqp.cleaning.numbers import detect

    skip = prof.get("footer", {}).get("rows", [])
    not_footer = f"AND rowid + 1 NOT IN ({', '.join(map(str, skip))})" if skip else ""
    for c, p in prof["columns_profile"].items():
        if _id_like(c) or not (p["inferred_type"] in ("text", "mixed")
                               or (p["inferred_type"] == "numeric" and p["nonconforming"])):
            continue
        vals = [r[0] for r in con.execute(
            f"SELECT DISTINCT trim({ident(c)}) FROM {ident(table)} WHERE trim({ident(c)}) <> '' {not_footer} "
            f"LIMIT {sample}").fetchall()]
        found = detect(vals)
        if found:
            p["number_format"] = found


def suggest(profiles: dict, skip: set[tuple[str, str]] | None = None) -> tuple[list[Suggestion], dict]:
    """Proposals from the profiles. Rules (and later cleaning steps) use the column
    names as they are after the proposed renaming steps; `skip` holds (table, kind)
    pairs for renaming steps a person turned down, so the names stay as they are."""
    skip = skip or set()
    out: list[Suggestion] = []

    # text columns: named like an ID or code, or numbers mixed with letter codes (85123A, C489449)
    for t, prof in profiles.items():
        cols = [c for c, p in prof["columns_profile"].items()
                if p["inferred_type"] in ("numeric", "mixed") and (_id_like(c) or _code_values(p))]
        if cols:
            out.append(Suggestion("text_columns", t.removeprefix("raw_"), cols,
                                  "IDs and codes that look numeric; kept as text so 001 and C123 are not judged as numbers"))
        long = [c for c, p in prof["columns_profile"].items() if c not in cols and (p.get("numeric") or {}).get("long_digits")]
        if long:
            ex = prof["columns_profile"][long[0]]["numeric"]["long_examples"][0]["value"]
            out.append(Suggestion("text_columns", t.removeprefix("raw_"), long,
                                  f"numbers with more than 15 digits (e.g. {ex}): almost always IDs, and a spreadsheet "
                                  f"keeps only 15 digits of a number; as text every digit stays"))

    final_names: dict[str, dict[str, str]] = {}
    for t, prof in profiles.items():
        short, cols = t.removeprefix("raw_"), prof["columns_profile"]
        names = {c: c for c in cols}
        date_col = prof["main_date_column"]
        if date_col and re.fullmatch(r"column_\d+", date_col) and "date" not in cols:
            out.append(Suggestion("cleaning", short, {"rename": {date_col: "date"}}, "the date column has no name in the file"))
            if (short, "rename") not in skip:
                names[date_col] = "date"
        tidy = _snake_map(list(names.values()))
        renamed = [(c, tidy[names[c]]) for c in cols if names[c] != tidy[names[c]]]
        if renamed:
            c0, n0 = renamed[0]
            out.append(Suggestion("cleaning", short, {"snake_case": True},
                                  f"column names in lower case with _ instead of spaces, e.g. {c0!r} becomes {n0} "
                                  f"({len(renamed)} column(s)); easier to use in other tools"))
            if (short, "snake_case") not in skip:
                names = {c: tidy[n] for c, n in names.items()}
        ws = [c for c, p in cols.items() if p["whitespace_values"]]
        if ws:
            out.append(Suggestion("cleaning", short, {"trim_whitespace": True},
                                  f"values with extra spaces at the start or end, e.g. in {ws[0]!r}"))
        tot = prof.get("totals")
        if tot:
            col = names[tot["column"]]
            ex_row, ex_val = tot["examples"][0]
            checked = tot["matches"][:2]
            note = (f"{len(tot['rows'])} totals row(s), e.g. row {ex_row}: {ex_val!r}; as data they count twice in any sum"
                    + "".join(f"; row {m['row']} equals the sum of {m['of']} ({m['rows_summed']} rows) in "
                              f"{', '.join(names[n] for n in m['columns'])}" for m in checked))
            empty = " AND ".join(f"{ident_if_needed(names[o])} IS NULL" for o in tot["other_text"])
            where = f"regexp_matches(lower({ident_if_needed(col)}), {text_lit(TOTALS)})" + (f" AND {empty}" if empty else "")
            out.append(Suggestion("cleaning", short, {"drop_rows": {"where": where, "reason": ""}}, note,
                                  needs_reason=True))
        footer_col = _footer_column(prof)
        if footer_col:
            ex = cols[footer_col]["nonconforming_examples"][0]
            out.append(Suggestion("cleaning", short,
                                  {"drop_rows": {"where": f"{ident_if_needed(names[footer_col])} IS NULL", "reason": ""}},
                                  f"rows under the data that are not data, e.g. row {ex['row']}: {str(ex['value'])[:40]!r}",
                                  needs_reason=True))
        dups = prof["duplicate_rows"]
        if ws and (short, "trim_whitespace") not in skip:          # copies once the spaces are gone count too
            dups = max(dups, prof.get("duplicate_rows_trimmed", 0))
        if dups:
            out.append(Suggestion("cleaning", short, {"drop_duplicates": {"reason": ""}},
                                  f"{dups} row(s) are exact copies of another row"
                                  + (" once extra spaces are removed" if dups > prof["duplicate_rows"] else ""),
                                  needs_reason=True))
        out += _number_suggestions(short, cols, names)
        for c, p in cols.items():
            code = (p.get("numeric") or {}).get("missing_code")
            if code:
                out.append(Suggestion(
                    "cleaning", short,
                    {"replace": {"column": names[c], "values": {f"{code['value']:g}": None}, "reason": ""}},
                    f"{names[c]}: {code['count']} value(s) are exactly {code['value']:g}, apart from every other "
                    f"value: probably a code for 'missing'; made empty, so sums and averages leave them out",
                    needs_reason=True, subject=c))
        final_names[t] = names

    for prof in profiles.values():
        d = prof["main_date_column"]
        if d and prof["columns_profile"][d]["date"]["duplicate_dates"] > prof["rows"] * 0.2:
            out.append(Suggestion("generic", "", {"no_duplicate_dates": "off"},
                                  "many rows per date: looks like transactions, so a repeated date is normal"))
            break
    for prof in profiles.values():   # events (orders, games) on some days only: gaps are no warning
        d = prof["main_date_column"]
        info = prof["columns_profile"][d]["date"] if d else {}
        missing, expected = info.get("missing_periods") or 0, info.get("expected_periods") or 0
        if info.get("duplicate_dates", 0) > prof["rows"] * 0.2 and expected and missing > 0.3 * expected:
            out.append(Suggestion("generic", "", {"no_missing_periods": "info"},
                                  f"{d}: {missing:,} of {expected:,} {info['frequency']} periods have no rows; with "
                                  f"many rows on the other days these look like events (orders, games, seasons), "
                                  f"not a series with holes: the gaps are still listed, as a note, not a warning"))
            break

    for t, prof in profiles.items():
        short, cols, names = t.removeprefix("raw_"), prof["columns_profile"], final_names[t]
        d = prof["main_date_column"]
        if d:
            info = cols[d]["date"]
            if not info["duplicate_dates"]:
                out.append(Suggestion("rules", short, {"unique": [names[d]]}, f"one row per {names[d]}"))
            # the date order decides the periods: no coverage rule until a person said which it is
            if info["frequency"] not in ("unknown", "irregular") and not info.get("missing_periods") \
                    and info.get("date_order_from") != "default":
                out.append(Suggestion("rules", short,
                                      {"date_coverage": {"column": names[d], "start": str(info["min"]), "no_gaps": True}},
                                      f"every {UNIT.get(info['frequency'], info['frequency'] + ' period')} from {info['min']} has rows"))
        nonneg = [c for c, p in cols.items() if p.get("numeric") and p["numeric"]["count"]
                  and p["numeric"]["min"] >= 0 and not _id_like(c)][:3]
        for c in nonneg:
            out.append(Suggestion("rules", short, {"expr": f"{ident_if_needed(names[c])} >= 0"}, f"{names[c]} is never below zero"))
        # never empty today, and nothing unreadable (unreadable values are empty after typing);
        # footer rows do not count when the step that sets them aside is used
        foot = prof.get("footer") if (short, "drop_rows") not in skip else None
        nulls = {c: p["nulls"] - (foot["nulls"][c] if foot else 0) for c, p in cols.items()}
        bad = {c: p["nonconforming"] - (foot["nonconforming"][c] if foot else 0) for c, p in cols.items()}
        full = [names[c] for c, p in cols.items() if nulls[c] == 0 and bad[c] == 0
                and p["inferred_type"] != "empty" and not (p["inferred_type"] in ("numeric", "mixed")
                and (_id_like(c) or _code_values(p)))
                and not (p.get("numeric") or {}).get("missing_code")][:3]   # empty once the code is replaced
        if full:
            out.append(Suggestion("rules", short, {"not_null": full}, f"{', '.join(full)}: always filled in"))
    return out, final_names


def _number_suggestions(short: str, cols: dict, names: dict) -> list[Suggestion]:
    """One parse_numbers step per decimal mark; columns whose mark the values do not show
    get a step of their own with the question."""
    found = {c: p["number_format"] for c, p in cols.items() if p.get("number_format")}
    out = []
    for mark in (".", ",", None):
        group = [c for c, f in found.items() if f["decimal"] == mark]
        if not group:
            continue
        ex = found[group[0]]["examples"][0]
        what = [w for w, k in (("currency signs", "currency"), ("%", "percent"), ("(brackets) for minus", "brackets"))
                if any(found[c][k] for c in group)]
        note = (f"numbers written as text, e.g. {ex!r} in {names[group[0]]}"
                + (f" ({', '.join(what)})" if what else "") + "; read as numbers, unreadable values are counted"
                + ("; 12% is read as 12" if any(found[c]["percent"] for c in group) else ""))
        question = ""
        if mark is None:
            question = (f"In {', '.join(names[c] for c in group)}, is {ex!r} one point two three four ('.' is the "
                        f"decimal mark) or one thousand two hundred thirty-four (',' is)? The values do not say.")
        out.append(Suggestion("cleaning", short,
                              {"parse_numbers": {"columns": [names[c] for c in group], "decimal": mark or "?"}},
                              note, needs_choice=question))
    return out


def _footer_column(prof: dict) -> str | None:
    """A date column (or mostly-date column) whose unreadable values all sit in the
    last rows of the table: the classic footer note under the data."""
    cols = prof["columns_profile"]
    cands = [prof["main_date_column"]] + [c for c, p in cols.items() if p.get("mixed_dominant_type") == "date"]
    for c in (x for x in cands if x):
        p = cols[c]
        n = p["nonconforming"]
        if n and n <= 5 and all(e["row"] > prof["rows"] - n - 2 for e in p["nonconforming_examples"]):
            return c
    return None


def _id_like(name: str) -> bool:
    """'Customer ID', 'invoice_no', 'StockCode' (camelCase is split first)."""
    return bool(ID_NAME.search(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)))


def _code_values(p: dict) -> bool:
    """Values that fail as numbers are codes, not notes or text: short letter+digit codes
    (85123A, C489449), or capitals and digits with separators ('PC 17599', 'A/5 21171',
    'STON/O2. 3101282', Canadian postcode 'T2P 2G8')."""
    ex = [str(e["value"]).strip() for e in p.get("nonconforming_examples", [])]
    return bool(ex) and all(re.fullmatch(r"[A-Za-z]{0,3}\d+[A-Za-z]{0,3}", v)
                            or (re.fullmatch(r"[A-Z0-9][A-Z0-9 ./\-]{1,23}", v) and re.search(r"\d", v))
                            for v in ex)


def _snake_map(columns: list[str]) -> dict[str, str]:
    from dqp.cleaning.staging import snake_map
    return snake_map(columns)
