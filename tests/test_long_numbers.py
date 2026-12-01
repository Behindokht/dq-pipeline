"""Whole numbers with more than 15 digits (IDs, card-like numbers, EANs): a DOUBLE keeps
about 15 digits, so 12345678901234567890 became 12345678901234567000, without a word."""

from __future__ import annotations

import duckdb
import openpyxl
import yaml

from dqp.export import export_run
from dqp.init import analyse, build_config
from dqp.pipeline import run

LONG = ("ref,amount\n"
        "12345678901234567890,1\n"
        "98765432109876543210,2\n"
        "1234567890123456789,3\n"
        "42,4\n")


def write(tmp_path, text=LONG, name="ref"):
    p = tmp_path / f"{name}.csv"
    p.write_text(text, encoding="utf-8")
    return p


def run_plain(tmp_path):
    cfg = {"config_version": 1, "dataset": "ref", "output_dir": str(tmp_path / "out"), "summary": {"provider": "none"},
           "sources": [{"name": "ref", "type": "csv", "path": str(write(tmp_path))}]}
    p = tmp_path / "ref.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return run(p)


def test_every_digit_is_kept_even_without_any_setting(tmp_path):
    log = run_plain(tmp_path)
    con = duckdb.connect(log["db_path"], read_only=True)
    try:
        typ = {r[0]: r[1] for r in con.execute("DESCRIBE stg_ref").fetchall()}["ref"]
        got = [str(r[0]) for r in con.execute("SELECT ref FROM stg_ref ORDER BY _row").fetchall()]
    finally:
        con.close()
    assert typ == "HUGEINT"
    assert got == ["12345678901234567890", "98765432109876543210", "1234567890123456789", "42"]
    assert any("more than 15 digits" in h["text"] for h in log["highlights"])


def test_excel_and_csv_get_every_digit(tmp_path):
    out = tmp_path / "out"
    run_plain(tmp_path)
    export_run(out, "xlsx", out=tmp_path / "x")
    ws = openpyxl.load_workbook(tmp_path / "x" / "ref.xlsx").active
    assert [c.value for c in ws["A"][1:]] == ["12345678901234567890", "98765432109876543210",
                                              "1234567890123456789", "42"]       # as text: Excel keeps 15 digits
    export_run(out, "csv", out=tmp_path / "c")
    assert "12345678901234567890" in (tmp_path / "c" / "stg_ref.csv").read_text(encoding="utf-8")


def test_init_suggests_text_and_says_why(tmp_path):
    an = analyse(write(tmp_path))
    s = next(s for s in an.suggestions if s.section == "text_columns")
    assert s.config == ["ref"] and "more than 15 digits" in s.note and "12345678901234567890" in s.note
    text, _ = build_config(write(tmp_path))
    assert "ref: [ref]" in text


def test_ids_and_long_numbers_on_one_table_are_both_kept(tmp_path):
    src = write(tmp_path, "customer_id,ref,amount\n1,12345678901234567890,1\n2,98765432109876543210,2\n", "two")
    an = analyse(src)
    texts = [s for s in an.suggestions if s.section == "text_columns"]
    assert [s.config for s in texts] == [["customer_id"], ["ref"]]
    assert an.config(texts)["text_columns"] == {"two": ["customer_id", "ref"]}


def test_ordinary_numbers_are_unchanged(tmp_path):
    an = analyse(write(tmp_path, "amount\n" + "".join(f"{i * 1000003}\n" for i in range(1, 20)), "plain"))
    num = an.profiles["raw_plain"]["columns_profile"]["amount"]["numeric"]
    assert num["integers"] and num["long_digits"] == 0
