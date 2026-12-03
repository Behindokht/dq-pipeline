"""Offline mode: a guarantee that nothing leaves this computer, checked rather than promised.
No connection to the internet from Python, no web access from SQL, no AI summary, no
Google Sheets or downloads; and the page and report ask no other site for anything."""

from __future__ import annotations

import socket
import urllib.request

import duckdb
import pytest
import yaml

from dqp import hosted, privacy
from dqp.cli import main
from dqp.pipeline import run

CSV = "month,price\n2024-01-01,10\n2024-02-01,11\n2024-03-01,12\n"


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setenv(privacy.ENV, "1")
    yield
    privacy.unblock_network()
    hosted._root.set(None)


def config(tmp_path, **extra) -> tuple:
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    (data / "prices.csv").write_text(CSV, encoding="utf-8")
    cfg = {"config_version": 1, "dataset": "prices", "output_dir": str(tmp_path / "out"),
           "sources": [{"name": "prices", "type": "csv", "path": str(data / "prices.csv")}], **extra}
    path = tmp_path / "prices.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path, tmp_path / "out"


# ---------------------------------------------------------------- the network

def test_python_cannot_reach_the_internet(offline):
    privacy.block_network()
    with pytest.raises(OSError, match="offline mode"):
        urllib.request.urlopen("https://pypi.org", timeout=3)
    with pytest.raises(privacy.OfflineError):
        socket.getaddrinfo("example.com", 443)                    # not even a name lookup
    with pytest.raises(privacy.OfflineError):
        socket.create_connection(("93.184.216.34", 443), timeout=3)
    assert privacy.check() == (True, "checked: a test connection to pypi.org was refused")


def test_this_computer_itself_is_still_reachable(offline):
    privacy.block_network()
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    client = socket.create_connection(server.getsockname(), timeout=3)
    client.close()
    server.close()


def test_without_offline_mode_check_says_so():
    privacy.unblock_network()
    refused, _ = privacy.check(("127.0.0.1", 1))
    assert not refused


def test_sql_cannot_reach_the_web_or_other_folders(offline, tmp_path):
    (tmp_path / "mine").mkdir()
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "secret.csv").write_text("s\n1\n", encoding="utf-8")
    hosted.use_root(tmp_path / "mine")
    con = hosted.connect()
    for sql in ("SELECT * FROM read_csv('https://example.com/data.csv')",
                "INSTALL httpfs FROM 'http://extensions.duckdb.org'",
                "INSTALL httpfs",
                f"SELECT * FROM read_csv('{tmp_path / 'other' / 'secret.csv'}')"):
        with pytest.raises(duckdb.Error):
            con.execute(sql)
    with pytest.raises(duckdb.Error, match="lock"):
        con.execute("SET enable_external_access = true")
    con.close()


# ---------------------------------------------------------------- runs

def test_a_run_works_offline_and_says_so(offline, tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "would-be-sent")
    path, out = config(tmp_path, summary={"provider": "gemini"})
    log = run(path)
    assert log["status"] == "success"
    assert log["offline"] == {"note": "offline mode: the summary was written by the built-in template; "
                                      "no AI model was asked",
                              "check": "checked: a test connection to pypi.org was refused"}
    assert (out / "report.html").exists()


def test_relative_paths_work_offline(offline, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "prices.csv").write_text(CSV, encoding="utf-8")
    cfg = {"config_version": 1, "dataset": "prices", "output_dir": "out",
           "sources": [{"name": "prices", "type": "csv", "path": "data/prices.csv"}]}
    (tmp_path / "prices.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    assert run("prices.yaml")["status"] == "success"


def test_a_rule_that_reaches_out_errors_offline(offline, tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}_outside.csv"
    outside.write_text("s\n1\n", encoding="utf-8")
    path, _ = config(tmp_path, validation={"rules": [
        {"table": "prices", "name": "web", "sql": "SELECT * FROM read_csv('https://example.com/x.csv')"},
        {"table": "prices", "name": "elsewhere", "sql": f"SELECT * FROM read_csv('{outside}')"}]})
    statuses = {c["name"]: c["status"] for c in run(path)["checks"].values()}
    assert statuses["web"] == "ERROR" and statuses["elsewhere"] == "ERROR"


@pytest.mark.parametrize("source, said", [
    ({"name": "s", "type": "gsheet", "url": "https://docs.google.com/spreadsheets/d/abc/edit"}, "Google Sheet"),
    ({"name": "s", "type": "csv", "path": "data/x.csv", "download": {"url": "https://example.com/x.csv"}},
     "downloaded from"),
])
def test_what_needs_the_internet_is_refused_in_words(offline, tmp_path, source, said):
    path, _ = config(tmp_path)
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg["sources"] = [source]
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    with pytest.raises(privacy.OfflineError, match=said):
        run(path)


def test_dqp_run_offline(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(privacy.ENV, "0")                 # restored afterwards; --offline sets it
    path, _ = config(tmp_path)
    try:
        assert main(["run", "--offline", str(path)]) == 0
    finally:
        privacy.unblock_network()
        hosted._root.set(None)
    printed = capsys.readouterr().out
    assert "offline mode: nothing leaves this computer (checked: a test connection to pypi.org was refused)" in printed


def test_dqp_gui_offline_passes_it_on(monkeypatch):
    import subprocess
    seen = {}

    class FakeProc:
        def __init__(self, cmd, env=None):
            seen["cmd"], seen["env"] = cmd, env

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0
    monkeypatch.setattr(subprocess, "Popen", FakeProc)
    assert main(["gui", "--offline", "--no-browser"]) == 0
    assert seen["env"]["DQP_OFFLINE"] == "1" and "--server.address 127.0.0.1" in " ".join(seen["cmd"])


# ---------------------------------------------------------------- nothing asks another site

def test_the_report_links_to_no_other_site(tmp_path):
    path, out = config(tmp_path)
    run(path)
    html = (out / "report.html").read_text(encoding="utf-8")
    assert "googleapis" not in html and '<link rel="stylesheet"' not in html and "<script src" not in html


def test_what_can_leave_in_plain_words(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv(privacy.ENV, raising=False)
    assert privacy.what_can_leave() == ["Nothing: no AI key is set and every source is a file on this computer."]
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert "not the rows" in privacy.what_can_leave()[0]
    monkeypatch.setenv(privacy.ENV, "1")
    assert privacy.what_can_leave() == ["Offline mode is on: nothing can leave this computer."]
