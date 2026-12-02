"""Each run is compared with the previous one: what appeared, went, changed type, moved
more than allowed, or got worse. Reported by default; checks when asked; a pinned
schema is always a check."""

from __future__ import annotations

import json

import pytest
import yaml
from pydantic import ValidationError

from dqp.cli import main
from dqp.compare import compare, load_state, write_schema
from dqp.config import DatasetConfig
from dqp.pipeline import run

MONTHS = [f"2024-{m:02d}-01" for m in range(1, 13)] + [f"2025-{m:02d}-01" for m in range(1, 13)]


def csv(rows: int = 24, extra: bool = False, drop_region: bool = False, text_price: bool = False,
        empty_region: int = 0) -> str:
    head = ["month", "price"] + ([] if drop_region else ["region"]) + (["note"] if extra else [])
    lines = [",".join(head)]
    for i, m in enumerate(MONTHS[:rows]):
        price = f"p{i}" if text_price else str(100 + i)
        row = [m, price] + ([] if drop_region else ["" if i < empty_region else "north"]) + (["x"] if extra else [])
        lines.append(",".join(row))
    return "\n".join(lines) + "\n"


def setup(tmp_path, **cmp):
    src = tmp_path / "prices.csv"
    out = tmp_path / "out"
    cfg = {"config_version": 1, "dataset": "prices", "output_dir": str(out), "summary": {"provider": "none"},
           "sources": [{"name": "prices", "type": "csv", "path": str(src)}]}
    if cmp:
        cfg["comparison"] = cmp
    path = tmp_path / "prices.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return src, path, out


def run_twice(tmp_path, first: str, second: str, **cmp):
    src, path, out = setup(tmp_path, **cmp)
    src.write_text(first, encoding="utf-8")
    run(path)
    src.write_text(second, encoding="utf-8")
    return run(path), out


def kinds(log, level=None):
    return [(f["kind"], f.get("column")) for f in log["comparison_detail"]["findings"]
            if level is None or f["level"] == level]


def test_the_first_run_says_there_is_nothing_to_compare_with(tmp_path):
    src, path, out = setup(tmp_path)
    src.write_text(csv(), encoding="utf-8")
    log = run(path)
    assert "first to compare with" in log["comparison"]["note"]
    assert log["comparison_detail"] is None
    state = json.loads((out / "state.json").read_text(encoding="utf-8"))
    assert state["tables"]["stg_prices"]["rows"] == 24 and state["verdict"] == "passed"
    assert "Not compared: no earlier run" in (out / "report.html").read_text(encoding="utf-8")


def test_the_same_data_twice_changes_nothing(tmp_path):
    log, out = run_twice(tmp_path, csv(), csv())
    d = log["comparison_detail"]
    assert d["findings"] == [] and d["notes"] == ["the input files are the same as in the earlier run"]
    assert "Nothing changed in the cleaned tables" in (out / "report.html").read_text(encoding="utf-8")


def test_more_months_are_recorded_not_flagged(tmp_path):
    log, _ = run_twice(tmp_path, csv(rows=22), csv(rows=24))
    assert kinds(log, "warn") == []
    texts = [f["text"] for f in log["comparison_detail"]["findings"]]
    assert "rows went from 22 to 24 (+9.1%)" in texts and "month now runs to 2025-12-01 (was 2025-10-01)" in texts
    assert log["validation"]["status"] == "passed"          # only reported: the verdict is unchanged


def test_what_is_worth_a_look(tmp_path):
    log, out = run_twice(tmp_path, csv(), csv(rows=12, extra=True, drop_region=True, text_price=True))
    warn = kinds(log, "warn")
    assert ("column_removed", "region") in warn and ("type_changed", "price") in warn
    assert ("rows", None) in warn                            # 24 -> 12 is more than 20%
    assert ("column_added", "note") in kinds(log, "change")
    comparison = json.loads((out / "comparison.json").read_text(encoding="utf-8"))
    assert comparison["counts"]["warn"] == len(warn)


def test_dates_moving_back_and_empty_values_rising(tmp_path):
    first = csv()
    second = "\n".join(first.splitlines()[:1] + first.splitlines()[3:21]) + "\n"   # lose both ends
    second = second.replace(",north", ",", 9)                                     # half the regions empty
    log, _ = run_twice(tmp_path, first, second)
    text = " | ".join(f["text"] for f in log["comparison_detail"]["findings"] if f["level"] == "warn")
    assert "the latest date in month moved back from 2025-12-01 to 2025-08-01" in text
    assert "the earliest date in month moved from 2024-01-01 to 2024-03-01" in text
    assert "empty values in region rose from 0.0% to 50.0%" in text


def test_as_checks_makes_the_changes_count(tmp_path):
    log, _ = run_twice(tmp_path, csv(), csv(rows=12), as_checks=True)
    drift = [c for c in log["checks"].values() if c["kind"] == "drift"]
    assert len(drift) == 1 and drift[0]["status"] == "WARN" and "rows went from 24 to 12" in drift[0]["detail"]
    assert log["validation"]["status"] == "passed_with_warnings"


def test_as_checks_with_nothing_changed_passes(tmp_path):
    log, _ = run_twice(tmp_path, csv(), csv(), as_checks=True)
    drift = [c for c in log["checks"].values() if c["kind"] == "drift"]
    assert [c["status"] for c in drift] == ["PASS"] and log["validation"]["status"] == "passed"


def test_compare_to_a_fixed_run(tmp_path):
    src, path, out = setup(tmp_path)
    src.write_text(csv(rows=10), encoding="utf-8")
    run(path)
    fixed = tmp_path / "fixed_state.json"
    fixed.write_text((out / "state.json").read_text(encoding="utf-8"), encoding="utf-8")
    src.write_text(csv(rows=11), encoding="utf-8")
    run(path)
    src.write_text(csv(rows=12), encoding="utf-8")
    log = run(path, compare_to=fixed)
    assert "rows went from 10 to 12 (+20.0%)" in [f["text"] for f in log["comparison_detail"]["findings"]]


def test_a_named_baseline_that_is_not_there_stops_the_run(tmp_path):
    src, path, _ = setup(tmp_path, baseline=str(tmp_path / "nowhere"))
    src.write_text(csv(), encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="no earlier run to compare with"):
        run(path)


def test_a_damaged_previous_state_only_means_no_comparison(tmp_path):
    src, path, out = setup(tmp_path)
    src.write_text(csv(), encoding="utf-8")
    run(path)
    (out / "state.json").write_text("{not json", encoding="utf-8")
    log = run(path)
    assert "could not be read" in log["comparison"]["note"] and log["comparison_detail"] is None
    assert load_state(out)["run_id"] == log["run_id"]                      # written fresh


def test_another_dataset_is_not_compared(tmp_path):
    src, path, out = setup(tmp_path)
    src.write_text(csv(), encoding="utf-8")
    run(path)
    state = json.loads((out / "state.json").read_text(encoding="utf-8"))
    state["dataset"] = "something_else"
    (out / "state.json").write_text(json.dumps(state), encoding="utf-8")
    assert "not compared" in run(path)["comparison"]["note"]


def test_baseline_none_switches_it_off(tmp_path):
    log, _ = run_twice(tmp_path, csv(), csv(rows=3), baseline="none")
    assert log["comparison_detail"] is None and "switched off" in log["comparison"]["note"]


def test_a_changed_config_is_said(tmp_path):
    src, path, _ = setup(tmp_path)
    src.write_text(csv(), encoding="utf-8")
    run(path)
    path.write_text(path.read_text(encoding="utf-8") + "description: changed\n", encoding="utf-8")
    log = run(path)
    assert any("config changed" in n for n in log["comparison_detail"]["notes"])


def test_checks_that_got_worse():
    before = {"inputs": {}, "config_sha256": "a", "tables": {}, "checks": {"staging.t.rule.x": "PASS"}}
    after = {"inputs": {}, "config_sha256": "a", "tables": {}, "checks": {"staging.t.rule.x": "FAIL",
                                                                         "staging.t.rule.y": "WARN"}}
    found = compare(before, after)["findings"]
    assert [(f["level"], f["kind"]) for f in found] == [("warn", "check_worse"), ("change", "check_new")]


def test_the_limits_are_checked():
    base = {"dataset": "x", "sources": [{"name": "x", "type": "csv", "path": "x.csv"}]}
    with pytest.raises(ValidationError):
        DatasetConfig.model_validate({**base, "comparison": {"null_rise": 2}})
    with pytest.raises(ValidationError):
        DatasetConfig.model_validate({**base, "comparison": {"rows_change": 0.1}})
    assert DatasetConfig.model_validate({**base, "comparison": None}).comparison.baseline == "previous"


# ---------------------------------------------------------------- pinned schema

def test_pin_schema_then_a_missing_column_fails(tmp_path, capsys):
    src, path, _ = setup(tmp_path)
    src.write_text(csv(), encoding="utf-8")
    run(path)
    schema = tmp_path / "prices.schema.yaml"
    assert main(["pin-schema", str(path), "--out", str(schema)]) == 0
    assert "comparison:\n    schema_file:" in capsys.readouterr().out
    pinned = yaml.safe_load(schema.read_text(encoding="utf-8"))
    assert pinned["tables"]["stg_prices"] == {"month": "date", "price": "numeric", "region": "text"}

    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg["comparison"] = {"schema_file": str(schema)}
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    assert run(path)["validation"]["status"] == "passed"

    src.write_text(csv(drop_region=True, extra=True), encoding="utf-8")
    log = run(path)
    by_name = {c["name"]: c for c in log["checks"].values() if c["kind"] == "schema"}
    assert by_name["columns and types as pinned"]["status"] == "FAIL"
    assert by_name["columns and types as pinned"]["detail"] == "region is missing"
    assert by_name["no columns beyond the pinned ones"]["status"] == "WARN"
    assert log["validation"]["status"] == "failed"


def test_a_pinned_table_that_is_not_produced_fails(tmp_path):
    src, path, out = setup(tmp_path)
    src.write_text(csv(), encoding="utf-8")
    run(path)
    state = load_state(out)
    state["tables"]["stg_other"] = state["tables"]["stg_prices"]
    schema = write_schema(state, tmp_path / "s.yaml")
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg["comparison"] = {"schema_file": str(schema)}
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    log = run(path)
    failing = [c for c in log["checks"].values() if c["status"] == "FAIL"]
    assert [c["detail"] for c in failing] == ["pinned table stg_other was not produced by this run"]


def test_a_broken_schema_file_is_said_in_words(tmp_path):
    src, path, _ = setup(tmp_path, schema_file=str(tmp_path / "bad.yaml"))
    (tmp_path / "bad.yaml").write_text("just: text\n", encoding="utf-8")
    src.write_text(csv(), encoding="utf-8")
    with pytest.raises(ValueError, match="needs a 'tables:' section"):
        run(path)


# ---------------------------------------------------------------- command line

def test_dqp_compare_prints_the_differences(tmp_path, capsys):
    src, path, out = setup(tmp_path)
    src.write_text(csv(), encoding="utf-8")
    run(path)
    (tmp_path / "before").mkdir()
    (tmp_path / "before" / "state.json").write_text((out / "state.json").read_text(encoding="utf-8"),
                                                    encoding="utf-8")
    src.write_text(csv(rows=12), encoding="utf-8")
    run(path)
    capsys.readouterr()
    assert main(["compare", str(tmp_path / "before"), str(out)]) == 0
    printed = capsys.readouterr().out
    assert "2 worth a look" in printed and "rows went from 24 to 12" in printed


def test_dqp_run_compare_to(tmp_path, capsys):
    src, path, out = setup(tmp_path)
    src.write_text(csv(), encoding="utf-8")
    run(path)
    keep = tmp_path / "keep.json"
    keep.write_text((out / "state.json").read_text(encoding="utf-8"), encoding="utf-8")
    src.write_text(csv(rows=6), encoding="utf-8")
    assert main(["run", str(path), "--compare-to", str(keep)]) == 0
    printed = capsys.readouterr().out
    assert "since the earlier run: 2 worth a look" in printed and "rows went from 24 to 6" in printed


def test_a_value_free_report_hides_ranges(tmp_path):
    src, path, out = setup(tmp_path)
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg["report"] = {"show_values": False}
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    src.write_text(csv(rows=12), encoding="utf-8")
    run(path)
    src.write_text(csv(rows=24), encoding="utf-8")
    log = run(path)
    assert any(f["kind"] == "range" for f in log["comparison_detail"]["findings"])
    html = (out / "report.html").read_text(encoding="utf-8")
    assert "price: range changed (values hidden)" in html and "now ranges" not in html
