"""Entry point for the hosted demo (Streamlit Community Cloud).

Hosted mode is switched on here, before dq-pipeline is imported, so the demo can
never run without it: each session's SQL is locked to its own folder, settings
files cannot point elsewhere, uploads are limited and no LLM key is used
(see src/dqp/hosted.py). Locally, use `dqp gui` instead.
"""

import os
import runpy
import sys
from pathlib import Path

os.environ["DQP_HOSTED"] = "1"
# Use the code of this checkout, which Streamlit updates on every push to main, not the
# copy requirements.txt installed when the app was first built (that one brings the
# dependencies). So the demo always runs the latest main.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dqp.gui import APP  # after the switch, on purpose

runpy.run_path(str(APP))
