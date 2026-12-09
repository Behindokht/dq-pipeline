"""Step 5: run the pipeline and show the verdict, the checks, the data and the downloads."""

from __future__ import annotations

import io
import os
import re
import tempfile
import zipfile
from html import escape as e
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components
import yaml
from pydantic import ValidationError

from dqp import (
    export,  # export.export_run, looked up at call time (tests replace it)
    hosted,
    pipeline,
    privacy,
)
from dqp.compare import STATE_FILE, load_state
from dqp.config import DatasetConfig
from dqp.export import ExportError
from dqp.gui.common import (
    STATUS,
    VERDICT,
    accepted,
    checkbox,
    nav,
    save_upload,
    show_error,
    ss,
    work_dir,
)
from dqp.gui.findings import findings, fixed, n
from dqp.gui.helpers import portable
from dqp.init import Analysis
from dqp.sql import ident


def step_results(an: Analysis) -> None:
    st.markdown("## Result")
    if ss.get("saved"):
        st.markdown(f"<div class='dqp-note'>settings: {e(ss.saved)} · data: {e(an.label)} · "
                    "same cleaning and rules as before</div>", unsafe_allow_html=True)
        show_result(an, ss.result, ss.result_cfg)
        nav(next_label="", back=False)
        return
    acc, missing = accepted(an)
    if missing:
        st.error("Go back to Fixes: a reason is missing for " + "; ".join(missing))
        nav(next_label="")
        return
    # with a result, the result comes first; the options to run again fold away under it
    if "result" in ss:
        show_result(an, ss.result, ss.result_cfg)
    box = st.expander("Check again with other options") if "result" in ss else st.container()
    with box:
        desc = st.text_area("What is this data? (optional, shown in the report)", key="desc", height=68)
        if hosted.active() or privacy.active():
            ai = False
            st.caption(("Offline mode" if privacy.active() else "On this demo") + ": the summary is written by the "
                       "built-in template; no AI model is used. The checks are the same.")
        else:
            has_key = ai_by_default()
            ai = checkbox("Write the summary with an AI model", "ai", default=has_key, disabled=not has_key,
                          help="Uses ANTHROPIC_API_KEY, OPENAI_API_KEY or GEMINI_API_KEY. The model only sees "
                               "computed, checked numbers, and its text is checked before it is used.")
            if not has_key:
                st.caption("No API key set, so the built-in summary template is used. The checks are the same.")

        earlier = st.file_uploader(
            "Compare with an earlier check (its snapshot file, optional)", type=["json"], key="earlier",
            help="The snapshot you downloaded after checking an earlier version of this data. The result then lists "
                 "what changed: tables or columns that came or went, types, row counts, empty values, dates, checks. "
                 "Runs in this session are compared with the one before without it.")
        compare_to = None
        if earlier is not None:
            try:
                compare_to = save_upload(earlier, ".", "earlier_state.json")
                load_state(compare_to)
            except (ValueError, hosted.HostedError) as exc:
                where = str(work_dir() / "earlier_state.json")
                st.error(str(exc).replace(where, earlier.name).rstrip(".") + ".")
                compare_to = None

        cfg = an.config(acc, description=desc.strip() or None)
        cfg["summary"] = {"provider": "auto" if ai else "none"}
        if st.button("Check my file" if "result" not in ss else "Check again", type="primary", key="run") \
                and run_config(an, cfg, compare_to):
            st.rerun()
    nav(next_label="")


def ai_by_default() -> bool:
    """An AI summary when a key is set, except on the demo and offline."""
    return not (hosted.active() or privacy.active()) and any(
        os.environ.get(k) for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"))


def run_config(an: Analysis, cfg: dict, compare_to=None) -> bool:
    """Write the settings, run the checks, keep the result in the session."""
    cfg = {**cfg, "output_dir": str(work_dir() / "outputs" / an.dataset)}
    try:
        DatasetConfig.model_validate(cfg)
    except ValidationError as exc:
        st.error("The settings do not fit together:\n\n" + "\n".join(f"- {e['msg']}" for e in exc.errors()))
        return False
    path = work_dir() / f"{an.dataset}.yaml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    with st.spinner("Reading, fixing and checking…"):
        try:
            log = pipeline.run(path, compare_to=compare_to) if compare_to else pipeline.run(path)
            ss.result, ss.result_cfg = log, cfg
            return True
        except Exception as exc:
            ss.pop("result", None)
            show_error(exc, "The run stopped.")
            return False


def show_result(an: Analysis, log: dict, cfg: dict) -> None:
    if log["status"] != "success":
        st.error(f"The run stopped: {log.get('error')}")
        return
    v = log["validation"]
    found = findings(log)
    title, line = VERDICT[v["status"]]
    if found and v["status"] == "passed_with_warnings":
        line = f"Nothing stops you from using the data, but {n(len(found), 'thing')} {'is' if len(found) == 1 else 'are'} worth a look."
    elif found and v["status"] == "failed":
        problems = sum(f["level"] == "problem" for f in found)
        line = f"{n(problems, 'problem')} even after the fixes: the data is not ready to use yet."
    rows_in = sum(c["rows_raw"] for c in log["cleaning"].values())
    kept = sum(c["rows_staging"] for c in log["cleaning"].values())
    st.markdown(f"<div class='dqp-verdict {v['status']}'><div class='big'>{title}</div><div>{e(line)}</div>"
                f"<div class='dqp-small'>{n(rows_in, 'row')} in your file · {kept:,} kept · "
                f"{rows_in - kept:,} removed (kept separately)</div></div>", unsafe_allow_html=True)

    st.markdown("### What we found")
    if not found:
        st.markdown("<div class='dqp-find ok'>Nothing needs your attention: every check is fine after the fixes."
                    "</div>", unsafe_allow_html=True)
    for f in found[:5]:
        ex = "".join(f"<div class='ex'>{e(x)}</div>" for x in f["examples"])
        where = f"<span class='dqp-small'>{e(f['table'])} · </span>" if f["table"] else ""
        st.markdown(f"<div class='dqp-find {f['level']}'>{where}<b>{e(f['title'])}</b>{ex}"
                    f"<div class='todo'>What you can do: {e(f['advice'])}</div></div>", unsafe_allow_html=True)
    if len(found) > 5:
        st.caption(f"And {len(found) - 5} more: see every check under Details, at the bottom.")
    done = fixed(log)
    if done:
        st.markdown("### What we fixed")
        st.markdown("".join(f"<div class='dqp-fixed'>✓ {e(x)}</div>" for x in done), unsafe_allow_html=True)
    if ss.get("quick"):
        st.caption("The quick check applied every suggested fix. To see them, or leave one out:")
        if st.button("Change the fixes", key="change_fixes"):
            ss.quick, ss.step = False, 2
            st.rerun()

    show_comparison(log)
    run_dir = Path(cfg["output_dir"])
    report = (run_dir / "report.html").read_text(encoding="utf-8")
    downloads(an, log, cfg, run_dir, report)

    with st.expander("Details: every check, the summary, the data and the full report"):
        details(log, run_dir, report)


def details(log: dict, run_dir: Path, report: str) -> None:
    v = log["validation"]
    raw, stg = v["stages"]["raw"]["summary"], v["stages"]["staging"]["summary"]
    rows = "".join(
        f"<tr><td>{STATUS[k]}</td><td class='n'>{raw.get(k, 0)}</td><td class='n'>{stg.get(k, 0)}</td></tr>"
        for k in ("PASS", "WARN", "FAIL", "ERROR", "INFO") if raw.get(k) or stg.get(k))
    tables = "".join(
        f"<tr><td>{e(t.removeprefix('stg_'))}</td><td class='n'>{c['rows_raw']:,}</td>"
        f"<td class='n'>{c['rows_staging']:,}</td><td class='n'>{c['rows_rejected']:,}</td></tr>"
        for t, c in log["cleaning"].items())
    st.markdown(
        "<div class='dqp-grid'>"
        f"<table class='dqp-t'><tr><th>Checks</th><th class='n'>before fixes</th><th class='n'>after fixes</th></tr>{rows}</table>"
        f"<table class='dqp-t'><tr><th>Table</th><th class='n'>rows in your file</th><th class='n'>kept</th>"
        f"<th class='n'>removed</th></tr>{tables}</table></div>", unsafe_allow_html=True)

    flagged = [c for c in log["checks"].values() if c["stage"] == "staging" and c["status"] in ("FAIL", "ERROR", "WARN")]
    if flagged:
        st.markdown("#### Every check that did not pass")
        st.markdown("".join(f"<div class='dqp-hl {'attention' if c['status'] != 'WARN' else 'info'}'>"
                            f"<b>{STATUS[c['status']]}</b> {e(c['table'].removeprefix('stg_'))} · {e(c['name'])} — "
                            f"{e(str(c['detail']))}</div>"
                            for c in flagged), unsafe_allow_html=True)
    st.markdown("#### Summary")
    st.markdown(re.sub(r"^#{1,3} (?!Summary$)", "#### ", re.sub(r"^#{1,3} Summary\s*\n", "", log["summary_text"]),
                       flags=re.M))

    show_tables(run_dir / f"{log['dataset']}.duckdb")
    st.markdown("#### Full report")
    if hasattr(st, "iframe"):          # our own report: values are escaped, no scripts
        st.iframe(run_dir / "report.html", height=900)
    else:
        components.html(report, height=900, scrolling=True)


def downloads(an: Analysis, log: dict, cfg: dict, run_dir: Path, report: str) -> None:
    st.markdown("### Download")
    failed = log["validation"]["status"] == "failed"
    c1, c2, c3 = st.columns(3)
    fmt = c1.radio("Cleaned data as", ["Excel", "CSV"], horizontal=True, key="fmt")
    rej = c2.checkbox("Include removed rows", key="rej", help="In a separate sheet (Excel) or file (CSV), with "
                                                             "the fix and reason that removed each one.")
    anyway = c3.checkbox("Problems found: download anyway", key="anyway") if failed else False
    want = (log["run_id"], fmt, rej, anyway)
    ready = ss.get("download")
    if ready and ready["key"] == want:
        st.download_button(f"Cleaned data ({ready['name']})", ready["data"], file_name=ready["name"],
                           mime=ready["mime"], type="primary", key="dl_data", width="stretch")
        if ready["risky"]:
            st.caption(f"{ready['risky']:,} text cell(s) start with = + - or @. "
                       + ("They are written as text, so Excel shows them and runs nothing." if fmt == "Excel"
                          else "They are kept as they are; a spreadsheet program may read them as formulas, "
                               "so open the CSV files with care or choose Excel."))
    elif st.button("Get the cleaned file", key="prepare", type="primary", width="stretch",
                   disabled=failed and not anyway):
        try:
            with st.spinner("Writing the cleaned data…"):
                data, name, mime, risky = export_bytes(run_dir, fmt, rej, anyway, an.dataset)
            # only the latest one is kept: one copy of the data in memory, not one per choice
            ss.download = {"key": want, "data": data, "name": name, "mime": mime, "risky": risky}
            st.rerun()
        except ExportError as exc:
            st.warning(str(exc).split(": ", 1)[-1].replace("--allow-failed", "“download anyway”"))
    elif failed and not anyway:
        st.caption("Some checks failed even after the fixes, so the cleaned file is not offered. "
                   "Tick “download anyway” to get it all the same.")
    d1, d2, d3 = st.columns(3)
    d1.download_button("Full report", report, file_name=f"{an.dataset}_report.html", mime="text/html",
                       key="dl_report", width="stretch")
    d2.download_button("Settings for next time", portable(cfg, an),
                       file_name=f"{an.dataset}.yaml", mime="text/yaml", key="dl_cfg", width="stretch",
                       help="Next month, choose “Check a new version” and give it this file with the new data. "
                            "On the command line: dqp run <file>")
    state = run_dir / STATE_FILE
    if state.exists():
        d3.download_button("Snapshot for next time", state.read_bytes(),
                           file_name=f"{an.dataset}_state.json", mime="application/json", key="dl_state",
                           width="stretch",
                           help="Next time, upload it with the new version to see what changed since this check. It holds the "
                                "shape of the cleaned tables and each column's lowest and highest value, "
                                "not the rows.")


def show_comparison(log: dict) -> None:
    detail = log.get("comparison_detail")
    if not detail:
        if "first to compare with" not in (log.get("comparison") or {}).get("note", ""):
            st.caption(f"Since the earlier run: {log['comparison']['note']}.")
        return
    n = detail["counts"]
    st.markdown("### Since the earlier run")
    if not detail["findings"]:
        st.markdown("<div class='dqp-note'>Nothing changed in the cleaned tables: same tables, columns, types "
                    "and row counts, and no check got worse.</div>", unsafe_allow_html=True)
    else:
        st.markdown("".join(f"<div class='dqp-hl {'attention' if f['level'] == 'warn' else 'info'}'>"
                            f"<b>{'look' if f['level'] == 'warn' else 'change'}</b> {e(f['table'] or '')} · "
                            f"{e(f['text'])}</div>"
                            for f in sorted(detail["findings"], key=lambda f: f["level"] != "warn")[:30]),
                    unsafe_allow_html=True)
    st.caption(f"{n['warn']} worth a look, {n['change']} for the record. " + " · ".join(detail["notes"]))


def show_tables(db: Path, rows: int = 200) -> None:
    """The cleaned tables and the rows that were set aside, with the step and reason."""
    con = hosted.connect(db, read_only=True)
    try:
        names = [r[0] for r in con.execute("SELECT table_name FROM information_schema.tables "
                                           "WHERE table_schema = 'main' ORDER BY table_name").fetchall()]
        clean = [n for n in names if n.startswith(("stg_", "mart_"))]
        rejected = [n for n in names if n.startswith("rejected_")
                    and con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchall()[0][0]]
        st.markdown("#### The data")
        tabs = st.tabs([f"clean · {n.removeprefix('stg_')}" for n in clean]
                       + [f"removed · {n.removeprefix('rejected_')}" for n in rejected])
        for tab, n in zip(tabs, clean + rejected, strict=True):
            df = con.execute(f"SELECT {export.frame_columns(con, n)} FROM {ident(n)} LIMIT {rows}").df()
            total = con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchall()[0][0]
            with tab:
                if n.startswith("stg_") and "_row" in df:
                    df = df.drop(columns="_row")
                st.dataframe(df, hide_index=True, width="stretch")
                st.caption(f"{total:,} row(s)" + (f", first {rows} shown" if total > rows else "")
                           + (". Kept with the step and reason that set them aside; download them with "
                              "“Include removed rows”." if n.startswith("rejected_") else ""))
    finally:
        con.close()


def export_bytes(run_dir: Path, fmt: str, rejected: bool, anyway: bool,
                 dataset: str) -> tuple[bytes, str, str, int]:
    """The export as bytes for the download button. The files are written to a temporary
    folder that is removed again straight away."""
    with tempfile.TemporaryDirectory(dir=work_dir()) as tmp:
        out = Path(tmp)
        m = export.export_run(run_dir, "xlsx" if fmt == "Excel" else "csv", "all", out, allow_failed=anyway,
                       include_rejected=rejected)
        risky = sum(f.get("cells_like_formulas", 0) for f in m["files"])
        if fmt == "Excel":
            return (out / f"{dataset}.xlsx").read_bytes(), f"{dataset}_clean.xlsx", \
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", risky
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(out.rglob("*")):
                if p.is_file():
                    z.write(p, p.relative_to(out))
        return buf.getvalue(), f"{dataset}_clean.zip", "application/zip", risky
