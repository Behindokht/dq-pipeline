"""Step 2: how the data is laid out: delimiter, header rows per sheet, a preview of each table."""

from __future__ import annotations

import datetime as dt
from html import escape as e

import streamlit as st

from dqp.gui.common import DELIMITERS, local_source, nav, preview, show_error, ss
from dqp.gui.helpers import parse_rows
from dqp.init import Analysis, profile_source, suggest
from dqp.profiling.highlights import build_highlights
from dqp.profiling.profiler import days_text


def step_layout(an: Analysis) -> None:
    st.markdown("## How your file is read")
    if ss.get("quick_question"):
        st.info(f"Before the quick check, one question the file cannot answer: {ss.quick_question} (below). "
                "Then go on with Next.")
    st.markdown("Check that each table below looks right: the column names at the top, one record per row. "
                "If not, change how the file is read (below).")
    src = an.source
    st.markdown(f"<div class='dqp-note'>{e(reading(src))}</div>"
                + "".join(f"<div class='dqp-note'>{e(n)}</div>" for n in an.notes if not technical(n)),
                unsafe_allow_html=True)
    with st.expander("Technical details"):
        st.markdown("".join(f"<div class='dqp-small'>{e(n)}</div>" for n in an.notes), unsafe_allow_html=True)

    with st.expander("Change how the file is read"):
        if src["type"] == "csv":
            c1, c2, c3 = st.columns(3)
            delim = c1.selectbox("Separator", list(DELIMITERS), format_func=DELIMITERS.get,
                                 index=list(DELIMITERS).index(src["delimiter"]) if src["delimiter"] in DELIMITERS else 0)
            header = c2.checkbox("First line holds the column names", value=src["header"])
            skip = c3.number_input("Lines to skip above it", 0, 100, int(src.get("skip_rows", 0)))
            new = {**src, "delimiter": delim, "header": header}
            new.pop("skip_rows", None)
            if skip:
                new["skip_rows"] = int(skip)
        else:
            st.caption("Row numbers as Excel shows them. A header spread over rows 4 to 6: write 4-6.")
            sheets = []
            read = {sh["sheet"] for sh in src["sheets"]}
            hidden = {h["sheet"] for h in an.hidden_sheets}
            # hidden sheets are left out until a person ticks them
            for i, sh in enumerate(src["sheets"] + [h for h in an.hidden_sheets if h["sheet"] not in read]):
                hr = sh["header_rows"]
                shown = f"{hr + 1}" if isinstance(hr, int) else f"{hr[0] + 1}-{hr[-1] + 1}"
                c1, c2 = st.columns([2, 1])
                use = c1.checkbox(f"Sheet “{sh['sheet']}”" + (" (hidden in the workbook)" if sh["sheet"] in hidden else ""),
                                  value=sh["sheet"] in read, key=f"sheet_use{i}")
                txt = c2.text_input("Header row", value=shown, key=f"sheet_hr{i}")
                if use:
                    sheets.append({"sheet": sh["sheet"], "header_rows": parse_rows(txt)})
            new = {**src, "sheets": sheets}
        na = st.text_input("Values that mean “missing”, separated by commas", key="na_values",
                           value=", ".join(src.get("na_values", [])),
                           help="Cells holding exactly one of these are read as empty, in every column of the file."
                                + (" n/a, N/A, #N/A, … and .. always are, in Excel files." if src["type"] != "csv" else ""))
        markers = [m.strip() for m in na.split(",") if m.strip()]
        new = {k: v for k, v in new.items() if k != "na_values"} | ({"na_values": markers} if markers else {})
        if st.button("Read again with these settings", key="reread"):
            if new.get("sheets") == []:
                st.error("Keep at least one sheet.")
            else:
                try:
                    an.source = new
                    with st.spinner("Reading again…"):
                        an.profiles = profile_source(local_source(an), an.dataset, date_order=an.date_order,
                                                     closed_days=an.closed_days)
                        an.suggestions, an.final_names = suggest(an.profiles)
                    ss.pop("preview", None)
                    st.rerun()
                except Exception as exc:
                    show_error(exc)

    if an.ambiguous_dates:
        ask_date_order(an)
    if an.detected_closed_days or an.closed_days == "none":
        ask_closed_days(an)

    if "preview" not in ss:
        ss.preview = preview(an)
    for t, prof in an.profiles.items():
        st.markdown(f"### {t.removeprefix('raw_')}")
        st.markdown(f"<div class='dqp-meta'>{prof['rows']:,} rows · {len(prof['columns_profile'])} columns"
                    + (f" · dates {prof['columns_profile'][prof['main_date_column']]['date']['min']} to "
                       f"{prof['columns_profile'][prof['main_date_column']]['date']['max']}"
                       if prof.get("main_date_column") else "") + "</div>", unsafe_allow_html=True)
        if prof["rows"] == 0:
            st.warning("This table has a header but no data rows. There is nothing to check until rows are added.")
        st.dataframe(ss.preview.get(t), hide_index=True, width="stretch")
        hl = build_highlights(t, prof)
        if hl:
            st.markdown("**What we noticed**")
            st.markdown("".join(f"<div class='dqp-hl {h['level']}'>{e(h['text'])}</div>" for h in hl[:12]),
                        unsafe_allow_html=True)
    nav(bool(an.date_order or not an.ambiguous_dates),
        why="Still needed: how the dates are written (day first or month first)")


def ask_date_order(an: Analysis) -> None:
    """Dates like 01/02/2026 with no day above 12: the person says how they are meant.
    Profiles and suggestions are worked out again with the answer."""
    ex = an.date_example() or "01/02/2026"
    day, month, year = (int(x) for x in ex.replace(".", "/").replace("-", "/").split("/"))
    readings = {"day_first": dt.date(year, month, day), "month_first": dt.date(year, day, month)}
    st.markdown("### How are the dates written?")
    st.markdown(f"In {', '.join(an.ambiguous_dates)}, no day is above 12, so the values do not say whether "
                f"<b>{e(ex)}</b> is day/month or month/day.", unsafe_allow_html=True)
    choice = st.radio("It is", list(readings), index=None if an.date_order is None else list(readings).index(an.date_order),
                      key="date_order", horizontal=True,
                      format_func=lambda k: f"{readings[k].day} {readings[k]:%B %Y}"
                      + ("  (day first)" if k == "day_first" else "  (month first)"))
    if choice and choice != an.date_order:
        an.date_order = choice
        with st.spinner("Reading the dates again…"):
            an.profiles = profile_source(local_source(an), an.dataset, date_order=choice, closed_days=an.closed_days)
            an.suggestions, an.final_names = suggest(an.profiles)
        ss.pop("preview", None)
        st.rerun()


def ask_closed_days(an: Analysis) -> None:
    """Weekdays without any row: closed (a shop on Sundays) or missing (a feed that broke)?"""
    days = days_text(an.detected_closed_days or ss.get("closed_seen", []))
    ss.closed_seen = an.detected_closed_days or ss.get("closed_seen", [])
    st.markdown("### Days without rows")
    should = st.checkbox(f"There are no rows on any {days}. Tick this if there should be: then a {days} without "
                         f"rows counts as missing data, not as a day you're closed.", value=an.closed_days == "none",
                         key="closed_none")
    want = "none" if should else None
    if want != an.closed_days:
        an.closed_days = want
        with st.spinner("Reading the dates again…"):
            an.profiles = profile_source(local_source(an), an.dataset, date_order=an.date_order,
                                         closed_days=an.closed_days)
            an.suggestions, an.final_names = suggest(an.profiles)
        st.rerun()


SEPARATOR = {",": "commas", ";": "semicolons", "\t": "tabs", "|": "| signs"}


def reading(src: dict) -> str:
    """How the file is read, in one plain sentence."""
    if src["type"] == "csv":
        sep = SEPARATOR.get(src["delimiter"], repr(src["delimiter"]))
        if not src["header"]:
            return f"Columns separated by {sep}; the file has no row of column names, so they are numbered."
        line = int(src.get("skip_rows", 0)) + 1
        return f"Columns separated by {sep}; column names in line {line}."
    if src["type"] == "gsheet":
        return "Every tab of the Google Sheet becomes a table."
    parts = []
    for sh in src.get("sheets", []):
        hr = sh["header_rows"]
        rows = f"row {hr + 1}" if isinstance(hr, int) else f"rows {hr[0] + 1}-{hr[-1] + 1}"
        parts.append(f"sheet “{sh['sheet']}” (column names in {rows})")
    return "Reading " + ", ".join(parts) + "." if parts else "No sheet is read."


def technical(note: str) -> bool:
    """Notes for people who know the file format; shown under Technical details only."""
    return (": read as " in note or note.startswith(("delimiter ", "raw_")) or " rows x " in note
            or "header assumed" in note)
