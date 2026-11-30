"""Exported files are opened in Excel. A text value such as `=cmd|' /C calc'!A0` must
arrive as that text, never as a formula; CSV keeps values as they are, says how many cells
start like a formula, and can escape them on request. Limits of Excel are said in words."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import openpyxl
import pytest
import yaml

from dqp.cli import main
from dqp.export import ExportError, _sheet_names, export_run
from dqp.pipeline import run

RISKY = ["=cmd|' /C calc'!A0", "+SUM(1,2)", "-2+3", "@SUM(A1)", "=HYPERLINK(\"http://x\")"]


def finished(tmp_path: Path) -> Path:
    src = tmp_path / "notes.csv"
    rows = [["id", "note", "amount"]] + [[i, v, i * 10] for i, v in enumerate(RISKY + ["plain", "a = b"], 1)]
    with src.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)
    cfg = {"dataset": "notes", "output_dir": str(tmp_path / "out"), "summary": {"provider": "none"},
           "sources": [{"name": "notes", "type": "csv", "path": str(src)}],
           "validation": {"generic": {"no_duplicate_dates": False}}}
    path = tmp_path / "notes.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    log = run(path)
    assert log["status"] == "success", log.get("error")
    return Path(cfg["output_dir"])


def test_excel_gets_text_never_a_formula(tmp_path):
    m = export_run(finished(tmp_path), "xlsx", out=tmp_path / "x", allow_failed=True)
    ws = openpyxl.load_workbook(tmp_path / "x" / "notes.xlsx")["stg_notes"]
    notes = {c.value: c.data_type for c in ws["B"][1:]}
    assert set(notes) == set(RISKY) | {"plain", "a = b"}              # values unchanged
    assert set(notes.values()) == {"s"}                               # every one a text cell
    assert m["files"][0]["cells_like_formulas"] == 5


def test_csv_keeps_values_and_counts_them(tmp_path):
    m = export_run(finished(tmp_path), "csv", out=tmp_path / "c", allow_failed=True)
    with (tmp_path / "c" / "stg_notes.csv").open(encoding="utf-8") as f:
        notes = [r["note"] for r in csv.DictReader(f)]
    assert notes[:5] == RISKY
    assert m["files"][0]["cells_like_formulas"] == 5 and m["formulas_escaped"] is False
    saved = json.loads((tmp_path / "c" / "export_manifest.json").read_text(encoding="utf-8"))
    assert saved["files"][0]["cells_like_formulas"] == 5


def test_csv_escape_formulas_on_request(tmp_path, capsys):
    run_dir = finished(tmp_path)
    assert main(["export", str(run_dir), "--out", str(tmp_path / "e"), "--escape-formulas", "--allow-failed"]) == 0
    with (tmp_path / "e" / "stg_notes.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["note"] for r in rows][:5] == ["'" + v for v in RISKY]
    assert rows[5]["note"] == "plain" and rows[0]["amount"] == "10"   # numbers are never touched
    assert json.loads((tmp_path / "e" / "export_manifest.json").read_text(encoding="utf-8"))["formulas_escaped"] is True


def test_cli_says_when_cells_look_like_formulas(tmp_path, capsys):
    assert main(["export", str(finished(tmp_path)), "--out", str(tmp_path / "w"), "--allow-failed"]) == 0
    out = capsys.readouterr().out
    assert "5 text cell(s) start with = + - or @" in out and "--escape-formulas" in out


def test_sheet_names_follow_excel_rules():
    names = ["stg_" + "x" * 40] * 12 + ["mart_a/b:c?", "History"]
    sheets = _sheet_names(names)
    assert all(len(s) <= 31 for s in sheets) and len(set(s.lower() for s in sheets)) == len(sheets)
    assert sheets[-2] == "mart_a_b_c_" and sheets[-1] == "History_"   # "History" is reserved by Excel


def test_too_many_rows_for_excel_is_said(tmp_path, monkeypatch):
    import dqp.export
    monkeypatch.setattr(dqp.export, "EXCEL_MAX_ROWS", 3)
    with pytest.raises(ExportError, match="more rows than an Excel sheet can hold.*csv or parquet"):
        export_run(finished(tmp_path), "xlsx", out=tmp_path / "x", allow_failed=True)
