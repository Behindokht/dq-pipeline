"""Offline mode, and what a run could send anywhere.

dq-pipeline has no server of its own: no account, no tracking, no data sent to us.
On your own computer the only connections it can make are the ones you switch on:
an AI summary (with your API key, to the provider you chose), a Google Sheets link
you give it, and a download named in a config.

Offline mode (`dqp gui --offline`, `dqp run --offline`, or DQP_OFFLINE=1) makes that
a guarantee instead of a promise: the process refuses every outgoing connection and
name lookup except to this computer itself; DuckDB runs with external access off,
reading only the folders the run needs (hosted.connect), so SQL can neither reach the
web nor download an extension; and the AI summary, Google Sheets and downloads are
switched off with a sentence saying so.
`check()` proves it by trying to reach the internet and reporting that it was refused.
"""

from __future__ import annotations

import os
import socket

ENV = "DQP_OFFLINE"
LOCAL = {None, "", "localhost", "127.0.0.1", "::1", "0.0.0.0", "::"}
_real: dict = {}


class OfflineError(OSError):
    """A connection refused in offline mode. An OSError, so libraries treat it as no network."""


def active() -> bool:
    return os.environ.get(ENV, "").strip().lower() in ("1", "true", "yes", "on")


def _host(address) -> str | None:
    if isinstance(address, tuple) and address:
        return str(address[0])
    return None if address is None else str(address)


def _is_local(host) -> bool:
    host = None if host is None else str(host).strip("[]").lower()
    return host in LOCAL or (host or "").startswith("127.")


def _refuse(host) -> None:
    raise OfflineError(f"offline mode: dq-pipeline may not connect to {host}; nothing leaves this computer")


def block_network() -> None:
    """Refuse every outgoing connection and name lookup that is not to this computer.
    Covers everything in this process that uses Python's socket module (urllib, the LLM
    clients, Google Sheets, downloads). Idempotent."""
    if _real:
        return
    _real.update(connect=socket.socket.connect, connect_ex=socket.socket.connect_ex,
                 getaddrinfo=socket.getaddrinfo, create_connection=socket.create_connection)

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _is_local(_host(address)):
            _refuse(_host(address))
        return _real["connect"](self, address)

    def connect_ex(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _is_local(_host(address)):
            _refuse(_host(address))
        return _real["connect_ex"](self, address)

    def getaddrinfo(host, *args, **kwargs):
        if not _is_local(host):
            _refuse(host)
        return _real["getaddrinfo"](host, *args, **kwargs)

    def create_connection(address, *args, **kwargs):
        if not _is_local(_host(address)):
            _refuse(_host(address))
        return _real["create_connection"](address, *args, **kwargs)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.getaddrinfo = getaddrinfo
    socket.create_connection = create_connection


def unblock_network() -> None:
    """Undo block_network (for tests)."""
    if not _real:
        return
    socket.socket.connect, socket.socket.connect_ex = _real["connect"], _real["connect_ex"]
    socket.getaddrinfo, socket.create_connection = _real["getaddrinfo"], _real["create_connection"]
    _real.clear()


def check(target: tuple[str, int] = ("pypi.org", 443)) -> tuple[bool, str]:
    """Try to reach the internet. (refused, sentence). In offline mode it must be refused."""
    try:
        socket.create_connection(target, timeout=3).close()
    except OfflineError:
        return True, f"checked: a test connection to {target[0]} was refused"
    except OSError as exc:
        return False, f"a test connection to {target[0]} failed for another reason ({exc})"
    return False, f"a test connection to {target[0]} went through: offline mode is NOT active"


def check_config(config):
    """In offline mode: refuse what needs the internet, switch the AI summary off.
    Returns the config (changed in place) and a note for the run log, or None."""
    for s in config.sources:
        if s.type == "gsheet":
            raise OfflineError(f"source {s.name} is a Google Sheet, which needs the internet; offline mode is on. "
                               f"Download the sheet as .xlsx and use the file instead")
        if getattr(s, "download", None):
            raise OfflineError(f"source {s.name} is downloaded from {s.download.url}, and offline mode is on. "
                               f"Download it yourself and point the source at the file")
    note = None
    if config.summary.provider != "none":
        note = "offline mode: the summary was written by the built-in template; no AI model was asked"
        config.summary.provider, config.summary.base_url = "none", None
    return config, note


def what_can_leave(config=None) -> list[str]:
    """Plain sentences: what this run could send anywhere, given the environment and config."""
    if active():
        return ["Offline mode is on: nothing can leave this computer."]
    out = []
    keys = [k for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY") if os.environ.get(k)]
    if keys and (config is None or config.summary.provider != "none"):
        out.append(f"An AI summary is possible ({', '.join(keys)} is set): the model would receive names, counts "
                   f"and headline values, not the rows.")
    if config is not None and any(s.type == "gsheet" for s in config.sources):
        out.append("A Google Sheet is downloaded from Google.")
    if config is not None and any(getattr(s, "download", None) for s in config.sources):
        out.append("A source file is downloaded from the address in the config.")
    return out or ["Nothing: no AI key is set and every source is a file on this computer."]
