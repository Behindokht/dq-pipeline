"""A report sheet: a title, a group row with merged cells (Q1 over Units and Revenue), a
unit row whose first cell is empty, and only a few data rows. The two header rows become
one name per column; the unit row is not data."""

from __future__ import annotations

import openpyxl
import pytest

from dqp.init import analyse


def report(tmp_path, data_rows, total_formulas=True):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sales 2026"
    ws.append(["Monthly sales report"])
    ws.append([])
    ws.append(["Region", "Q1", None, "Q2", None])
    ws.merge_cells("B3:C3")
    ws.merge_cells("D3:E3")
    ws.append([None, "Units", "Revenue", "Units", "Revenue"])
    for r in data_rows:
        ws.append(r)
    if total_formulas:                    # formulas never calculated: no values saved in the file
        ws.append(["Total", "=SUM(B5:B6)", "=SUM(C5:C6)", "=SUM(D5:D6)", "=SUM(E5:E6)"])
    p = tmp_path / "report.xlsx"
    wb.save(p)
    return p


@pytest.mark.parametrize("rows", [
    [["North", 10, 1000.5, 12, 1200], ["South", 7, 700.0, 9, 900]],                       # two rows only
    [["North", 10, 1000.5, 12, 1200], ["South", 7, 700.0, 9, 900], ["East", 1, 2.0, 3, 4]],
])
def test_group_and_unit_rows_make_one_name(tmp_path, rows):
    an = analyse(report(tmp_path, rows))
    assert an.source["sheets"] == [{"sheet": "Sales 2026", "header_rows": [2, 3]}]
    cols = an.profiles["raw_report__sales_2026"]["columns_profile"]
    assert list(cols) == ["Region", "Q1 Units", "Q1 Revenue", "Q2 Units", "Q2 Revenue"]
    assert {c: p["inferred_type"] for c, p in cols.items() if c != "Region"} == dict.fromkeys(list(cols)[1:], "numeric")


def test_the_totals_row_under_it_is_proposed_too(tmp_path):
    an = analyse(report(tmp_path, [["North", 10, 1000.5, 12, 1200], ["South", 7, 700.0, 9, 900]]))
    assert any("totals row" in s.note for s in an.suggestions)
