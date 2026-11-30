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
    st.markdown("## Cleaning")
    st.markdown("Suggested from what was found. Untick what you do not want. Nothing is deleted: rows that "
                "are set aside go to a separate <code>rejected_</code> table that you can download.",
                unsafe_allow_html=True)
    sugg, _ = current_suggestions(an)

    text = [s for s in sugg if s.section == "text_columns"]
    if text:
        st.markdown("### Keep as text")
        for s in text:
            checkbox(f"{s.table}: {', '.join(s.config)}", f"use:{skey(s)}", help=s.note)
        st.caption("IDs and codes that look like numbers. As text, 00412 stays 00412.")

    steps = [s for s in sugg if s.section == "cleaning"]
    st.markdown("### Steps")
    if not steps:
        st.markdown("No cleaning needed: no notes under the data, duplicates or odd column names found.")
    for s in steps:
        k = skey(s)
        checkbox(f"{s.table}: {step_label(s)}", f"use:{k}")
        st.markdown(f"<div class='dqp-why'>{e(s.note)}</div>", unsafe_allow_html=True)
        if s.needs_reason and ss.get(f"use:{k}", True):
            ss.setdefault(f"reason:{k}", "")
            st.text_input("Why? (required; goes into the cleaning log)", key=f"reason:{k}",
                          placeholder="e.g. the till adds an export note under the data")
        if s.needs_choice and ss.get(f"use:{k}", True):
            ex = s.note.split("e.g. ", 1)[-1].split(" in ", 1)[0].strip("'")
            as_number = {m: parse_number(ex, m) for m in (",", ".")}
            st.radio(f"The values do not say which mark is the decimal mark. Is {ex} …", [",", "."], index=None,
                     key=f"choice:{k}", horizontal=True,
                     format_func=lambda m, as_number=as_number: f"{as_number[m]:,.10g}".replace(",", " ")
                     + ("  (the , is the decimal mark)" if m == "," else "  (the . is the decimal mark)"))
        if "drop_rows" in s.config:
            st.code(f"where {s.config['drop_rows']['where']}", language="sql")

    cols = final_columns(an)
    with st.expander("Set aside other rows"):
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
