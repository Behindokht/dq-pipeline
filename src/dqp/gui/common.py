"""Shared by every step: session state, the work folder, choices kept between steps,
error display, and the page header and navigation."""

from __future__ import annotations

import atexit
import copy
import shutil
import tempfile
import time
import weakref
from html import escape as e
from pathlib import Path

import streamlit as st

from dqp import hosted, privacy
from dqp.config import DatasetConfig
from dqp.connectors import load_source
from dqp.errors import explain
from dqp.init import Analysis, Suggestion, suggest
from dqp.init.suggest import SUGGESTED_REASON

HERE = Path(__file__).parent
EXAMPLE = HERE / "examples" / "shop_orders.csv"
STEPS = ["Your file", "How it's read", "Fixes", "Extra checks", "Result"]
DELIMITERS = {",": "comma  ,", ";": "semicolon  ;", "\t": "tab", "|": "pipe  |"}
VERDICT = {"passed": ("Looks good", "Every check is fine after the fixes."),
           "passed_with_warnings": ("Mostly good", "Nothing is wrong enough to stop you, but some things are worth "
                                                   "a look (below)."),
           "failed": ("Problems found", "Some checks failed even after the fixes: the data is not ready to use "
                                        "yet (see below).")}
STATUS = {"PASS": "OK", "WARN": "To look at", "FAIL": "Problem", "INFO": "Note", "ERROR": "Could not check"}

ss = st.session_state


WORK_PREFIX = "dqp-gui-"
STALE_AFTER = 24 * 3600


def work_dir() -> Path:
    """This session's folder for uploads, downloads and runs. Removed when the session
    ends (Streamlit drops its state) or when `dqp gui` stops; folders of sessions that
    ended badly are removed after a day, when the next session starts."""
    if "work" not in ss:
        prune_stale_work_dirs()
        path = Path(tempfile.mkdtemp(prefix=WORK_PREFIX))
        ss.work = path
        ss.work_anchor = _Anchor()          # lives as long as the session's state does
        weakref.finalize(ss.work_anchor, shutil.rmtree, path, True)
        atexit.register(shutil.rmtree, path, True)
    return ss.work


class _Anchor:
    """Its finalizer removes the session's folder when Streamlit drops the session."""


def save_upload(f, folder: str = "input", name: str | None = None) -> Path:
    """Write an uploaded file into this session's folder (after the hosted size limits)."""
    data = f.getvalue()
    hosted.check_upload(f.name, data)
    target = work_dir() / folder / Path(name or f.name).name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def prune_stale_work_dirs(now: float | None = None) -> list[Path]:
    now = time.time() if now is None else now
    stale_after = hosted.STALE_AFTER if hosted.active() else STALE_AFTER
    gone = []
    for p in Path(tempfile.gettempdir()).glob(WORK_PREFIX + "*"):
        try:
            if p.is_dir() and now - p.stat().st_mtime > stale_after:
                shutil.rmtree(p, ignore_errors=True)
                gone.append(p)
        except OSError:
            pass
    return gone


def show_error(exc: BaseException, lead: str = "") -> None:
    """One plain sentence, the technical details folded away underneath."""
    sentence, details = explain(exc)
    st.error((lead + " " if lead else "") + sentence)
    with st.expander("Details (for a bug report)"):
        st.code(details, language="text")


def reset(keep_step: bool = False) -> None:
    for k in list(ss.keys()):
        if k not in ("work", "work_anchor") and not (keep_step and k == "step"):
            del ss[k]


def local_source(an: Analysis) -> dict:
    """The source block that reads the local file (a Google Sheet's downloaded copy)."""
    if an.source["type"] != "gsheet":
        return an.source
    return {"name": an.source["name"], "type": "excel", "path": str(an.local_path),
            **{k: v for k, v in an.source.items() if k in ("sheets", "na_values")}}


def preview(an: Analysis, rows: int = 12) -> dict:
    cfg = DatasetConfig.model_validate({"dataset": an.dataset, "sources": [local_source(an)]})
    con = hosted.connect()
    try:
        loads = load_source(cfg.sources[0], con)
        return {ld.table: con.execute(f'SELECT * FROM "{ld.table}" LIMIT {rows}').df() for ld in loads if ld.table}
    finally:
        con.close()


def skey(s: Suggestion) -> str:
    """A key that stays the same when other choices change the suggestion's details."""
    if s.section == "cleaning":
        kind = next(iter(s.config))
        if kind == "parse_numbers":              # one step per decimal mark on a table
            return f"cleaning:{s.table}:parse_numbers:{s.config[kind]['decimal']}"
        if kind == "drop_rows" and "totals row" in (s.note or ""):   # next to the footer step
            return f"cleaning:{s.table}:drop_rows:totals"
        if s.subject:                            # one step per column (replace a code for missing)
            return f"cleaning:{s.table}:{kind}:{s.subject}"
        return f"cleaning:{s.table}:{kind}"
    if s.section == "text_columns":          # IDs and long numbers are separate proposals on one table
        return f"text:{s.table}" + ("" if not (s.note or "").startswith("numbers with more than 15") else ":long")
    if s.section == "generic":
        return f"generic:{next(iter(s.config))}"
    return s.id


def keep_choices() -> None:
    """Streamlit forgets a widget's value when the widget is not drawn (another step
    is shown). Writing the values back once per run keeps them."""
    for k in list(ss.keys()):
        if k.startswith(("use:", "reason:", "choice:")) or k in ("desc", "ai", "fmt", "rej", "anyway"):
            ss[k] = ss[k]


def checkbox(label: str, key: str, default: bool = True, **kw) -> bool:
    if key not in ss:
        ss[key] = default
    return st.checkbox(label, key=key, **kw)


def chosen(s: Suggestion) -> bool:
    return ss.get(f"use:{skey(s)}", True)


def current_suggestions(an: Analysis) -> tuple[list[Suggestion], dict]:
    """Suggestions with column names that follow the renaming steps the person kept."""
    skip = {(s.table, next(iter(s.config))) for s in an.suggestions
            if s.section == "cleaning" and not chosen(s)}
    return suggest(an.profiles, skip)


def accepted(an: Analysis) -> tuple[list[Suggestion], list[str]]:
    """The suggestions switched on, with reasons filled in, and what is still missing."""
    sugg, _ = current_suggestions(an)
    out, missing = [], []
    for s in sugg:
        if not chosen(s):
            continue
        s = copy.deepcopy(s)
        if s.needs_reason:
            # the suggested reason unless the person wrote another; the log says which
            reason = ss.get(f"reason:{skey(s)}", s.default_reason).strip()
            if len(reason) < 3:
                missing.append(f"a reason for {s.table}: {step_label(s)}")
            elif reason == s.default_reason:
                reason += SUGGESTED_REASON
            next(iter(s.config.values()))["reason"] = reason
        if s.needs_choice:
            mark = ss.get(f"choice:{skey(s)}")
            if mark not in (".", ","):
                missing.append(f"the decimal mark for {s.table}: {step_label(s)}")
            else:
                s.config["parse_numbers"]["decimal"] = mark
        out.append(s)
    out += [Suggestion("cleaning", c["table"], c["step"]) for c in ss.get("custom_steps", [])]
    out += [Suggestion("rules", r["table"], r["rule"]) for r in ss.get("custom_rules", [])]
    return out, missing


def final_columns(an: Analysis) -> dict[str, list[str]]:
    _, names = current_suggestions(an)
    return {t.removeprefix("raw_"): list(m.values()) for t, m in names.items()}


def step_label(s: Suggestion) -> str:
    kind, v = next(iter(s.config.items()))
    return {"rename": lambda: f"call the date column {next(iter(v))!r} 'date'",
            "snake_case": lambda: "simplify the column names",
            "trim_whitespace": lambda: "remove extra spaces around values",
            "drop_rows": lambda: "remove totals rows" if "totals row" in (s.note or "") else "remove rows that are not data",
            "drop_duplicates": lambda: "remove rows that appear twice",
            "parse_numbers": lambda: f"read {', '.join(v['columns'])} as numbers",
            "replace": lambda: f"make {', '.join(map(str, v['values']))} in {v['column']} empty (a code for missing)",
            }.get(kind, lambda: kind)()


def style() -> None:
    st.markdown((HERE / "style.css").read_text(encoding="utf-8").join(["<style>", "</style>"]),
                unsafe_allow_html=True)
    if hosted.active():                    # on your own computer the page asks no other site for anything
        st.markdown('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600'
                    '&family=Inter+Tight:wght@600;700&family=IBM+Plex+Mono:wght@400;500&display=swap">',
                    unsafe_allow_html=True)


def header() -> None:
    cells = "".join(
        f'<li class="{"on" if i == ss.step else "done" if i < ss.step else ""}">'
        f'<span>{i + 1:02d}</span>{name}</li>' for i, name in enumerate(STEPS))
    badge = ('<span class="dqp-offline" title="This app cannot connect to the internet: nothing leaves this '
             'computer">Offline</span>' if privacy.active() else "")
    st.markdown(f'<div class="dqp-head"><div class="dqp-title">Data Quality Pipeline{badge}</div>'
                f'<ol class="dqp-steps">{cells}</ol></div>', unsafe_allow_html=True)


def privacy_panel() -> None:
    """What happens to the data, said plainly, on the first step."""
    if hosted.active():
        return                             # the hosted demo says what it does in its own words
    if privacy.active():
        refused, how = privacy.check()
        st.markdown(
            "<div class='dqp-privacy'><b>Offline mode: nothing leaves this computer.</b> "
            "This app cannot connect to the internet at all"
            + (f" ({e(how)})" if refused else f". <b>Warning:</b> {e(how)}") + ". "
            "There is no dq-pipeline server, no account and no tracking. The AI summary and Google Sheets "
            "are switched off; your file is read here and the results are written to a folder on this "
            "computer that is removed when you close the app.</div>", unsafe_allow_html=True)
        return
    leaves = " ".join(e(s) for s in privacy.what_can_leave())
    st.markdown(
        "<div class='dqp-privacy'><b>Your file stays on this computer.</b> No account, no tracking, no server of "
        "ours: the file is read here, and only this computer can open this page."
        f"<br><span class='dqp-small'>What could leave: {leaves} For a guarantee, start it with "
        "<code>dqp gui --offline</code>: then it cannot connect to the internet at all.</span></div>",
        unsafe_allow_html=True)


def nav(next_ok: bool = True, next_label: str = "Next", why: str = "", back: bool = True) -> None:
    st.markdown('<div class="dqp-rule"></div>', unsafe_allow_html=True)
    left, mid, _, right = st.columns([1, 1, 2, 1])
    if back and ss.step > 0 and left.button("Back", key=f"back{ss.step}", width="stretch"):
        ss.step -= 1
        st.rerun()
    if ss.step > 0 and mid.button("Start over", key="restart", type="tertiary"):
        reset()
        st.rerun()
    if next_label and right.button(next_label, key=f"next{ss.step}", type="primary", disabled=not next_ok,
                                   width="stretch"):
        ss.step += 1
        st.rerun()
    if why and not next_ok:
        st.caption(why)
