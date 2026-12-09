"""The result page in plain words: what still needs a look, with example rows and what
to do, most serious first; and what the fixes did."""

from __future__ import annotations

import yaml

from dqp.gui.findings import findings, fixed, n
from dqp.pipeline import run


def messy_run(tmp_path):
    rows = ["day,store,sales,code"] + [
        f"2024-01-{i:02d}, A ,{'x' if i == 5 else 100 + i},{-9.99 if i < 4 else i}"
        for i in range(1, 29) if i not in (10, 11)] + ["2024-01-03,A,103,-9.99", "Exported 3 March,,,"]
    (tmp_path / "s.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    cfg = {"config_version": 1, "dataset": "s", "output_dir": str(tmp_path / "o"), "summary": {"provider": "none"},
           "sources": [{"name": "s", "type": "csv", "path": str(tmp_path / "s.csv")}],
           "cleaning": {"s": [{"trim_whitespace": True},
                              {"drop_rows": {"where": "day IS NULL", "reason": "footer"}}]},
           "validation": {"rules": [{"table": "s", "name": "sales above 105", "expr": "sales > 105"},
                                    {"table": "s", "not_null": ["sales"]}, {"table": "s", "unique": ["day"]}]}}
    (tmp_path / "s.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return run(tmp_path / "s.yaml")


def test_what_needs_a_look_in_plain_words_most_serious_first(tmp_path):
    found = findings(messy_run(tmp_path))
    titles = [f["title"] for f in found]
    assert [f["level"] for f in found] == ["problem"] * 3 + ["look"] * 5
    assert titles[:3] == ["5 rows break the check “sales above 105”", "1 row has no value in sales",
                          "1 row repeats a day that already occurred"]
    assert set(titles[3:]) == {"4 values in code are -9.99, which looks like a code for 'no value'",
                               "2 days without any rows in day", "1 row is an exact copy of another row",
                               "1 value in sales is not a number", "1 date in day appears on more than one row"}
    by = {f["title"]: f for f in found}
    assert by["1 value in sales is not a number"]["examples"] == ["row 5: 'x'"]
    assert by["5 rows break the check “sales above 105”"]["examples"][0] == "row 1: sales = 101"
    assert by["2 days without any rows in day"]["examples"] == ["2 days between 2024-01-09 and 2024-01-12"]
    assert all(f["advice"] for f in found)
    assert all(f["table"] == "" for f in found)                       # one table: no need to say which


def test_what_was_fixed(tmp_path):
    assert fixed(messy_run(tmp_path)) == ["Removed extra spaces in 26 values", "Removed 1 row that was not data"]


def test_a_clean_run_has_nothing_to_find(tmp_path):
    (tmp_path / "c.csv").write_text("month,v\n" + "".join(f"2024-{m:02d}-01,{m}\n" for m in range(1, 13)),
                                    encoding="utf-8")
    cfg = {"config_version": 1, "dataset": "c", "output_dir": str(tmp_path / "o"), "summary": {"provider": "none"},
           "sources": [{"name": "c", "type": "csv", "path": str(tmp_path / "c.csv")}]}
    (tmp_path / "c.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    log = run(tmp_path / "c.yaml")
    assert findings(log) == [] and fixed(log) == []


def test_plurals():
    assert (n(1, "row"), n(2, "row"), n(1_200, "day"), n(2, "entry", "entries")) == \
        ("1 row", "2 rows", "1,200 days", "2 entries")


def test_copies_that_appear_once_spaces_are_removed_get_the_fix(tmp_path):
    """' North ' and 'North': the result advised a fix that was not offered."""
    from dqp.init import analyse
    rows = ["date,store,sales"] + [f"2024-01-{i:02d}, North ,{100 + i}" for i in range(1, 15)] + ["2024-01-03,North,103"]
    f = tmp_path / "sales.csv"
    f.write_text("\n".join(rows) + "\n", encoding="utf-8")
    an = analyse(f)
    assert an.profiles["raw_sales"]["duplicate_rows"] == 0 and an.profiles["raw_sales"]["duplicate_rows_trimmed"] == 1
    notes = [s.note for s in an.suggestions if s.section == "cleaning" and "drop_duplicates" in s.config]
    assert notes == ["1 row(s) are exact copies of another row once extra spaces are removed"]
    from dqp.init.suggest import suggest
    without_trim, _ = suggest(an.profiles, {("sales", "trim_whitespace")})   # no trim step: no copies
    assert not [s for s in without_trim if s.section == "cleaning" and "drop_duplicates" in s.config]
