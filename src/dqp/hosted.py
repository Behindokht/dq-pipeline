"""Hosted mode: the browser app on a public server, where strangers upload files.

Switched on with DQP_HOSTED=1 (or `dqp gui --hosted`). Off, nothing here changes
anything. On, it closes what is fine on your own computer but not on a server:

- SQL. Rules and cleaning conditions are SQL, and DuckDB SQL can read any file the
  server can (read_text('/etc/passwd')), write files, reach the network and install
  extensions. Every connection is locked to the session's own folder: external
  access off, that folder the only one allowed, no extensions loaded or installed,
  settings locked so a query cannot unlock them. 1 GB memory, 2 threads, and a query
  still running after RUN_SECONDS is interrupted.
- Paths. A settings file can name any path (sources, output folder, an earlier run,
  a pinned schema). Every path must lie inside the session's folder; downloads named
  in a settings file are refused (a Google Sheets link only ever reaches Google).
- The API key. The server's LLM key is not used for strangers' data, and a settings
  file cannot send it elsewhere (summary: base_url): the summary is always the
  built-in template.
- Size. Uploads are capped at MAX_UPLOAD_MB, and an Excel file (a zip) may not
  unpack to more than MAX_UNZIPPED_MB, so a small "zip bomb" cannot fill the memory.
- Leftovers. Session folders are removed when the session ends, and after
  STALE_AFTER seconds at the latest.
"""

from __future__ import annotations

import contextlib
import os
import threading
import weakref
import zipfile
from contextvars import ContextVar
from pathlib import Path

import duckdb

ENV = "DQP_HOSTED"
MAX_UPLOAD_MB = 50
MAX_UNZIPPED_MB = 200
MAX_ZIP_ENTRIES = 5000
RUN_SECONDS = 180
MEMORY = "1GB"
THREADS = 2
STALE_AFTER = 3600

_root: ContextVar[tuple[Path, ...] | None] = ContextVar("dqp_hosted_root", default=None)


class HostedError(Exception):
    """Something the hosted demo does not allow. The message is for the visitor."""


def active() -> bool:
    return os.environ.get(ENV, "").strip().lower() in ("1", "true", "yes", "on")


def use_root(*paths: str | Path) -> None:
    """The folders SQL may touch: in hosted mode the session's folder (set by the GUI per
    script run); in offline mode the folders the run needs. The first holds DuckDB's
    temporary files."""
    _root.set(tuple(Path(p).resolve() for p in paths) or None)


def session_root() -> Path:
    roots = _root.get()
    if not roots:                         # fail closed: no folder, no data access
        raise HostedError("hosted or offline mode is on but no folder is set, so no data can be read")
    return roots[0]


def connect(database: str | Path = ":memory:", read_only: bool = False) -> duckdb.DuckDBPyConnection:
    """duckdb.connect, locked to the allowed folders in hosted or offline mode: no other
    files, no network, no extensions, settings locked. Hosted adds memory and time limits."""
    from dqp import privacy
    is_hosted = active()
    if not (is_hosted or privacy.active()):
        return duckdb.connect(str(database), read_only=read_only)
    root = session_root()
    config = {"autoinstall_known_extensions": False, "autoload_known_extensions": False}
    if is_hosted:
        config |= {"memory_limit": MEMORY, "threads": THREADS}
    con = duckdb.connect(str(database), read_only=read_only, config=config)
    tmp = root / ".duckdb_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    folders = ", ".join("'" + str(r).replace("'", "''") + os.sep + "'" for r in _root.get())
    con.execute(f"SET allowed_directories=[{folders}]")
    con.execute(f"SET temp_directory='{str(tmp).replace(chr(39), chr(39) * 2)}'")
    con.execute("SET disabled_filesystems = 'HTTPFileSystem,S3FileSystem'")
    con.execute("SET enable_external_access=false")
    con.execute("SET lock_configuration=true")
    if is_hosted:
        timer = threading.Timer(RUN_SECONDS, _interrupt, [weakref.ref(con)])
        timer.daemon = True
        timer.start()
    return con


def _interrupt(ref) -> None:
    con = ref()
    if con is not None:
        with contextlib.suppress(Exception):       # already closed
            con.interrupt()


def _inside(path, root: Path, what: str) -> None:
    p = Path(path)
    if not p.is_absolute() or not p.resolve().is_relative_to(root):
        raise HostedError(f"{what} ({p.name or path}) is not one of the files uploaded in this session. "
                          f"On the hosted demo only uploaded files can be used")


def check_path(path, what: str) -> None:
    """A file the hosted demo is asked to read must be in the session's folder."""
    _inside(path, session_root(), what)


def check_config(config, compare_to=None):
    """Refuse paths outside the session's folder and downloads; switch the LLM off.
    Returns the config (changed in place) and a note for the run log."""
    root = session_root()
    for s in config.sources:
        if s.type in ("csv", "excel"):
            if getattr(s, "download", None):
                raise HostedError(f"source {s.name} is downloaded from {s.download.url}, and downloads are "
                                  f"switched off on the hosted demo. Upload the file instead")
            _inside(s.path, root, f"source {s.name}")
        elif s.type == "gsheet":
            _inside(s.cache_dir, root, f"the download folder of {s.name}")
    _inside(config.output_dir, root, "the output folder")
    cmp = config.comparison
    for value, what in ((compare_to, "the earlier run"), (cmp.schema_file, "the pinned schema")):
        if value:
            _inside(value, root, what)
    if cmp.baseline not in ("previous", "none"):
        _inside(cmp.baseline, root, "the earlier run")
    note = None
    if config.summary.provider != "none" or config.summary.base_url:
        note = (f"summary: provider {config.summary.provider} switched off on the hosted demo; "
                f"the built-in template wrote the summary")
    config.summary.provider, config.summary.base_url = "none", None
    return config, note


def check_upload(name: str, data: bytes) -> None:
    """Size limits for a file a visitor uploads (or a sheet downloaded for them)."""
    if not active():
        return
    mb = len(data) / 1e6
    if mb > MAX_UPLOAD_MB:
        raise HostedError(f"{name} is {mb:.0f} MB; the hosted demo takes files up to {MAX_UPLOAD_MB} MB. "
                          f"Install dq-pipeline to check bigger files on your own computer")
    if data[:4] == b"PK\x03\x04":         # xlsx / xlsm: a zip
        import io
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = z.infolist()
        except zipfile.BadZipFile:
            return                         # the reader says so in its own words
        unpacked = sum(i.file_size for i in infos) / 1e6
        if len(infos) > MAX_ZIP_ENTRIES or unpacked > MAX_UNZIPPED_MB:
            raise HostedError(f"{name} unpacks to {unpacked:,.0f} MB in {len(infos):,} parts; the hosted demo "
                              f"reads workbooks up to {MAX_UNZIPPED_MB} MB unpacked")
