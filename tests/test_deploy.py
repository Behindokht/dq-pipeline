"""The hosted demo's entry point (deploy/): hosted mode always on, same app, same look."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from dqp import hosted
from dqp.gui import THEME

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


def test_the_demo_entry_runs_the_app_in_hosted_mode(monkeypatch):
    import runpy

    import dqp
    monkeypatch.setenv(hosted.ENV, "0")             # even when the server says otherwise
    # the loaded dqp is this checkout's: mark it current, so the entry does not import it
    # again (a second copy of every module would confuse the other tests)
    entry = runpy.run_path(str(DEPLOY / "streamlit_app.py"), run_name="entry")
    monkeypatch.setattr(dqp, "_checkout_signature", entry["checkout_signature"](), raising=False)
    monkeypatch.setenv(hosted.ENV, "0")
    at = AppTest.from_file(str(DEPLOY / "streamlit_app.py"), default_timeout=120).run()
    assert not at.exception
    assert any("This is a public demo" in m.value for m in at.markdown)
    at.radio(key="how").set_value("Try the example").run()
    at.button(key="analyse").click().run()
    assert not at.exception and at.session_state.step == 1
    hosted._root.set(None)


def test_the_demo_notices_when_the_checkout_changed(tmp_path, monkeypatch):
    import runpy
    monkeypatch.setenv(hosted.ENV, "1")              # the entry sets it; monkeypatch puts it back
    entry = runpy.run_path(str(DEPLOY / "streamlit_app.py"), run_name="entry")
    (tmp_path / "dqp").mkdir()
    (tmp_path / "dqp" / "a.py").write_text("x = 1\n", encoding="utf-8")
    before = entry["checkout_signature"](tmp_path)
    assert entry["checkout_signature"](tmp_path) == before
    (tmp_path / "dqp" / "a.py").write_text("x = 22\n", encoding="utf-8")
    assert entry["checkout_signature"](tmp_path) != before
    assert entry["SRC"] == DEPLOY.parent / "src"


def test_the_demo_settings_match_the_app():
    tomllib = pytest.importorskip("tomllib")        # Python 3.11+
    cfg = tomllib.loads((DEPLOY / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    assert cfg["server"]["maxUploadSize"] == hosted.MAX_UPLOAD_MB
    assert {f"theme.{k}": v for k, v in cfg["theme"].items()} == THEME
    req = (DEPLOY / "requirements.txt").read_text(encoding="utf-8")
    assert "dq-pipeline[gui] @ git+https://github.com/Behindokht/dq-pipeline" in req
