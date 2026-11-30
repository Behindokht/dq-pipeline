"""CSV files often write a missing value as a word or a sign: N/A, -, NULL, ?. Read as text,
one such cell makes a whole number column "text" and hides that values are missing. The
markers are a setting of the source (na_values), detected by init and shown in the GUI;
nothing is replaced unless the setting lists it."""

from __future__ import annotations

import duckdb
import yaml

from dqp.init import analyse, build_config, detect_csv
from dqp.pipeline import run

SALES = ("day,amount,qty,note\n"
         "2026-01-01,10.5,1,first\n"
         "2026-01-02,N/A,2,-\n"
         "2026-01-03,-,?,ok\n"
         "2026-01-04,12.0,NULL,fine\n"
         "2026-01-05,13.5,5,-\n"
         "2026-01-06,#N/A,6,good\n")


def write(tmp_path, text, name="sales"):
    p = tmp_path / f"{name}.csv"
    p.write_text(text, encoding="utf-8")
    return p


def test_markers_in_number_columns_are_detected(tmp_path):
    s = detect_csv(write(tmp_path, SALES))
    assert s["na_values"] == ["#N/A", "-", "?", "N/A", "NULL"]


def test_a_dash_only_in_a_text_column_is_not_a_marker(tmp_path):
    s = detect_csv(write(tmp_path, "id,note\n1,-\n2,ok\n3,-\n"))
    assert "na_values" not in s


def test_unambiguous_markers_count_in_any_column(tmp_path):
    s = detect_csv(write(tmp_path, "id,city\n1,Delft\n2,N/A\n3,NULL\n"))
    assert s["na_values"] == ["N/A", "NULL"]


def test_init_writes_them_and_says_what_else_they_empty(tmp_path):
    text, notes = build_config(write(tmp_path, SALES))
    src = yaml.safe_load(text)["sources"][0]
    assert src["na_values"] == ["#N/A", "-", "?", "N/A", "NULL"]
    assert any("missing-value marker" in n for n in notes)
    assert any("note" in n and "'-'" in n and "also become empty" in n for n in notes)   # said, not hidden
    an = analyse(write(tmp_path, SALES))
    amount = an.profiles["raw_sales"]["columns_profile"]["amount"]
    assert amount["inferred_type"] == "numeric" and amount["nulls"] == 3          # was "text", 0 missing


def test_the_run_reads_markers_as_empty_and_numbers_as_numbers(tmp_path):
    src = write(tmp_path, SALES)
    cfg = {"config_version": 1, "dataset": "sales", "output_dir": str(tmp_path / "out"),
           "summary": {"provider": "none"},
           "sources": [{"name": "sales", "type": "csv", "path": str(src), "na_values": ["N/A", "-", "?", "NULL", "#N/A"]}]}
    p = tmp_path / "sales.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    log = run(p)
    assert log["status"] == "success", log.get("error")
    con = duckdb.connect(log["db_path"], read_only=True)
    try:
        types = dict(con.execute("SELECT column_name, data_type FROM information_schema.columns "
                                 "WHERE table_name = 'stg_sales'").fetchall())
        amount = [r[0] for r in con.execute('SELECT amount FROM stg_sales ORDER BY _row').fetchall()]
    finally:
        con.close()
    assert types["amount"] in ("DOUBLE", "DECIMAL(18,3)") and types["qty"] == "BIGINT"
    assert amount == [10.5, None, None, 12.0, 13.5, None]


def test_without_the_setting_nothing_is_replaced(tmp_path):
    src = write(tmp_path, SALES)
    cfg = {"config_version": 1, "dataset": "sales", "output_dir": str(tmp_path / "out"),
           "summary": {"provider": "none"}, "sources": [{"name": "sales", "type": "csv", "path": str(src)}]}
    p = tmp_path / "sales.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    log = run(p)
    con = duckdb.connect(log["db_path"], read_only=True)
    try:
        raw = [r[0] for r in con.execute('SELECT amount FROM raw_sales').fetchall()]
    finally:
        con.close()
    assert "N/A" in raw and "-" in raw
