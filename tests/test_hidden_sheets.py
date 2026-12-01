"""Hidden sheets in a workbook usually hold lookups or old versions. dqp init leaves them
out and says so, with a line to add them back; a run that reads them says they are hidden."""

from __future__ import annotations

import openpyxl
import yaml

from dqp.init import analyse, build_config
from dqp.pipeline import run


def workbook(tmp_path, only_hidden=False):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sales"
    for r in [["region", "units"], ["North", 1], ["South", 2]]:
        ws.append(r)
    h = wb.create_sheet("Lookup")
    for r in [["code", "name"], ["N", "North"], ["S", "South"]]:
        h.append(r)
    h.sheet_state = "hidden"
    v = wb.create_sheet("Old")
    for r in [["region", "units"], ["North", 9]]:
        v.append(r)
    v.sheet_state = "veryHidden"
    if only_hidden:                    # Excel wants one visible sheet: an empty cover
        wb.create_sheet("Cover", 0)
        wb.active = 0
        ws.sheet_state = "hidden"
    p = tmp_path / "book.xlsx"
    wb.save(p)
    return p


def test_hidden_sheets_are_left_out_and_said(tmp_path):
    an = analyse(workbook(tmp_path))
    assert [s["sheet"] for s in an.source["sheets"]] == ["Sales"]
    assert [h["sheet"] for h in an.hidden_sheets] == ["Lookup", "Old"]
    assert any("'Lookup' is hidden" in n for n in an.notes) and any("'Old' is very hidden" in n for n in an.notes)
    text, _ = build_config(workbook(tmp_path))
    assert "#   - {sheet: Lookup, header_rows: 0}" in text
    added = yaml.safe_load(text.replace("#   - {sheet: Lookup", "  - {sheet: Lookup"))   # one '#' less: back in
    assert [s["sheet"] for s in added["sources"][0]["sheets"]] == ["Sales", "Lookup"]


def test_a_run_that_reads_a_hidden_sheet_says_so(tmp_path):
    cfg = {"config_version": 1, "dataset": "book", "output_dir": str(tmp_path / "out"), "summary": {"provider": "none"},
           "sources": [{"name": "book", "type": "excel", "path": str(workbook(tmp_path))}]}     # sheets: all
    p = tmp_path / "book.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    log = run(p)
    notes = {ld["sheet"]: ld["notes"] for ld in log["loads"]}
    assert "the sheet is hidden in the workbook" in notes["Lookup"]
    assert "the sheet is very hidden in the workbook" in notes["Old"]
    assert not any("hidden" in n for n in notes["Sales"])


def test_when_every_table_is_hidden_they_are_read(tmp_path):
    an = analyse(workbook(tmp_path, only_hidden=True))
    assert an.source["sheets"] and any("every sheet with a table is hidden" in n for n in an.notes)
