"""The dqp GUI: the same pipeline, one step at a time, in the browser.

Start it with `dqp gui`. It runs on this computer; the data is not sent anywhere
(a Google Sheet is downloaded from Google, nothing is uploaded). On a public server,
start it with `dqp gui --hosted` (see dqp/hosted.py).

Steps: 1 data -> 2 layout -> 3 cleaning -> 4 rules -> 5 results.
The GUI only builds a config and calls the same functions as the command line
(init.analyse, pipeline.run, export.export_run), so a run here and a run with
`dqp run` on the downloaded config give the same result.
"""

from __future__ import annotations

import streamlit as st

from dqp import hosted, privacy
from dqp.gui.common import header, keep_choices, ss, style, work_dir
from dqp.gui.step_cleaning import step_cleaning
from dqp.gui.step_data import step_data
from dqp.gui.step_layout import step_layout
from dqp.gui.step_results import step_results
from dqp.gui.step_rules import step_rules


def main() -> None:
    st.set_page_config(page_title="Data Quality Pipeline", layout="wide", initial_sidebar_state="collapsed")
    style()
    if privacy.active():                   # offline: no connection may leave this computer
        privacy.block_network()
    if hosted.active() or privacy.active():  # SQL may only touch this session's folder
        hosted.use_root(work_dir())
    ss.setdefault("step", 0)
    keep_choices()
    if ss.step > 0 and "an" not in ss:
        ss.step = 0
    header()
    [step_data, step_layout, step_cleaning, step_rules, step_results][ss.step](
        *(() if ss.step == 0 else (ss.an,)))




main()
