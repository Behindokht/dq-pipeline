"""More ways people write dates: ISO with a time zone, two-digit years, month names
(English and Dutch). Each is read as a date, through the whole pipeline."""

from __future__ import annotations

import duckdb
import pytest
import yaml

from dqp.init import analyse
from dqp.pipeline import run


def staged(tmp_path, values, name="d"):
    src = tmp_path / f"{name}.csv"
    src.write_text("when,amount\n" + "".join(f'"{v}",{i}\n' for i, v in enumerate(values, 1)), encoding="utf-8")
    cfg = {"config_version": 1, "dataset": name, "output_dir": str(tmp_path / "out"), "summary": {"provider": "none"},
           "profiling": {"date_order": "day_first"},
           "sources": [{"name": name, "type": "csv", "path": str(src)}]}
    p = tmp_path / f"{name}.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    log = run(p)
    assert log["status"] == "success", log.get("error")
    con = duckdb.connect(log["db_path"], read_only=True)
    try:
        typ = con.execute(f"SELECT data_type FROM information_schema.columns WHERE table_name = 'stg_{name}' "
                          "AND column_name = 'when'").fetchall()[0][0]
        got = [str(r[0]) for r in con.execute(f'SELECT "when" FROM stg_{name} ORDER BY _row').fetchall()]
    finally:
        con.close()
    return typ, got, log


@pytest.mark.parametrize("values, expected", [
    (["01-02-26", "02-02-26", "13-02-26"], ["2026-02-01", "2026-02-02", "2026-02-13"]),
    (["31.12.99", "01.01.00", "15.06.68"], ["1999-12-31", "2000-01-01", "2068-06-15"]),          # the %y rule
    (["1 Feb 2026", "02-Feb-2026", "3 mrt 2026", "4 oktober 2026"],
     ["2026-02-01", "2026-02-02", "2026-03-03", "2026-10-04"]),
    (["February 1, 2026", "Mar 2 2026", "Sept 9, 2026"], ["2026-02-01", "2026-03-02", "2026-09-09"]),
])
def test_written_dates_become_dates(tmp_path, values, expected):
    typ, got, _ = staged(tmp_path, values)
    assert typ == "DATE" and got == expected


def test_times_with_a_zone_are_utc_and_without_are_kept(tmp_path):
    typ, got, log = staged(tmp_path, ["2026-01-01T10:00:00+01:00", "2026-01-01T10:00:00Z",
                                      "2026-01-01T23:30:00-0500", "2026-01-03 08:15"])
    assert typ == "TIMESTAMP"
    assert got == ["2026-01-01 09:00:00", "2026-01-01 10:00:00", "2026-01-02 04:30:00", "2026-01-03 08:15:00"]
    assert any("converted to UTC" in h["text"] and "mixes both" in h["text"] for h in log["highlights"])


def test_midnight_utc_dates_stay_dates(tmp_path):
    typ, got, _ = staged(tmp_path, ["2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"])
    assert typ == "DATE" and got == ["2026-01-01", "2026-01-02"]


def test_an_impossible_date_is_counted_not_invented(tmp_path):
    _, got, log = staged(tmp_path, ["1 Feb 2026", "30 Feb 2026", "2 Feb 2026", "3 Feb 2026", "4 Feb 2026",
                                    "5 Feb 2026", "6 Feb 2026", "7 Feb 2026", "8 Feb 2026", "9 Feb 2026",
                                    "10 Feb 2026", "11 Feb 2026", "12 Feb 2026", "13 Feb 2026", "14 Feb 2026",
                                    "15 Feb 2026", "16 Feb 2026", "17 Feb 2026", "18 Feb 2026", "19 Feb 2026",
                                    "20 Feb 2026"])
    assert got[1] == "None"
    check = next(c for c in log["checks"].values() if c["kind"] == "values_fit_type" and c["stage"] == "raw")
    assert check["failing"] == 1 and check["examples"][0]["value"] == "30 Feb 2026"


def test_two_digit_years_are_asked_about_like_four_digit_ones(tmp_path):
    src = tmp_path / "amb.csv"
    src.write_text("day,amount\n" + "".join(f"{d:02d}-02-26,{d}\n" for d in range(1, 7)), encoding="utf-8")
    assert analyse(src).ambiguous_dates == ["amb.day"]


def test_words_that_look_like_months_are_not_dates(tmp_path):
    src = tmp_path / "w.csv"
    src.write_text("label,amount\n" + "".join(f"{w},{i}\n" for i, w in enumerate(["1 May be", "Mayday 2026", "3 Apr", "Jan 2026"])),
                   encoding="utf-8")
    assert analyse(src).profiles["raw_w"]["columns_profile"]["label"]["inferred_type"] == "text"
