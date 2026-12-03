"""The proposals as a YAML config a person can read: detected settings active,
suggestions commented out with the reason, cleaning steps waiting for a reason."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from dqp.config import CONFIG_VERSION, DatasetConfig
from dqp.init.detect import InitError
from dqp.init.suggest import Analysis, Suggestion, analyse
from dqp.profiling.profiler import days_text


def build_config(path: str | Path, name: str | None = None) -> tuple[str, list[str]]:
    """Return (config text, notes). The config is validated and loaded once before
    it is returned, so the person gets a file that runs."""
    an = analyse(path, name)
    text = _render(an)
    # the written file must load as written, apart from a question left for the person
    check = yaml.safe_load(text)
    if check.get("profiling", {}).get("date_order") == "?":
        check["profiling"]["date_order"] = "day_first"
    DatasetConfig.model_validate(check)
    if an.ambiguous_dates:
        an.notes.append(f"dates in {', '.join(an.ambiguous_dates)} could be day first or month first: "
                        f"answer date_order in the config before running")
    return text, an.notes


def _render(an: Analysis) -> str:
    filename = an.label
    out = [
        f"# Starter config written by `dqp init` for {filename}.",
        "# Active settings were detected from the file; check them once.",
        "# Lines starting with '#' are suggestions: uncomment the ones you agree with.",
        "# Cleaning steps need a reason in your own words: it goes into the cleaning log.",
        "",
        f"config_version: {CONFIG_VERSION}     # the settings format; lets a newer dqp say if it changed",
        yaml.safe_dump({"dataset": an.dataset, "description": f"TODO: what {filename} contains and where it comes from"},
                       sort_keys=False, allow_unicode=True).rstrip(),
        "",
        "# header_rows count from 0, so header_rows: 3 is the 4th row as Excel shows it."
        if an.source["type"] != "csv" else "# Detected from the first lines of the file.",
        *(["# na_values: cells holding exactly one of these are read as empty, in every column of the file."]
          if an.source.get("na_values") else []),
        yaml.safe_dump({"sources": [an.source]}, sort_keys=False, allow_unicode=True).rstrip(),
        *(["# Hidden in the workbook, so left out. To read one, add its line under sheets above:"]
          + ["#   - " + yaml.safe_dump(h, default_flow_style=True, sort_keys=False, allow_unicode=True).strip()
             for h in an.hidden_sheets] if an.hidden_sheets else []),
        "",
        *_profiling_block(an),
    ]
    def by(sec: str) -> list[Suggestion]:
        return [s for s in an.suggestions if s.section == sec]

    if by("text_columns"):
        out.append("# IDs and codes that look numeric; keep them as text so 001 and C123 are not judged as numbers:")
        out.append("# text_columns:")
        out += [f"#   {s.table}: {_flow(s.config)}" for s in by("text_columns")]
        out.append("")

    out.append("# ------------------------------------------------------------------ cleaning")
    steps = by("cleaning")
    if steps:
        out.append("# cleaning:")
        for table in dict.fromkeys(s.table for s in steps):
            out.append(f"#   {table}:")
            for s in (s for s in steps if s.table == table):
                out += ["#" + line[1:] for line in _step_lines(s)]
    else:
        out.append("# No cleaning suggested: no footer rows, duplicates or odd column names found.")
    out.append("")

    out.append("# ------------------------------------------------------------------ validation")
    out.append("# Suggested by the current data: keep only rules that must ALWAYS hold.")
    out.append("# Column names assume the cleaning steps above are used.")
    out.append("# validation:")
    if by("generic"):
        out.append("#   generic:")
        for s in by("generic"):
            (k, v), = s.config.items()
            out.append(f"#     {k}: {v}      # {s.note.split(':')[0]}")
    if by("rules"):
        out.append("#   rules:")
        for s in by("rules"):
            (k, v), = s.config.items()
            out += [f"#     - table: {s.table}", f"#       {k}: {_inline(v)}"]
    out.append("")
    out.append("summary:\n  provider: auto            # an LLM if an API key is set, else the built-in template")
    out.append("")
    out.append("# Each run is compared with the previous one (docs/guide.md: Comparing runs). To make changes beyond\n"
               "# the limits count as warnings, or to check a schema pinned with `dqp pin-schema <this file>`:\n"
               f"# comparison: {{as_checks: true, row_change: 0.2, null_rise: 0.1, "
               f"schema_file: {an.dataset}.schema.yaml}}")
    return "\n".join(out) + "\n"


def _profiling_block(an: Analysis) -> list[str]:
    """The questions about dates: day or month first, and which weekdays have no rows."""
    lines = []
    if an.ambiguous_dates:
        ex = an.date_example() or "01/02/2026"
        lines += ["# Every date in " + ", ".join(an.ambiguous_dates) + " has day and month 12 or less, so the values do",
                  f"# not say whether {ex} is day/month or month/day. Answer it (the file does not load until then):",
                  "#   day_first   (day/month, e.g. the Netherlands, UK)   or   month_first   (month/day, e.g. the US)"]
    closed = an.closed_days if an.closed_days is not None else an.detected_closed_days
    if closed and closed != "none":
        days = days_text(closed)
        lines += [f"# No rows on any {days} in the file: counted as closed days, not as gaps. If {days} should",
                  "# have rows (a feed that also runs then), write closed_days: none, so a missing day is a gap."]
    if not lines and not an.date_order:
        return []
    out = [*lines, "profiling:"]
    if an.ambiguous_dates or an.date_order:
        out.append(f"  date_order: '{an.date_order or '?'}'")
    if closed:
        out.append(f"  closed_days: {closed if closed == 'none' else '[' + ', '.join(closed) + ']'}")
    return [*out, ""]


def _step_lines(s: Suggestion) -> list[str]:
    (kind, v), = s.config.items()
    if isinstance(v, dict) and kind != "rename":
        lines = [f"    - {kind}:".ljust(39) + f"# {s.note}"]
        for k, x in v.items():
            if k == "reason" and not x:
                x = {"drop_rows": "TODO: why these rows are not data (totals of other rows?)" if "totals row" in s.note
                     else "TODO: why these rows are not data (footer notes?)",
                     "replace": "TODO: why these values mean missing (the documentation of the source?)",
                     }.get(kind, "TODO: why a repeated row is a mistake here")
            if k == "decimal" and x == "?":
                lines.append("        decimal: '?'                 # TODO: '.' or ','? " + s.needs_choice)
                continue
            if k == "decimal":
                lines.append(f"        decimal: '{x}'")
                continue
            lines.append(f"        {k}: {_inline(x)}")
        return lines
    return [f"    - {kind}: {_inline(v)}".ljust(39) + f"# {s.note}"]


def _inline(v) -> str:
    return yaml.safe_dump(v, default_flow_style=True, allow_unicode=True, width=10**6).strip().removesuffix("\n...")


def _yaml_scalar(name: str) -> str:
    """A column name as a YAML scalar: bare when that is safe, quoted otherwise."""
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else yaml.safe_dump(name).strip().removesuffix("\n...")


def _flow(items: list[str]) -> str:
    return "[" + ", ".join(_yaml_scalar(i) for i in items) + "]"


def write_config(path: str | Path, out: str | Path | None = None, name: str | None = None,
                 force: bool = False) -> tuple[Path, list[str]]:
    text, notes = build_config(path, name)
    dataset = yaml.safe_load(text)["dataset"]
    target = Path(out) if out else (Path("configs") if Path("configs").is_dir() else Path(".")) / f"{dataset}.yaml"
    if target.exists() and not force:
        raise InitError(f"{target} already exists; pass --force to overwrite it or --out to choose another file")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target, notes
