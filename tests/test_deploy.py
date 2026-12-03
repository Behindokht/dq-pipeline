"""The hosted demo's entry point (deploy/): hosted mode always on, same app, same look."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from dqp import hosted
from dqp.gui import THEME

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


def test_the_demo_entry_runs_the_app_in_hosted_mode(monkeypatch):
    monkeypatch.setenv(hosted.ENV, "0")             # even when the server says otherwise
    at = AppTest.from_file(str(DEPLOY / "streamlit_app.py"), default_timeout=120).run()
    assert not at.exception
    assert any("This is a public demo" in m.value for m in at.markdown)
    at.radio(key="how").set_value("Try the example").run()
    at.button(key="analyse").click().run()
    assert not at.exception and at.session_state.step == 1
    hosted._root.set(None)


def test_the_demo_runs_the_code_of_its_checkout():
    # running the entry here would switch hosted mode on for the whole test session
    entry = (DEPLOY / "streamlit_app.py").read_text(encoding="utf-8")
    switch, path = entry.index('os.environ["DQP_HOSTED"] = "1"'), entry.index("sys.path.insert(0,")
    assert switch < path < entry.index("from dqp")


def test_the_demo_settings_match_the_app():
    tomllib = pytest.importorskip("tomllib")        # Python 3.11+
    cfg = tomllib.loads((DEPLOY / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    assert cfg["server"]["maxUploadSize"] == hosted.MAX_UPLOAD_MB
    assert {f"theme.{k}": v for k, v in cfg["theme"].items()} == THEME
    req = (DEPLOY / "requirements.txt").read_text(encoding="utf-8")
    assert "dq-pipeline[gui] @ git+https://github.com/Behindokht/dq-pipeline" in req
