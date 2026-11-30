"""Windows and macOS. Most analysts work on Windows, where Python's default text encoding
is not UTF-8 (cp1252): every text file this project reads or writes must say encoding=.
This test reads the source itself, so it fails on Linux too, before Windows CI would."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _mode(call: ast.Call, pos: int) -> str:
    for k in call.keywords:
        if k.arg == "mode" and isinstance(k.value, ast.Constant):
            return str(k.value.value)
    if len(call.args) > pos and isinstance(call.args[pos], ast.Constant):
        return str(call.args[pos].value)
    return "r"


def text_io_without_encoding(path: Path) -> list[str]:
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call) or any(k.arg == "encoding" for k in node.keywords):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
        if name in ("read_text", "write_text"):
            out.append(f"{path.relative_to(ROOT)}:{node.lineno} {name}()")
        elif name == "open" and isinstance(f, ast.Name) and "b" not in _mode(node, 1):
            out.append(f"{path.relative_to(ROOT)}:{node.lineno} open()")
        elif name == "open" and isinstance(f, ast.Attribute) and not (
                isinstance(f.value, ast.Name) and f.value.id in ("z", "zf", "zipfile", "urllib", "tarfile")) \
                and "b" not in _mode(node, 0) and not node.args[1:]:
            out.append(f"{path.relative_to(ROOT)}:{node.lineno} .open()")
    return out


def test_every_text_file_names_its_encoding():
    files = [*(ROOT / "src").rglob("*.py"), *(ROOT / "tests").rglob("*.py")]
    found = [hit for p in files for hit in text_io_without_encoding(p)]
    assert found == [], "\n".join(found)


def test_cli_output_to_a_non_utf8_log_does_not_crash(tmp_path):
    """What a Windows scheduled task does: stdout to a file, in the ANSI code page."""
    import os
    import subprocess
    import sys

    src = tmp_path / "fa.csv"
    src.write_text("تاریخ,مبلغ,نام\n2026-01-01,10,علی\n2026-01-02,20,رضا\n", encoding="utf-8")
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"dataset: fa\noutput_dir: {tmp_path / 'out'}\nsources:\n- {{name: fa, type: csv, path: {src}}}\n"
                   "validation:\n  rules:\n  - {table: fa, between: {column: مبلغ, min: 15}, severity: warn}\n",
                   encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    r = subprocess.run([sys.executable, "-m", "dqp.cli", "run", str(cfg), "-v"], capture_output=True, env=env)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert "مبلغ" in r.stdout.decode("utf-8")
