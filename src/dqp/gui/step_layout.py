"""Step 2: how the data is laid out: delimiter, header rows per sheet, a preview of each table."""

from __future__ import annotations

from html import escape as e

import streamlit as st

from dqp.gui.common import DELIMITERS, local_source, nav, preview, show_error, ss
from dqp.gui.helpers import parse_rows
from dqp.init import Analysis, profile_source, suggest
from dqp.profiling.highlights import build_highlights


def step_layout(an: Analysis) -> None:
    st.markdown("## How the data is laid out")
    st.markdown("Detected from the file. Check the preview: the column names should be in the header.")
    st.markdown("".join(f"<div class='dqp-note'>{e(n)}</div>" for n in an.notes), unsafe_allow_html=True)

    src = an.source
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
            for i, sh in enumerate(src["sheets"]):
                hr = sh["header_rows"]
                shown = f"{hr + 1}" if isinstance(hr, int) else f"{hr[0] + 1}-{hr[-1] + 1}"
                c1, c2 = st.columns([2, 1])
                use = c1.checkbox(f"Sheet “{sh['sheet']}”", value=True, key=f"sheet_use{i}")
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
                        an.profiles = profile_source(local_source(an), an.dataset)
                        an.suggestions, an.final_names = suggest(an.profiles)
                    ss.pop("preview", None)
                    st.rerun()
                except Exception as exc:
                    show_error(exc)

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
            st.markdown("**What stands out**")
            st.markdown("".join(f"<div class='dqp-hl {h['level']}'>{e(h['text'])}</div>" for h in hl[:12]),
                        unsafe_allow_html=True)
    nav()
