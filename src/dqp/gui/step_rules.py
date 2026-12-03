"""Step 4: suggested rules, and a builder that tries each new rule on the cleaned data first."""

from __future__ import annotations

from html import escape as e

import streamlit as st
import yaml

from dqp.gui.common import (
    accepted,
    checkbox,
    current_suggestions,
    final_columns,
    local_source,
    nav,
    show_error,
    skey,
    ss,
)
from dqp.gui.helpers import is_number, rule_label
from dqp.init import Analysis
from dqp.preview import KINDS, RulePreview
from dqp.sql import ident_if_needed as sql_name


def step_rules(an: Analysis) -> None:
    st.markdown("## Rules")
    st.markdown("Checks that run on the cleaned data, on top of the built-in ones (types, empty columns, "
                "duplicates, gaps in dates). Keep only rules that must <b>always</b> hold.",
                unsafe_allow_html=True)
    sugg, _ = current_suggestions(an)
    gen = [s for s in sugg if s.section == "generic"]
    rules = [s for s in sugg if s.section == "rules"]
    if gen or rules:
        st.markdown("### Suggested")
    for s in gen:
        (k, v), = s.config.items()
        label = (f"Switch off the built-in check “{k.replace('_', ' ')}”" if v == "off" else
                 f"Make the built-in check “{k.replace('_', ' ')}” a note, not a warning")
        checkbox(label, f"use:{skey(s)}")
        st.markdown(f"<div class='dqp-why'>{e(s.note)}</div>", unsafe_allow_html=True)
    for s in rules:
        checkbox(f"{s.table}: {s.note}", f"use:{skey(s)}")
        kind, v = next(iter(s.config.items()))
        if kind == "expr":
            st.code(v, language="sql")

    st.markdown("### Add a rule")
    pv, cols = rule_preview(an), final_columns(an)
    c1, c2, c3 = st.columns(3)
    table = c1.selectbox("Table", list(cols), key="r_table")
    types = pv.columns(table) if pv and table in pv.tables() else {}
    names = list(types) or cols[table]
    col = c2.selectbox("Column", names, key="r_col",
                       format_func=lambda c: f"{c}  ({types[c]})" if c in types else c)
    kinds = KINDS[types[col]] if col in types else KINDS["number"] + ["one of"]
    if ss.get("r_kind") not in kinds:
        ss.r_kind = kinds[0]
    kind = c3.selectbox("Must be", kinds, key="r_kind")
    rule: dict = {}
    if kind == "never empty":
        rule = {"not_null": [col]}
    elif kind == "unique":
        rule = {"unique": [col]}
    elif kind == "between":
        a, b = st.columns(2)
        lo, hi = a.text_input("At least", key="r_min"), b.text_input("At most", key="r_max")
        rng = {k: float(x) for k, x in (("min", lo), ("max", hi)) if is_number(x)}
        rule = {"between": {"column": col, **rng}} if rng else {}
    elif kind == "one of":
        vals = [v.strip() for v in st.text_input("Allowed values, separated by commas", key="r_vals").split(",")]
        rule = {"allowed": {"column": col, "values": [v for v in vals if v]}} if any(vals) else {}
    else:
        expr = st.text_input("Condition every row must meet", key="r_expr", placeholder=f"{sql_name(col)} > 0"
                             if types.get(col) == "number" else f"{sql_name(col)} IS NOT NULL")
        rule = {"expr": expr.strip()} if expr.strip() else {}
    sev = st.radio("If it does not hold", ["fail", "warn"], horizontal=True, key="r_sev",
                   format_func={"fail": "the check fails", "warn": "only a warning"}.get)
    tried = try_rule(pv, table, rule) if rule else None
    if tried and not tried["ok"]:
        st.error(tried["message"][0].upper() + tried["message"][1:] + ".")
    elif tried:
        st.markdown(f"<div class='dqp-note'>{e(tried['message'])}</div>", unsafe_allow_html=True)
    if st.button("Add rule", key="r_add", disabled=not rule or bool(tried and not tried["ok"])):
        ss.setdefault("custom_rules", []).append({"table": table, "rule": {**rule, "severity": sev},
                                                  "now": tried["message"] if tried else ""})
        st.rerun()
    for i, r in enumerate(ss.get("custom_rules", [])):
        a, b = st.columns([6, 1])
        a.markdown(f"<div class='dqp-custom'>{e(r['table'])}: {e(rule_label(r['rule']))}"
                   f"{' (warning)' if r['rule']['severity'] == 'warn' else ''}"
                   + (f"<div class='dqp-note'>{e(r['now'])}</div>" if r.get("now") else "") + "</div>",
                   unsafe_allow_html=True)
        if b.button("Remove", key=f"r_rm{i}"):
            ss.custom_rules.pop(i)
            st.rerun()
    nav(next_label="Next")


def rule_preview(an: Analysis) -> RulePreview | None:
    """The cleaned data in memory, built once per choice of cleaning steps, for trying rules."""
    acc, _missing = accepted(an)
    cfg = an.config([s for s in acc if s.section != "rules"])
    cfg["sources"] = [local_source(an)]
    key = yaml.safe_dump(cfg, sort_keys=True)
    if ss.get("rule_preview_key") != key:
        old = ss.pop("rule_preview", None)
        if old:
            old.close()
        ss.rule_preview_key, ss.rule_tries = key, {}
        try:
            with st.spinner("Applying the cleaning steps, to try rules on the cleaned data…"):
                ss.rule_preview = RulePreview(cfg)
            ss.rule_preview_error = None
        except Exception as exc:
            ss.rule_preview, ss.rule_preview_error = None, exc
    if ss.get("rule_preview_error") is not None:
        show_error(ss.rule_preview_error, "The cleaning steps cannot be applied, so new rules cannot be tried.")
    return ss.get("rule_preview")


def try_rule(pv: RulePreview | None, table: str, rule: dict) -> dict | None:
    if pv is None:
        return None
    k = table + yaml.safe_dump(rule, sort_keys=True)
    if k not in ss.rule_tries:
        ss.rule_tries[k] = pv.check(table, rule)
    return ss.rule_tries[k]
