"""Browser interface for dqp (optional; needs the [gui] extra: pip install 'dq-pipeline[gui]')."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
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
    cmd = [sys.executable, "-m", "streamlit", "run", str(APP), "--browser.gatherUsageStats", "false",
           "--server.headless", "false" if open_browser else "true", "--client.toolbarMode", "viewer",
           "--server.maxUploadSize", str(MAX_UPLOAD_MB if hosted else 500),
           # On your own computer the app can read your files (rules are SQL): only this computer may
           # open it. Without an address Streamlit listens on every network the computer is on, so
           # anyone on the same Wi-Fi could. A hosted server must be reachable, and is locked instead.
           "--server.address", "0.0.0.0" if hosted else "127.0.0.1"]
    extra = {**({"DQP_HOSTED": "1"} if hosted else {}), **({"DQP_OFFLINE": "1"} if offline else {})}
    env = {**os.environ, **extra} if extra else None
    if port:
        cmd += ["--server.port", str(port)]
    for k, v in THEME.items():
        cmd += [f"--{k}", v]
    proc = subprocess.Popen(cmd, env=env)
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
