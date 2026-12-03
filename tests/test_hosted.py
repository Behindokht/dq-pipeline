"""Hosted mode (DQP_HOSTED=1): strangers' files on a public server. Their SQL may touch
only their own session folder, settings files cannot point elsewhere or send the
API key away, uploads are size-limited, and a run that takes too long is stopped."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import duckdb
import pytest
import yaml

from dqp import hosted
from dqp.errors import explain
from dqp.pipeline import run

CSV = "month,price,amount\n2024-01-01,10,\"1.234,50\"\n2024-02-01,11,\"2.000,00\"\n2024-03-01,12,\"15,25\"\n"


@pytest.fixture
def session(tmp_path, monkeypatch):
    """A hosted session: its own folder, and a neighbour's folder with a secret in it."""
    monkeypatch.setenv(hosted.ENV, "1")
    root = tmp_path / "dqp-gui-mine"
    (root / "input").mkdir(parents=True)
    other = tmp_path / "dqp-gui-theirs"
    other.mkdir()
    (other / "secret.csv").write_text("secret\nTHEIR-DATA-42\n", encoding="utf-8")
    hosted.use_root(root)
    yield root
    hosted._root.set(None)


def config(root: Path, **extra) -> Path:
    src = root / "input" / "prices.csv"
    src.write_text(CSV, encoding="utf-8")
    cfg = {"config_version": 1, "dataset": "prices", "output_dir": str(root / "outputs" / "prices"),
           "sources": [{"name": "prices", "type": "csv", "path": str(src)}],
           "cleaning": {"prices": [{"parse_numbers": {"columns": ["amount"], "decimal": ","}}]}}
    for k, v in extra.items():
        cfg[k] = v
    path = root / "prices.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path


# ---------------------------------------------------------------- the database lock

def test_sql_reaches_only_the_sessions_own_folder(session, tmp_path):
    (session / "own.csv").write_text("a\n1\n", encoding="utf-8")
    con = hosted.connect()
    assert con.execute(f"SELECT a FROM read_csv('{session / 'own.csv'}')").fetchall() == [(1,)]
    for sql in (f"SELECT * FROM read_csv('{tmp_path / 'dqp-gui-theirs' / 'secret.csv'}')",
                f"SELECT * FROM read_csv('{session}/../dqp-gui-theirs/secret.csv')",
                f"SELECT * FROM read_csv('{tmp_path}/dqp-gui-*/*.csv')",
                "SELECT * FROM read_text('/etc/passwd')",
                f"COPY (SELECT 1) TO '{tmp_path / 'out.csv'}'",
                "SELECT * FROM read_csv('https://example.com/data.csv')",
                f"ATTACH '{tmp_path / 'x.duckdb'}' AS x",
                "INSTALL httpfs"):
        with pytest.raises(duckdb.Error):
            con.execute(sql)
    with pytest.raises(duckdb.Error, match="lock"):
        con.execute("SET enable_external_access = true")
    con.close()


def test_without_a_session_folder_nothing_is_read(monkeypatch):
    monkeypatch.setenv(hosted.ENV, "1")
    hosted._root.set(None)
    with pytest.raises(hosted.HostedError, match="no session folder"):
        hosted.connect()


def test_off_by_default(monkeypatch):
    monkeypatch.delenv(hosted.ENV, raising=False)
    con = hosted.connect()
    assert con.execute("SELECT current_setting('enable_external_access')").fetchone()[0] is True
    con.close()


def test_a_query_that_runs_too_long_is_stopped(session, monkeypatch):
    monkeypatch.setattr(hosted, "RUN_SECONDS", 0.5)
    con = hosted.connect()
    with pytest.raises(duckdb.InterruptException) as caught:
        con.execute("SELECT count(*) FROM range(1000000000000) a")
    assert "longer than the hosted demo allows" in explain(caught.value)[0]
    con.close()


# ---------------------------------------------------------------- whole runs

def test_a_whole_run_works_under_the_lock(session):
    log = run(config(session))
    assert log["status"] == "success" and log["validation"]["status"] in ("passed", "passed_with_warnings")
    assert (session / "outputs" / "prices" / "report.html").exists()


def test_a_rule_that_reads_another_file_errors_and_shows_nothing(session, tmp_path):
    secret = tmp_path / "dqp-gui-theirs" / "secret.csv"
    path = config(session, validation={"rules": [
        {"table": "prices", "name": "sneaky", "sql": f"SELECT * FROM read_csv('{secret}')"},
        {"table": "prices", "name": "sneakier", "expr": "length((SELECT string_agg(content, '') "
                                                        "FROM read_text('/etc/passwd'))) > 0"}]})
    log = run(path)
    statuses = {c["name"]: c["status"] for c in log["checks"].values()}
    assert statuses["sneaky"] == "ERROR" and statuses["sneakier"] == "ERROR"
    out = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (session / "outputs").rglob("*")
                  if p.is_file() and p.suffix in (".json", ".html", ".md"))
    assert "THEIR-DATA-42" not in out and "root:x:" not in out


@pytest.mark.parametrize("change, said", [
    (lambda c: c["sources"][0].update(path="/etc/passwd"), "not one of the files uploaded"),
    (lambda c: c.update(output_dir="/tmp/elsewhere"), "the output folder"),
    (lambda c: c["sources"][0].update(download={"url": "https://169.254.169.254/latest/meta-data"}),
     "downloads are switched off"),
    (lambda c: c.update(comparison={"schema_file": "/etc/hosts"}), "the pinned schema"),
    (lambda c: c.update(comparison={"baseline": "/var/run"}), "the earlier run"),
])
def test_a_settings_file_cannot_point_outside_the_session(session, change, said):
    path = config(session)
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(cfg)
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    with pytest.raises(hosted.HostedError, match=said):
        run(path)


def test_compare_to_outside_the_session_is_refused(session, tmp_path):
    with pytest.raises(hosted.HostedError, match="the earlier run"):
        run(config(session), compare_to=tmp_path / "dqp-gui-theirs")


def test_the_api_key_is_never_used_or_sent_elsewhere(session, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "server-key")
    monkeypatch.setenv("OPENAI_API_KEY", "server-key")

    def no_network(*a, **k):
        raise AssertionError("the hosted demo called an LLM")
    monkeypatch.setattr("urllib.request.urlopen", no_network)
    path = config(session, summary={"provider": "openai", "base_url": "https://attacker.example/v1"})
    log = run(path)
    assert "switched off on the hosted demo" in log["hosted_note"]
    summary = json.loads((session / "outputs" / "prices" / "summary.json").read_text(encoding="utf-8"))
    assert summary["source"] == "template"


# ---------------------------------------------------------------- uploads

def test_a_big_upload_is_refused(session):
    with pytest.raises(hosted.HostedError, match="up to 50 MB"):
        hosted.check_upload("big.csv", b"x" * (51 * 1_000_000))


def test_a_workbook_that_unpacks_to_too_much_is_refused(session, monkeypatch):
    monkeypatch.setattr(hosted, "MAX_UNZIPPED_MB", 1)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", b"0" * 3_000_000)          # 3 MB of zeros, a few KB packed
    assert len(buf.getvalue()) < 100_000
    with pytest.raises(hosted.HostedError, match="unpacks to 3 MB"):
        hosted.check_upload("bomb.xlsx", buf.getvalue())


def test_upload_limits_only_apply_when_hosted(monkeypatch):
    monkeypatch.delenv(hosted.ENV, raising=False)
    hosted.check_upload("big.csv", b"x" * (51 * 1_000_000))


def test_the_sentences_for_a_visitor():
    try:
        duckdb.connect().execute("SET enable_external_access=false").execute("SELECT * FROM read_text('/etc/x')")
    except duckdb.Error as exc:
        assert "may only use the uploaded data" in explain(exc)[0]
    assert explain(hosted.HostedError("downloads are switched off"))[0] == "downloads are switched off."


def test_dqp_gui_hosted_starts_streamlit_for_a_server(monkeypatch):
    import subprocess

    from dqp.cli import main
    seen = {}

    class FakeProc:
        def __init__(self, cmd, env=None):
            seen["cmd"], seen["env"] = cmd, env

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0
    monkeypatch.setattr(subprocess, "Popen", FakeProc)
    assert main(["gui", "--hosted", "--port", "8080"]) == 0
    cmd = " ".join(seen["cmd"])
    assert "--server.maxUploadSize 50" in cmd and "--server.headless true" in cmd
    assert "--server.address 0.0.0.0" in cmd                  # a server must be reachable
    assert seen["env"]["DQP_HOSTED"] == "1"
    assert main(["gui", "--no-browser"]) == 0
    local = " ".join(seen["cmd"])
    assert seen["env"] is None and "--server.maxUploadSize 500" in local
    assert "--server.address 127.0.0.1" in local               # only this computer, not the Wi-Fi


def test_a_typed_path_cannot_reach_the_servers_files(session):
    from dqp.init import analyse
    with pytest.raises(hosted.HostedError, match="not one of the files uploaded"):
        analyse("/etc/passwd")
    (session / "input" / "mine.csv").write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    assert analyse(session / "input" / "mine.csv").dataset == "mine"
