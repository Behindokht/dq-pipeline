"""Totals rows (Total, Subtotal, Totaal ...) inside a table are not data: counted as data,
every sum over the column counts them twice. dqp init proposes setting them aside, with a
reason the person writes, and checks whether they really add up the rows they close."""

from __future__ import annotations

import duckdb
import openpyxl
import yaml

from dqp.init import analyse, build_config
from dqp.pipeline import run
from test_init import accept_all

ROWS = ([["region", "product", "units", "revenue"]]
        + [["North", f"p{i}", i, i * 10.0] for i in range(1, 6)] + [["Subtotal North", None, 15, 150.0]]
        + [["South", f"q{i}", i, i * 20.0] for i in range(1, 4)] + [["Subtotal South", None, 6, 120.0]]
        + [["Total", None, 21, 270.0]])


def workbook(tmp_path, rows=ROWS, name="sales"):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sales"
    for r in rows:
        ws.append(r)
    p = tmp_path / f"{name}.xlsx"
    wb.save(p)
    return p


def totals_step(an):
    return next(s for s in an.suggestions if s.section == "cleaning" and "totals row" in s.note)


def test_subtotals_and_the_total_are_found_and_checked(tmp_path):
    an = analyse(workbook(tmp_path))
    s = totals_step(an)
    assert s.needs_reason and an.profiles["raw_sales__sales"]["totals"]["rows"] == [6, 10, 11]
    assert "3 totals row(s)" in s.note
    assert "row 6 equals the sum of the rows above it (5 rows) in units, revenue" in s.note
    assert "row 10 equals the sum of the rows since the previous total (3 rows)" in s.note


def test_accepted_the_sums_are_right_again(tmp_path):
    text, _ = build_config(workbook(tmp_path))
    assert "TODO: why these rows are not data (totals of other rows?)" in text
    cfg = accept_all(text)
    cfg["output_dir"], cfg["summary"] = str(tmp_path / "out"), {"provider": "none"}
    p = tmp_path / "sales.yaml"
    p.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    log = run(p)
    assert log["status"] == "success", log.get("error")
    con = duckdb.connect(log["db_path"], read_only=True)
    try:
        units, n = con.execute("SELECT sum(units), count(*) FROM stg_sales__sales").fetchall()[0]
        set_aside = [r[0] for r in con.execute("SELECT region FROM rejected_sales__sales ORDER BY _row").fetchall()]
    finally:
        con.close()
    assert (units, n) == (21, 8)                            # was 63: every unit counted three times
    assert set_aside == ["Subtotal North", "Subtotal South", "Total"]


def test_a_product_called_total_is_not_a_totals_row(tmp_path):
    rows = [["category", "product", "price"], ["Gym", "Total Gym XL", 300.0], ["Gym", "Bench", 90.0],
            ["Food", "Summer salad", 7.5], ["Food", "Sum dim", 6.0]]
    an = analyse(workbook(tmp_path, rows, "shop"))
    assert "totals" not in an.profiles["raw_shop__sales"]
    assert not [s for s in an.suggestions if "totals row" in s.note]


def test_dutch_and_german_words(tmp_path):
    for word in ("Totaal", "Eindtotaal", "Subtotaal", "Summe", "Gesamt", "Grand total", "TOTAL:"):
        rows = [["team", "hours"], ["A", 10], ["B", 5], [word, 15]]
        an = analyse(workbook(tmp_path, rows, "w"))
        assert an.profiles["raw_w__sales"].get("totals", {}).get("rows") == [3], word
