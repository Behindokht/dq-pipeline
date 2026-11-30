"""Formatted numbers end to end: init proposes parse_numbers, the run reads the values,
and what cannot be read is counted. An ambiguous decimal mark is asked, never guessed."""

from __future__ import annotations

import duckdb
import pytest
import yaml
from pydantic import ValidationError

from dqp.config import DatasetConfig
from dqp.init import analyse, build_config
from dqp.pipeline import run
from test_init import accept_all

FMT = ('day,price_eu,price_us,share,result,plain\n'
       '2026-01-01,"€ 1.234,50","$1,234.50",12%,(1200),5\n'
       '2026-01-02,"€ 987,00","$987.00",3.5%,300,6\n'
       '2026-01-03,"€ 12.345,10","$12,345.10",100%,(15),7\n'
       '2026-01-04,"€ 5,25","$5.25",0%,42,8\n'
       '2026-01-05,"€ 7,00","see note",1%,9,9\n'
       '2026-01-06,"€ 8,10","$8.10",2%,10,10\n'
       '2026-01-07,"€ 9,99","$9.99",4%,11,11\n'
       '2026-01-08,"€ 1,00","$1.00",5%,12,12\n'
       '2026-01-09,"€ 2,00","$2.00",6%,13,13\n'
       '2026-01-10,"€ 3,00","$3.00",7%,14,14\n'
       '2026-01-11,"€ 4,00","$4.00",8%,15,15\n')


def accepted_run(tmp_path, text, name="fmt"):
    src = tmp_path / f"{name}.csv"
    src.write_text(text, encoding="utf-8")
    cfg_text, _ = build_config(src, name)
    cfg = accept_all(cfg_text)
    cfg["output_dir"], cfg["summary"] = str(tmp_path / "out"), {"provider": "none"}
    p = tmp_path / f"{name}.yaml"
    p.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return cfg, run(p)


def test_init_proposes_one_step_per_decimal_mark(tmp_path):
    src = tmp_path / "fmt.csv"
    src.write_text(FMT, encoding="utf-8")
    steps = [s.config["parse_numbers"] for s in analyse(src).suggestions if "parse_numbers" in s.config]
    assert {"columns": ["price_us", "share", "result"], "decimal": "."} in steps
    assert {"columns": ["price_eu"], "decimal": ","} in steps
    assert not any("plain" in s["columns"] or "day" in s["columns"] for s in steps)


def test_accepting_it_gives_numbers_and_counts_what_could_not_be_read(tmp_path):
    _, log = accepted_run(tmp_path, FMT)
    assert log["status"] == "success", log.get("error")
    con = duckdb.connect(log["db_path"], read_only=True)
    try:
        types = {r[0]: r[1] for r in con.execute('DESCRIBE stg_fmt').fetchall()}
        rows = con.execute("SELECT price_eu, price_us, share, result FROM stg_fmt ORDER BY _row LIMIT 5").fetchall()
    finally:
        con.close()
    assert {types[c] for c in ("price_eu", "price_us", "share", "result")} == {"DOUBLE"}
    assert rows[0] == (1234.5, 1234.5, 12.0, -1200.0) and rows[2][3] == -15.0
    assert rows[4][1] is None                                             # 'see note' is not a number
    steps = [e for e in log["cleaning_log"] if e["action"] == "parse_numbers"]
    assert any("1 could not be read" in e["details"] for e in steps)
    assert any("12% is read as 12" in e["details"] for e in steps)
    losses = log["cleaning"]["stg_fmt"]                                   # and the general count of losses
    assert losses["rows_rejected"] == 0


def test_an_ambiguous_mark_is_asked(tmp_path):
    src = tmp_path / "amb.csv"
    src.write_text("day,amount\n" + "".join(f"2026-01-{d:02d},€ {d}.{d:03d}\n" for d in range(1, 9)),
                   encoding="utf-8")
    an = analyse(src)
    step = next(s for s in an.suggestions if "parse_numbers" in s.config)
    assert step.config["parse_numbers"]["decimal"] == "?" and "The values do not say" in step.needs_choice
    text, _ = build_config(src)
    assert "decimal: '?'" in text and "TODO: '.' or ','?" in text
    with pytest.raises(ValidationError, match="say which mark separates the decimals"):
        DatasetConfig.model_validate(accept_all(text))


def test_a_number_column_with_one_bracketed_value(tmp_path):
    rows = "".join(f"2026-01-{d:02d},{d * 10}\n" for d in range(1, 20)) + "2026-01-20,(50)\n"
    _, log = accepted_run(tmp_path, "day,amount\n" + rows, "acc")
    con = duckdb.connect(log["db_path"], read_only=True)
    try:
        last = con.execute("SELECT amount FROM stg_acc ORDER BY _row DESC LIMIT 1").fetchall()[0][0]
    finally:
        con.close()
    assert last == -50.0                                                   # was empty: a "cast loss"
