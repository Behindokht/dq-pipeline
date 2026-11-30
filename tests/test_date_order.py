"""Dates like 01/02/2026 where no day is above 12: 1 February or January 2? The values
cannot say, so a person does (profiling.date_order). Never decided silently."""

from __future__ import annotations

import duckdb
import pytest
import yaml
from pydantic import ValidationError

from dqp.config import DatasetConfig
from dqp.init import analyse, build_config
from dqp.pipeline import run

AMB = "day,amount\n" + "".join(f"{d:02d}/02/2026,{d}\n" for d in range(1, 7))
CLEAR = "day,amount\n" + "".join(f"{d:02d}/02/2026,{d}\n" for d in range(10, 16))   # 13/02: day first


def write(tmp_path, text, name="amb"):
    p = tmp_path / f"{name}.csv"
    p.write_text(text, encoding="utf-8")
    return p


def run_with(tmp_path, text, order=None, name="amb"):
    cfg = {"config_version": 1, "dataset": name, "output_dir": str(tmp_path / f"out_{order}"),
           "summary": {"provider": "none"}, "sources": [{"name": name, "type": "csv", "path": str(write(tmp_path, text, name))}]}
    if order:
        cfg["profiling"] = {"date_order": order}
    p = tmp_path / f"{name}_{order}.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return run(p)


def first_date(log, name="amb"):
    con = duckdb.connect(log["db_path"], read_only=True)
    try:
        return str(con.execute(f"SELECT min(day) FROM stg_{name}").fetchall()[0][0])
    finally:
        con.close()


def test_the_setting_decides_how_ambiguous_dates_are_read(tmp_path):
    assert first_date(run_with(tmp_path, AMB, "day_first")) == "2026-02-01"
    assert first_date(run_with(tmp_path, AMB, "month_first")) == "2026-01-02"


def test_without_the_setting_it_is_day_first_and_said(tmp_path):
    log = run_with(tmp_path, AMB)
    assert first_date(log) == "2026-02-01"
    assert "read day first" in log["date_order_note"]
    check = next(c for c in log["checks"].values() if c["kind"] == "date_order_known")
    assert check["status"] == "WARN" and "profiling.date_order is not set" in check["detail"]


def test_with_the_setting_the_check_passes_and_no_note(tmp_path):
    log = run_with(tmp_path, AMB, "month_first")
    check = next(c for c in log["checks"].values() if c["kind"] == "date_order_known")
    assert check["status"] == "PASS" and "date_order_note" not in log


def test_values_that_decide_are_not_overruled_or_asked(tmp_path):
    log = run_with(tmp_path, CLEAR, None, "clear")
    assert first_date(log, "clear") == "2026-02-10"
    assert "date_order_note" not in log
    assert not [c for c in log["checks"].values() if c["kind"] == "date_order_known"]
    assert analyse(write(tmp_path, CLEAR, "clear")).ambiguous_dates == []


def test_init_asks_and_the_file_does_not_load_until_answered(tmp_path):
    text, notes = build_config(write(tmp_path, AMB))
    assert "date_order: '?'" in text and "01/02/2026" in text
    assert any("answer date_order" in n for n in notes)
    assert "date_coverage" not in text                       # depends on the answer: not suggested yet
    with pytest.raises(ValidationError, match="say how a date like 01/02/2026 is meant"):
        DatasetConfig.model_validate(yaml.safe_load(text))
    answered = yaml.safe_load(text.replace("date_order: '?'", "date_order: 'month_first'"))
    assert DatasetConfig.model_validate(answered).profiling.date_order == "month_first"
