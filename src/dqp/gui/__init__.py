"""Browser interface for dqp (optional; needs the [gui] extra: pip install 'dq-pipeline[gui]')."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from dqp.hosted import MAX_UPLOAD_MB

APP = Path(__file__).with_name("app.py")
THEME = {"theme.base": "light", "theme.primaryColor": "#E30613", "theme.backgroundColor": "#FFFFFF",
         "theme.secondaryBackgroundColor": "#F4F4F4", "theme.textColor": "#111111"}


def launch(port: int | None = None, open_browser: bool = True, hosted: bool = False, offline: bool = False) -> int:
    try:
        import streamlit  # noqa: F401
    except ImportError:
        print("The GUI needs Streamlit:  pip install 'dq-pipeline[gui]'   (or: pip install streamlit)", file=sys.stderr)
        return 1
    # Always headless: otherwise Streamlit's first run stops in the terminal and asks for an email
    # address, which a first-time user cannot get past (and this tool promises no sign-up). The
    # browser is opened here instead, once the server answers.
    port = port or free_port()
    cmd = [sys.executable, "-m", "streamlit", "run", str(APP), "--browser.gatherUsageStats", "false",
           "--server.headless", "true", "--client.toolbarMode", "viewer",
           "--server.maxUploadSize", str(MAX_UPLOAD_MB if hosted else 500),
           # On your own computer the app can read your files (rules are SQL): only this computer may
           # open it. Without an address Streamlit listens on every network the computer is on, so
           # anyone on the same Wi-Fi could. A hosted server must be reachable, and is locked instead.
           "--server.address", "0.0.0.0" if hosted else "127.0.0.1", "--server.port", str(port)]
    extra = {**({"DQP_HOSTED": "1"} if hosted else {}), **({"DQP_OFFLINE": "1"} if offline else {})}
    env = {**os.environ, **extra} if extra else None
    for k, v in THEME.items():
        cmd += [f"--{k}", v]
    proc = subprocess.Popen(cmd, env=env)
    if not hosted:
        threading.Thread(target=announce, args=(proc, port, open_browser), daemon=True).start()
    # Ctrl+C reaches both processes; a plain "stop" (SIGTERM, a closed service, a task
    # manager) reaches only this one. Pass it on, so no Streamlit server is left running.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        return proc.wait()
    except KeyboardInterrupt:
        return 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


def free_port(start: int = 8501) -> int:
    """The first port from 8501 that nothing on this computer listens on."""
    for port in range(start, start + 100):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start


def announce(proc: subprocess.Popen, port: int, open_browser: bool, wait: float = 60) -> bool:
    """Once the server answers: say where it is and how to stop it, and open the browser."""
    url = f"http://localhost:{port}"
    end = time.monotonic() + wait
    while time.monotonic() < end and proc.poll() is None:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
        except OSError:
            time.sleep(0.3)
            continue
        print(f"\n  Data Quality Pipeline is open at {url}\n"
              "  Keep this window open while you use it. To stop: close this window (or press Ctrl+C).\n",
              flush=True)
        if open_browser:
            webbrowser.open_new_tab(url)
        return True
    return False
