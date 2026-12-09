"""Starting the browser interface on someone's own computer."""
import socket
import subprocess
import sys

from dqp import gui


def test_free_port_skips_a_port_in_use():
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        taken = busy.getsockname()[1]
        assert gui.free_port(taken) != taken


def test_announce_opens_the_browser_once_the_server_answers(monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(gui.webbrowser, "open_new_tab", opened.append)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
        try:
            assert gui.announce(proc, port, open_browser=True, wait=5)
        finally:
            proc.kill()
    assert opened == [f"http://localhost:{port}"]
    out = capsys.readouterr().out
    assert "Keep this window open" in out and "To stop" in out


def test_announce_gives_up_when_the_server_stops(monkeypatch):
    monkeypatch.setattr(gui.webbrowser, "open_new_tab", lambda url: (_ for _ in ()).throw(AssertionError(url)))
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    assert not gui.announce(proc, gui.free_port(), open_browser=True, wait=2)


def test_never_asks_for_an_email(monkeypatch):
    """Streamlit's first run asks for an email unless headless: a first-time user gets stuck there."""
    seen = {}

    class Fake:
        def __init__(self, cmd, env=None):
            seen["cmd"] = cmd

        def wait(self):
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr(gui.subprocess, "Popen", Fake)
    monkeypatch.setattr(gui, "announce", lambda *a: True)
    assert gui.launch(port=8599) == 0
    cmd = seen["cmd"]
    assert cmd[cmd.index("--server.headless") + 1] == "true"
    assert cmd[cmd.index("--server.address") + 1] == "127.0.0.1"
