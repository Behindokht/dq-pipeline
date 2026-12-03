"""Command line entry points:
    dqp gui                              open the step-by-step interface in the browser
    dqp init data/sales.xlsx             write a starter config for a data file
    dqp run configs/copper.yaml          run the pipeline
    dqp site --out site outputs/copper   build the GitHub Pages site from finished runs
    dqp export outputs/my_sales --format xlsx
                                         cleaned tables to csv / xlsx / parquet
    dqp snapshot outputs/thesis_assets --out snapshots/thesis_assets
                                         quality-only copy of a local run, for the site
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pydantic import ValidationError

from dqp import __version__
from dqp.pipeline import run


def _safe_output() -> None:
    """Column and check names can be in any script. On Windows, output that goes to a file
    or a pipe (a scheduled task's log) uses the ANSI code page, which cannot write Persian
    or Chinese: Python would stop with an error after the run. Files get UTF-8; a console
    that cannot show a character shows ? instead."""
    for stream in (sys.stdout, sys.stderr):
        enc = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        if enc in ("utf8", "utf8sig") or not hasattr(stream, "reconfigure"):
            continue
        try:
            if stream.isatty():
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    _safe_output()
    parser = argparse.ArgumentParser(prog="dqp", description="Generic data quality & insight pipeline")
    parser.add_argument("--version", action="version", version=f"dq-pipeline {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    run_cmd = sub.add_parser("run", help="run the pipeline for one or more dataset configs")
    run_cmd.add_argument("configs", nargs="+", help="path(s) to YAML config files")
    run_cmd.add_argument("--strict", action="store_true",
                         help="exit with code 2 if any check FAILs or ERRORs (for CI)")
    run_cmd.add_argument("-v", "--verbose", action="store_true",
                         help="also print profile highlights, and the full error details if a run fails")
    run_cmd.add_argument("--offline", action="store_true",
                         help="guarantee that nothing leaves this computer: every connection to the internet is "
                              "refused, no AI summary, no Google Sheets or downloads")
    run_cmd.add_argument("--compare-to", default=None, metavar="RUN",
                         help="compare with this earlier run (its output folder or state.json) instead of the "
                              "previous run in the output folder")
    cmp_cmd = sub.add_parser("compare", help="list what changed between two finished runs")
    cmp_cmd.add_argument("before", help="the earlier run: its output folder or state.json")
    cmp_cmd.add_argument("after", help="the later run: its output folder or state.json")
    cmp_cmd.add_argument("--row-change", type=float, default=0.2, help="allowed change in row counts (default 0.2)")
    cmp_cmd.add_argument("--null-rise", type=float, default=0.1,
                         help="allowed rise in a column's share of empty values (default 0.1)")
    pin_cmd = sub.add_parser("pin-schema", help="keep the columns and types of the last run: later runs FAIL "
                                                "when a column goes or changes type")
    pin_cmd.add_argument("config", help="the dataset's config; its last run must have finished")
    pin_cmd.add_argument("--out", default=None,
                         help="file to write (default: <dataset>.schema.yaml next to the config)")
    site_cmd = sub.add_parser("site", help="build the static site (GitHub Pages) from finished runs")
    site_cmd.add_argument("runs", nargs="+", help="output folders of finished runs, e.g. outputs/copper")
    site_cmd.add_argument("--out", default="site", help="folder to write the site to (default: site)")
    site_cmd.add_argument("--repo-url", default=None, help="link to the code, shown on the index page")
    snap_cmd = sub.add_parser("snapshot", help="copy a quality-only report of a local run for the site")
    snap_cmd.add_argument("run", help="output folder of a finished run, e.g. outputs/thesis_assets")
    snap_cmd.add_argument("--out", required=True, help="folder to write the snapshot to")
    exp_cmd = sub.add_parser("export", help="export the cleaned tables of a finished run")
    exp_cmd.add_argument("run", help="output folder of a finished run, e.g. outputs/my_sales")
    exp_cmd.add_argument("--format", default="csv", choices=["csv", "xlsx", "parquet"])
    exp_cmd.add_argument("--tables", default="all", choices=["all", "staging", "marts"],
                         help="staging tables, marts, or both (default)")
    exp_cmd.add_argument("--out", default=None, help="folder to write to (default: <run>/export)")
    exp_cmd.add_argument("--include-rejected", action="store_true", help="also export the rejected_ tables")
    exp_cmd.add_argument("--keep-row-numbers", action="store_true",
                         help="keep _row, the line number in the source file")
    exp_cmd.add_argument("--allow-failed", action="store_true",
                         help="export even if validation after cleaning failed")
    exp_cmd.add_argument("--escape-formulas", action="store_true",
                         help="CSV: put a ' in front of text that starts with = + - or @, so a "
                              "spreadsheet program cannot read it as a formula (changes those values)")
    init_cmd = sub.add_parser("init", help="write a starter config for a data file")
    init_cmd.add_argument("file", help="a CSV or Excel file")
    init_cmd.add_argument("--name", default=None, help="dataset name (default: from the file name)")
    init_cmd.add_argument("--out", default=None, help="config file to write (default: configs/<name>.yaml)")
    init_cmd.add_argument("--force", action="store_true", help="overwrite an existing config")
    init_cmd.add_argument("-v", "--verbose", action="store_true", help="show the full error details if it fails")
    ev_cmd = sub.add_parser("eval-summary", help="measure how a real model writes summaries under the checker")
    ev_cmd.add_argument("--provider", default="auto", choices=["auto", "anthropic", "openai", "gemini"])
    ev_cmd.add_argument("--model", default=None, help="model name (default per provider)")
    ev_cmd.add_argument("--base-url", default=None)
    ev_cmd.add_argument("--out", default="eval", help="folder for summary_eval.md and summary_eval.json")
    ev_cmd.add_argument("--pause", type=float, default=0, help="seconds between scenarios (per-minute limits)")
    ev_cmd.add_argument("-v", "--verbose", action="store_true", help="the full error details if it fails")
    gui_cmd = sub.add_parser("gui", help="open the step-by-step interface in the browser")
    gui_cmd.add_argument("--port", type=int, default=None, help="port to serve on (default 8501)")
    gui_cmd.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    gui_cmd.add_argument("--offline", action="store_true",
                         help="guarantee that nothing leaves this computer: the app cannot connect to the "
                              "internet at all (no AI summary, no Google Sheets)")
    gui_cmd.add_argument("--hosted", action="store_true",
                         help="for a public server: uploads up to 50 MB, SQL locked to each session's own "
                              "folder, no LLM key used, no browser window (see dqp/hosted.py)")
    args = parser.parse_args(argv)
    if args.command == "eval-summary":
        from dqp.config import SummaryConfig
        from dqp.summary.evaluate import evaluate, write
        from dqp.summary.llm import make_client
        summary = {k: v for k, v in {"provider": args.provider, "model": args.model,
                                     "base_url": args.base_url}.items() if v is not None}
        try:
            client, why = make_client(SummaryConfig(**summary))
            if client is None:
                raise ValueError(f"no model to evaluate: {why}")
            results = evaluate(summary, client, pause=args.pause)
        except Exception as exc:
            _fail("[failed] eval-summary", exc, args.verbose)
            return 1
        path = write(results, f"{client.provider}:{client.model}", Path(args.out))
        print(path.read_text(encoding="utf-8"))
        return 0

    if args.command == "compare":
        from dqp.compare import compare, load_state
        try:
            before, after = load_state(args.before), load_state(args.after)
        except (OSError, ValueError) as exc:
            print(f"[failed] {exc}", file=sys.stderr)
            return 1
        if before.get("dataset") != after.get("dataset"):
            print(f"note: comparing different datasets ({before.get('dataset')} and {after.get('dataset')})")
        _print_comparison(compare(before, after, args.row_change, args.null_rise), "")
        return 0
    if args.command == "pin-schema":
        from dqp.compare import load_state, write_schema
        from dqp.config import load_config
        try:
            config, _ = load_config(args.config)
            state = load_state(config.output_dir)
        except Exception as exc:
            _fail(f"[failed] {args.config}", exc, False)
            return 1
        target = Path(args.out) if args.out else Path(args.config).with_name(f"{config.dataset}.schema.yaml")
        write_schema(state, target)
        n = sum(len(t["columns"]) for t in state["tables"].values())
        print(f"pinned {n} columns in {len(state['tables'])} table(s) from run {state['run_id']} to {target}")
        print(f"to check every run against it, add to {args.config}:\n\ncomparison:\n    schema_file: "
              f"{target.as_posix()}\n")
        return 0
    if args.command == "gui":
        from dqp.gui import launch
        return launch(args.port, not (args.no_browser or args.hosted), args.hosted, args.offline)
    if args.command == "init":
        from dqp.init import write_config
        try:
            target, notes = write_config(args.file, args.out, args.name, args.force)
        except Exception as exc:
            _fail(f"[failed] {args.file}", exc, args.verbose)
            return 1
        print(f"wrote {target}")
        for n in notes:
            print(f"  - {n}")
        print(f"next: check it, then  dqp run {target}")
        return 0
    if args.command == "export":
        from dqp.export import ExportError, export_run
        try:
            m = export_run(args.run, args.format, args.tables, args.out, args.allow_failed,
                           args.keep_row_numbers, args.include_rejected, args.escape_formulas)
        except ExportError as exc:
            print(f"[not exported] {exc}", file=sys.stderr)
            return 1
        note = " (validation FAILED: exported because --allow-failed)" if m["exported_despite_failure"] else ""
        print(f"exported {len(m['files'])} table(s) to {m['out']}/{note}")
        for f in m["files"]:
            print(f"  {f['file']:<48} {f['rows']:>10,} rows")
        risky = sum(f.get("cells_like_formulas", 0) for f in m["files"])
        if risky and m["format"] == "xlsx":
            print(f"  {risky:,} text cell(s) start with = + - or @; written as text, so Excel shows them and runs nothing")
        elif risky and m["formulas_escaped"]:
            print(f"  {risky:,} text cell(s) start with = + - or @; a ' was put in front of each (--escape-formulas)")
        elif risky and m["format"] == "csv":
            print(f"  {risky:,} text cell(s) start with = + - or @, which a spreadsheet program may run as a "
                  f"formula; kept as they are. Use --escape-formulas if the files are opened in Excel")
        return 0
    if args.command == "snapshot":
        from dqp.site import make_snapshot
        try:
            out = make_snapshot(args.run, args.out)
        except (FileNotFoundError, ValueError) as exc:
            print(f"[failed] {exc}", file=sys.stderr)
            return 1
        print(f"snapshot written to {out}/")
        return 0
    if args.command == "site":
        from dqp.site import build_site
        try:
            out = build_site(args.out, args.runs, args.repo_url)
        except (FileNotFoundError, ValueError) as exc:
            print(f"[failed] {exc}", file=sys.stderr)
            return 1
        print(f"site written to {out}/ ({len(args.runs)} report(s))")
        return 0
    invalid = 0

    failed = 0
    if args.offline:
        import os

        from dqp import privacy
        os.environ[privacy.ENV] = "1"
        privacy.block_network()
        print(f"offline mode: nothing leaves this computer ({privacy.check()[1]})")
    for path in args.configs:
        try:
            log = run(path, compare_to=args.compare_to)
        except Exception as exc:
            _fail(f"[{'config error' if isinstance(exc, ValidationError) else 'failed'}] {path}", exc, args.verbose)
            failed += 1
            continue

        print(f"[{log['status']}] {log['dataset']}  run {log['run_id']}  -> {log['db_path']}")
        if (log.get("offline") or {}).get("note"):
            print(f"  note: {log['offline']['note']}")
        for k in ("config_version_note", "date_order_note"):
            if log.get(k):
                print(f"  note: {log[k]}")
        for ld in log["loads"]:
            if ld["status"] == "skipped":
                print(f"  [skipped] sheet {ld['sheet']!r}: {'; '.join(ld['notes'])}")
                continue
            print(f"  {ld['table']:<48} {ld['rows']:>9,} rows x {ld['columns']:>3} cols")
            for note in ld["notes"]:
                print(f"      - {note}")
        if args.verbose and log.get("highlights"):
            print("  profile highlights:")
            for h in log["highlights"]:
                mark = "!" if h["level"] == "attention" else "-"
                print(f"   {mark} [{h['table']}] {h['text']}")

        v = log["validation"]
        _print_stage("on arrival (raw)", v["stages"]["raw"], log["checks"], "raw", args.verbose)

        changes = [e for e in log["cleaning_log"]
                   if e["action"] not in ("load_typed",) and (e["rows_removed"] or e["values_changed"]
                                                              or e["action"] in ("build_mart", "rename", "snake_case",
                                                                                 "drop_columns"))]
        rejected = sum(c["rows_rejected"] for c in log["cleaning"].values())
        print(f"  cleaning: {len(changes)} change(s), {rejected} row(s) moved to rejected_ tables")
        for e in changes:
            counts = []
            if e["rows_removed"]:
                counts.append(f"{e['rows_removed']} row(s) removed")
            if e["values_changed"]:
                counts.append(f"{e['values_changed']} value(s) changed")
            if e["action"] == "build_mart":
                counts.append(f"{e['rows_after']} rows")
            text = e["details"] if e["action"] != "build_mart" else (e["reason"] or "")
            print(f"   - [{e['table']}] {e['action']}: {_cut(text, 150)}" + (f" [{', '.join(counts)}]" if counts else ""))
            if e["action"] in ("drop_rows", "drop_duplicates", "replace", "drop_columns", "fill_forward", "type_cast"):
                print(f"       reason: {_cut(e['reason'], 150)}")

        for t, c in log["coverage"].items():
            if c["missing_period_count"]:
                shown = ", ".join(c["missing_periods"][:4]) + (" ..." if c["missing_period_count"] > 4 else "")
                print(f"   gap  [{t}] {c['missing_period_count']} missing {c['frequency']} period(s): {shown}")
            holes = {col: v for col, v in c["columns"].items() if v["internal_missing"]}
            if holes:
                first = list(holes.items())[:3]
                shown = ", ".join(f"{col} ({', '.join(v['internal_missing_dates'][:2])})" for col, v in first)
                print(f"   gap  [{t}] {len(holes)} column(s) have values missing inside their date range, "
                      f"documented, not filled: {shown}" + (" ..." if len(holes) > 3 else ""))

        _print_stage("after cleaning", v["stages"]["staging"], log["checks"], "staging", True)
        if log.get("comparison_detail"):
            _print_comparison(log["comparison_detail"], "  ")
        else:
            print(f"  since the earlier run: {log['comparison']['note']}")
        if v["status"] == "failed":
            invalid += 1

    if failed:
        return 1
    return 2 if (args.strict and invalid) else 0


def _print_comparison(comparison: dict, indent: str) -> None:
    n = comparison["counts"]
    print(f"{indent}since the earlier run: {n['warn']} worth a look, {n['change']} for the record "
          f"(run {comparison['baseline']['run_id']})")
    for note in comparison["notes"]:
        print(f"{indent}   note: {note}")
    for f in sorted(comparison["findings"], key=lambda f: f["level"] != "warn"):
        mark = "!" if f["level"] == "warn" else "-"
        print(f"{indent}   {mark} [{f['table']}] {f['text']}")


def _fail(head: str, exc: BaseException, verbose: bool) -> None:
    """One plain sentence; the traceback only with -v."""
    from dqp.errors import explain
    sentence, details = explain(exc)
    print(f"{head}: {sentence}", file=sys.stderr)
    if verbose:
        print(details, file=sys.stderr)
    else:
        print("  (run again with -v for the full details)", file=sys.stderr)


def _print_stage(title: str, result: dict, checks: dict, stage: str, show_details: bool) -> None:
    counts = "  ".join(f"{k} {n}" for k, n in result["summary"].items() if n)
    print(f"  validation {title}: {result['status'].upper().replace('_', ' ')}  ({counts})")
    order = {"ERROR": 0, "FAIL": 1, "WARN": 2, "INFO": 3}
    flagged = sorted((c for c in checks.values() if c["stage"] == stage and c["status"] != "PASS"),
                     key=lambda c: (order[c["status"]], c["table"]))
    for c in flagged:
        print(f"   {c['status']:<5} [{c['table']}] {c['name']}: {c['detail']}")
        if show_details:
            for e in c["examples"][:2]:
                print(f"           e.g. {_short(e)}")


def _cut(text: str, width: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 3] + "..."


def _short(example: dict, width: int = 110) -> str:
    text = ", ".join(f"{k}={v!r}" if isinstance(v, str) else f"{k}={v}" for k, v in example.items())
    return text if len(text) <= width else text[: width - 3] + "..."


if __name__ == "__main__":
    sys.exit(main())
