"""Step 1: choose the data (upload, Google Sheets link, the example) or run saved settings again."""

from __future__ import annotations

import shutil
from pathlib import Path

import streamlit as st
import yaml
from pydantic import ValidationError

from dqp import hosted, pipeline, privacy  # pipeline.run, looked up at call time (tests replace it)
from dqp.config import ConfigVersionError, DatasetConfig, check_config_version, slugify
from dqp.gui.common import EXAMPLE, privacy_panel, reset, save_upload, show_error, ss, work_dir
from dqp.init import Analysis, analyse


def step_data() -> None:
    st.markdown("## Check a file")
    st.markdown("Give it a spreadsheet or CSV. It looks for the usual problems (missing values, rows that appear "
                "twice, numbers or dates that aren't), suggests fixes, and gives you back a clean file and a "
                "report of everything it did.")
    if hosted.active():
        st.markdown(f"<div class='dqp-privacy'>This is a public demo: your file (up to {hosted.MAX_UPLOAD_MB} MB) "
                    "is checked on this server for your session only and deleted when you close the tab, within an "
                    "hour at the latest. Please don't upload personal or confidential data; for that, install "
                    "dq-pipeline and use it on your own computer.</div>", unsafe_allow_html=True)
    privacy_panel()
    ways = ["Upload a file", "Google Sheets link", "Try the example", "Saved settings"]
    labels = {"Try the example": "Try it on an example", "Saved settings": "Check a new version (saved settings)"}
    if privacy.active():                   # a sheet is downloaded from Google
        ways.remove("Google Sheets link")
    how = st.radio("Where is the data?", ways, horizontal=True, key="how", label_visibility="collapsed",
                   format_func=lambda w: labels.get(w, w))
    src = None
    if how == "Saved settings":
        return saved_settings()
    if how == "Upload a file":
        f = st.file_uploader("CSV or Excel file", type=["csv", "txt", "tsv", "xlsx", "xlsm", "xls"], key="upload")
        if f is not None:
            try:
                src = save_upload(f)
            except hosted.HostedError as exc:
                st.error(f"{exc}.")
    elif how == "Google Sheets link":
        url = st.text_input("Link to the sheet", key="url",
                            placeholder="https://docs.google.com/spreadsheets/d/…/edit")
        st.caption("Share the sheet as “Anyone with the link can view” first. Every tab becomes a table.")
        src = url.strip() or None
        if src and not src.startswith("https://docs.google.com/spreadsheets/"):
            st.error("This is not a Google Sheets link. It starts with https://docs.google.com/spreadsheets/ "
                     "(copy it from the browser's address bar while the sheet is open). For a file, choose "
                     "“Upload a file”.")
            src = None
    else:
        st.markdown(f"`{EXAMPLE.name}`: four weeks of orders from a small shop, exported from the till. "
                    "It has the usual problems: a note under the data, items scanned twice, customer numbers "
                    "with leading zeros, and stray spaces.")
        target = work_dir() / "input" / EXAMPLE.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(EXAMPLE, target)
        src = target
    name = st.text_input("Name for the results (optional)", key="name", placeholder="e.g. shop_orders",
                         help="Used in the names of the files you download. Leave it empty to use the file's name.")
    c1, c2, _ = st.columns([1, 1, 2])
    quick = c1.button("Quick check", type="primary", disabled=src is None, key="quick", width="stretch",
                      help="Applies the suggested fixes and checks the file in one go. You can see and change "
                           "every fix afterwards.")
    steps = c2.button("Step by step", disabled=src is None, key="analyse", width="stretch",
                      help="See every suggested fix and check, and choose them yourself.")
    if quick or steps:
        with st.spinner("Reading the data and looking for problems…"):
            try:
                an = analyse(src, slugify(name) if name.strip() else None, download_dir=work_dir() / "downloads")
            except Exception as exc:          # anything: a person sees a sentence, not a traceback
                show_error(exc)
                return
        keep = {k: ss[k] for k in ("how", "url", "name") if k in ss}
        reset()
        ss.update(keep)
        ss.an, ss.step = an, 1
        if quick:
            quick_check(an)
        st.rerun()


def quick_check(an: Analysis) -> None:
    """Every suggestion as proposed, reasons as suggested, then the result. A question
    only the person can answer (how dates or decimals are written) is asked first."""
    from dqp.gui.common import accepted
    from dqp.gui.step_results import ai_by_default, run_config
    questions = []
    if an.ambiguous_dates and not an.date_order:
        questions.append("how the dates are written")
    if any(s.needs_choice for s in an.suggestions):
        questions.append("which mark is the decimal mark")
    if questions:
        ss.quick_question = " and ".join(questions)
        return                                     # step 1 asks; the person goes on step by step
    acc, _ = accepted(an)
    cfg = an.config(acc)
    cfg["summary"] = {"provider": "auto" if ai_by_default() else "none"}
    if run_config(an, cfg):
        ss.quick, ss.step = True, 4


def saved_settings() -> None:
    """Run the same checks again on new data, with a settings file downloaded earlier."""
    st.markdown("Check a new version of a file (next month's export, say) exactly as before: give it the settings "
                "you downloaded after the earlier check, and the new file. The same fixes and checks are used.")
    f = st.file_uploader("Settings file (.yaml, downloaded after the earlier check)", type=["yaml", "yml"],
                         key="saved_yaml")
    if f is None:
        return
    try:
        cfg = yaml.safe_load(f.getvalue().decode("utf-8"))
        check_config_version(cfg, f"The settings file {f.name}")
        DatasetConfig.model_validate({**cfg, "output_dir": "x"})
    except ConfigVersionError as exc:
        st.error(str(exc) + ".")
        return
    except (yaml.YAMLError, ValidationError, AttributeError, TypeError) as exc:
        st.error(f"This is not a settings file dqp can use: {exc}")
        return
    files = [s for s in cfg["sources"] if s["type"] in ("csv", "excel") and not s.get("download")]
    data = {}
    if files:
        names = ", ".join(Path(s["path"]).name for s in files)
        ups = st.file_uploader(f"The new version of: {names}", type=["csv", "txt", "tsv", "xlsx", "xlsm", "xls"],
                               accept_multiple_files=True, key="saved_data")
        for u in ups or []:
            try:
                target = save_upload(u)
            except hosted.HostedError as exc:
                st.error(f"{exc}.")
                continue
            data[target.name] = target
        if len(files) == 1 and len(data) == 1:          # one source: the file name may differ (new month)
            data = {Path(files[0]["path"]).name: next(iter(data.values()))}
    missing = [Path(s["path"]).name for s in files if Path(s["path"]).name not in data]
    if st.button("Check with these settings", type="primary", disabled=bool(missing), key="saved_run"):
        for s in cfg["sources"]:
            if s in files:
                s["path"] = str(data[Path(s["path"]).name])
            elif s["type"] in ("csv", "excel"):              # downloaded by the pipeline itself
                s["path"] = str(work_dir() / "downloads" / Path(s["path"]).name)
            elif s["type"] == "gsheet":
                s["cache_dir"] = str(work_dir() / "downloads")
        cfg["output_dir"] = str(work_dir() / "outputs" / cfg["dataset"])
        path = work_dir() / f"{cfg['dataset']}.yaml"
        path.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
        with st.spinner("Reading, fixing and checking…"):
            try:
                log = pipeline.run(path)
            except Exception as exc:
                show_error(exc, "The run stopped.")
                return
        src = cfg["sources"][0]
        label = "the Google Sheet" if src["type"] == "gsheet" else Path(src["path"]).name
        an = Analysis(cfg["dataset"], src, Path(src.get("path", "")), label, [], {})
        keep = {k: ss[k] for k in ("how",) if k in ss}
        reset()
        ss.update(keep)
        ss.an, ss.saved, ss.result, ss.result_cfg, ss.step = an, f.name, log, cfg, 4
        st.rerun()
    if missing:
        st.caption("Waiting for: " + ", ".join(missing))
