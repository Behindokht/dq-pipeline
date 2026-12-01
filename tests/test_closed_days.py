"""A daily file with no rows on any Sunday: a shop shut on Sundays, or a feed that broke?
Detected closed days are said in a check of their own; the settings can state them, or
switch detection off so a missing Sunday counts as a gap."""

from __future__ import annotations

import datetime as dt

import pytest
import yaml
from pydantic import ValidationError

from dqp.config import DatasetConfig
from dqp.init import analyse, build_config
from dqp.pipeline import run

START = dt.date(2026, 1, 1)
NO_SUNDAYS = "date,amount\n" + "".join(f"{START + dt.timedelta(d)},{d}\n" for d in range(60)
                                      if (START + dt.timedelta(d)).weekday() != 6)


def run_with(tmp_path, closed=None, name="shop"):
    src = tmp_path / f"{name}.csv"
    src.write_text(NO_SUNDAYS, encoding="utf-8")
    cfg = {"config_version": 1, "dataset": name, "output_dir": str(tmp_path / f"out_{closed}"),
           "summary": {"provider": "none"}, "sources": [{"name": name, "type": "csv", "path": str(src)}]}
    if closed is not None:
        cfg["profiling"] = {"closed_days": closed}
    p = tmp_path / f"{name}_{closed}.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return run(p)


def check(log, kind, stage="staging"):
    return [c for c in log["checks"].values() if c["kind"] == kind and c["stage"] == stage]


def test_detected_closed_days_are_said_in_a_check_of_their_own(tmp_path):
    log = run_with(tmp_path)
    c = check(log, "closed_days_known")[0]
    assert c["status"] == "INFO" and "no rows on any Sunday" in c["detail"] and "closed_days: none" in c["detail"]
    assert check(log, "no_missing_periods")[0]["status"] == "PASS"


def test_stated_closed_days_pass(tmp_path):
    log = run_with(tmp_path, ["sun"])
    assert check(log, "closed_days_known")[0]["status"] == "PASS"
    assert check(log, "no_missing_periods")[0]["status"] == "PASS"


def test_switched_off_a_missing_sunday_is_a_gap(tmp_path):
    log = run_with(tmp_path, "none")
    assert not check(log, "closed_days_known")
    gaps = check(log, "no_missing_periods")[0]
    assert gaps["status"] == "WARN" and gaps["failing"] == 8                 # the 8 Sundays in 60 days


def test_the_setting_is_checked():
    with pytest.raises(ValidationError, match="not a weekday"):
        DatasetConfig.model_validate({"dataset": "x", "sources": [{"name": "x", "type": "csv", "path": "x.csv"}],
                                      "profiling": {"closed_days": ["Sundays", "Funday"]}})
    ok = DatasetConfig.model_validate({"dataset": "x", "sources": [{"name": "x", "type": "csv", "path": "x.csv"}],
                                       "profiling": {"closed_days": ["saturday", "Sun"]}})
    assert ok.profiling.closed_days == ["Sat", "Sun"]


def test_init_states_what_it_found(tmp_path):
    src = tmp_path / "shop.csv"
    src.write_text(NO_SUNDAYS, encoding="utf-8")
    text, _ = build_config(src)
    assert "closed_days: [Sun]" in text and "No rows on any Sunday" in text
    assert yaml.safe_load(text)["profiling"] == {"closed_days": ["Sun"]}
    assert analyse(src).config()["profiling"] == {"closed_days": ["Sun"]}
