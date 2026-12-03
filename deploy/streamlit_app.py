"""Entry point for the hosted demo (Streamlit Community Cloud).

Hosted mode is switched on here, before dq-pipeline is imported, so the demo can
never run without it: each session's SQL is locked to its own folder, settings
files cannot point elsewhere, uploads are limited and no LLM key is used
(see src/dqp/hosted.py). Locally, use `dqp gui` instead.
"""

import os
import runpy

os.environ["DQP_HOSTED"] = "1"

from dqp.gui import APP  # after the switch, on purpose

runpy.run_path(str(APP))
