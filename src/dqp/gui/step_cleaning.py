"""Step 3: text columns and cleaning steps; a step that removes rows needs a reason."""

from __future__ import annotations

from html import escape as e

import streamlit as st

from dqp.cleaning.numbers import parse_number
from dqp.gui.common import accepted, checkbox, current_suggestions, final_columns, nav, skey, ss, step_label
from dqp.init import Analysis
from dqp.sql import ident_if_needed as sql_name
from dqp.sql import text as sql_text


def step_cleaning(an: Analysis) -> None:
    st.markdown("## Fixes")
    st.markdown("Suggested from what we noticed. Untick any you don't want. Nothing is lost: removed rows are "
                "kept separately and included in the download, with the reason they were removed.")
    sugg, _ = current_suggestions(an)

    text = [s for s in sugg if s.section == "text_columns"]
    if text:
        st.markdown("### Keep as text, not numbers")
        for s in text:
            checkbox(f"{s.table}: {', '.join(s.config)}", f"use:{skey(s)}", help=s.note)
        st.caption("Codes and IDs that look like numbers. Kept as text, 00412 stays 00412 instead of becoming 412.")

    steps = [s for s in sugg if s.section == "cleaning"]
    st.markdown("### Fixes")
    if not steps:
        st.markdown("Nothing to fix: no notes under the data, no rows that appear twice, no odd column names.")
    for s in steps:
        k = skey(s)
        where = s.config.get("drop_rows", {}).get("where") if "drop_rows" in s.config else None
        checkbox(f"{s.table}: {step_label(s)}", f"use:{k}",
                 help=f"Which rows, as a condition (SQL): {where}" if where else None)
        st.markdown(f"<div class='dqp-why'>{e(s.note)}</div>", unsafe_allow_html=True)
        if s.needs_reason and ss.get(f"use:{k}", True):
            ss.setdefault(f"reason:{k}", s.default_reason)     # a start; change it if your reason is another
            st.text_input("Why? (kept with the results; change it if your reason is different)", key=f"reason:{k}")
        if s.needs_choice and ss.get(f"use:{k}", True):
            ex = s.note.split("e.g. ", 1)[-1].split(" in ", 1)[0].strip("'")
            as_number = {m: parse_number(ex, m) for m in (",", ".")}
            st.radio(f"The values do not say which mark is the decimal mark. Is {ex} …", [",", "."], index=None,
                     key=f"choice:{k}", horizontal=True,
                     format_func=lambda m, as_number=as_number: f"{as_number[m]:,.10g}".replace(",", " ")
                     + ("  (the , is the decimal mark)" if m == "," else "  (the . is the decimal mark)"))

    cols = final_columns(an)
    with st.expander("Remove other rows (advanced)"):
        c1, c2, c3, c4 = st.columns([2, 2, 2, 2])
        table = c1.selectbox("Table", list(cols), key="cs_table")
        col = c2.selectbox("Column", cols[table], key="cs_col")
        cond = c3.selectbox("Condition", ["is empty", "equals", "contains"], key="cs_cond")
        val = c4.text_input("Value", key="cs_val", disabled=cond == "is empty")
        reason = st.text_input("Why?", key="cs_reason")
        if st.button("Add step", key="cs_add"):
            where = (f"{sql_name(col)} IS NULL" if cond == "is empty"
                     else f"CAST({sql_name(col)} AS VARCHAR) = {sql_text(val)}" if cond == "equals"
                     else f"CAST({sql_name(col)} AS VARCHAR) LIKE {sql_text('%' + val + '%')}")
            if len(reason.strip()) < 3:
                st.error("Write a reason first.")
            else:
                ss.setdefault("custom_steps", []).append(
                    {"table": table, "step": {"drop_rows": {"where": where, "reason": reason.strip()}}})
                st.rerun()
    for i, c in enumerate(ss.get("custom_steps", [])):
        a, b = st.columns([6, 1])
        a.markdown(f"<div class='dqp-custom'>{e(c['table'])}: set aside rows where "
                   f"<code>{e(c['step']['drop_rows']['where'])}</code> — {e(c['step']['drop_rows']['reason'])}</div>",
                   unsafe_allow_html=True)
        if b.button("Remove", key=f"cs_rm{i}"):
            ss.custom_steps.pop(i)
            st.rerun()

    _, missing = accepted(an)
    nav(not missing, why="Still needed: " + "; ".join(missing))
