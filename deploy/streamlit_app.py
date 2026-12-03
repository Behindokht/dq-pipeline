"""Entry point for the hosted demo (Streamlit Community Cloud).

Hosted mode is switched on here, before dq-pipeline is imported, so the demo can
never run without it: each session's SQL is locked to its own folder, settings
files cannot point elsewhere, uploads are limited and no LLM key is used
(see src/dqp/hosted.py). Locally, use `dqp gui` instead.

The demo runs the code of this checkout, which Streamlit updates on every push to
main, not the copy requirements.txt installed when the app was first built (that one
brings the dependencies). The server process keeps imported modules, so when the
checked-out code has changed since dqp was imported, dqp is imported again.
"""

import os
import runpy
import sys
from pathlib import Path

os.environ["DQP_HOSTED"] = "1"

SRC = Path(__file__).resolve().parents[1] / "src"


def checkout_signature(src: Path = SRC) -> str:
    """Changes whenever a file of the package in this checkout changes."""
    files = sorted(p for p in (src / "dqp").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    return "|".join(f"{p.relative_to(src)}:{p.stat().st_mtime_ns}:{p.stat().st_size}" for p in files)


def use_checkout() -> None:
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    sig = checkout_signature()
    loaded = sys.modules.get("dqp")
    stale = loaded is not None and (getattr(loaded, "_checkout_signature", None) != sig
                                    or not str(getattr(loaded, "__file__", "")).startswith(str(SRC)))
    if stale:
        for name in [m for m in sys.modules if m == "dqp" or m.startswith("dqp.")]:
            del sys.modules[name]
    import dqp
    dqp._checkout_signature = sig


if __name__ == "__main__":
    use_checkout()
    from dqp.gui import APP  # after the switch and the path, on purpose

    runpy.run_path(str(APP))
