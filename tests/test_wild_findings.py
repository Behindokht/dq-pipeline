"""What 18 real public datasets taught (NOAA CO2, Titanic, NBA, AdventureWorks ...),
each reduced to a small file: codes for "missing" such as -9.99, ticket and postal codes
with spaces, event dates with long gaps, a header line with too few names."""

from __future__ import annotations

import yaml

from dqp.init import analyse, build_config
from test_init import accept_all, run_cfg


def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def co2(rows_with_code=5, rows=30):
    """NOAA style: early months have no measurement, written as -9.99 (and -1 days)."""
    lines = ["month,ppm,days,stdev"]
    for i in range(rows):
        m = f"{1958 + i // 12}-{i % 12 + 1:02d}-01"
        lines.append(f"{m},{315 + i * 0.1:.2f},-1,-9.99" if i < rows_with_code else f"{m},{315 + i * 0.1:.2f},{20 + i % 9},{0.2 + i % 5 / 10:.2f}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- codes for "missing"

def test_a_code_for_missing_is_found_and_warned(tmp_path):
    f = write(tmp_path, "co2.csv", co2())
    an = analyse(f)
    cols = an.profiles["raw_co2"]["columns_profile"]
    assert cols["stdev"]["numeric"]["missing_code"]["value"] == -9.99
    assert cols["days"]["numeric"]["missing_code"] == {"value": -1, "count": 5, "next": 20, "rows": [1, 2, 3]}
    assert cols["ppm"]["numeric"]["missing_code"] is None
    text, _ = build_config(f)
    assert "values: {'-9.99': null}" in text and "reason: 'TODO: why these values mean missing (the documentation of the source?)'" in text
    log = run_cfg(tmp_path, yaml.safe_load(text))
    warns = [c["detail"] for c in log["checks"].values() if c["kind"] == "no_missing_codes"]
    assert any("5 value(s) are exactly -9.99" in w for w in warns)
    assert log["validation"]["status"] == "passed_with_warnings"


def test_accepting_the_replace_makes_them_empty_and_nothing_is_counted_as_unreadable(tmp_path):
    f = write(tmp_path, "co2.csv", co2().replace(",-1,", ",-01,"))          # '-01' in the file, -1 as a number
    log = run_cfg(tmp_path, accept_all(build_config(f)[0]))
    assert log["validation"]["status"] == "passed"
    assert not any(c["status"] != "PASS" and c["stage"] == "staging" for c in log["checks"].values())
    replaced = [e for e in log["cleaning_log"] if e["action"] == "replace"]
    assert sorted(e["values_changed"] for e in replaced) == [5, 5]


def test_ordinary_negative_values_are_not_codes(tmp_path):
    # -1/0/1 directions, a temperature that goes below zero, a single -9.99
    lines = ["d,direction,temp,one_off"] + [
        f"2024-01-{i + 1:02d},{[-1, 0, 1][i % 3]},{-5 + i * 0.7:.1f},{-9.99 if i == 3 else i}" for i in range(28)]
    f = write(tmp_path, "plain.csv", "\n".join(lines) + "\n")
    cols = analyse(f).profiles["raw_plain"]["columns_profile"]
    assert all(cols[c]["numeric"]["missing_code"] is None for c in ("direction", "temp", "one_off"))


def test_a_high_code_like_9999_is_found(tmp_path):
    lines = ["id,age"] + [f"{i},{9999 if i % 10 == 0 else 20 + i % 50}" for i in range(1, 61)]
    f = write(tmp_path, "ages.csv", "\n".join(lines) + "\n")
    code = analyse(f).profiles["raw_ages"]["columns_profile"]["age"]["numeric"]["missing_code"]
    assert code["value"] == 9999 and code["count"] == 6


def test_a_code_column_is_not_proposed_as_always_filled(tmp_path):
    # AdventureWorks: ResellerKey is -1 on internet sales; once empty, "always filled" would fail
    lines = ["order,reseller_key,amount"] + [f"{i},{-1 if i % 2 else 100 + i},{10 + i}" for i in range(1, 41)]
    f = write(tmp_path, "sales.csv", "\n".join(lines) + "\n")
    text, _ = build_config(f)
    log = run_cfg(tmp_path, accept_all(text))
    assert log["validation"]["status"] == "passed"


# ---------------------------------------------------------------- codes with spaces and slashes

def test_ticket_and_postal_codes_are_proposed_as_text(tmp_path):
    # as in the real files: most values are numbers, about a quarter are codes
    tickets = ["347082", "113803", "349909", "PC 17599", "373450", "A/5 21171", "330877", "STON/O2. 3101282"]
    postal = ["94519", "98168", "97005", "T2P 2G8", "98225", "91910", "M4B 1V7", "33127"]
    rows = ["passenger,ticket,postal"] + [f"{i},{tickets[i % 8]},{postal[i % 8]}" for i in range(40)]
    f = write(tmp_path, "titanic.csv", "\n".join(rows) + "\n")
    text, _ = build_config(f)
    assert "titanic: [ticket, postal]" in text.replace("'", "")
    log = run_cfg(tmp_path, accept_all(text))
    assert log["validation"]["status"] == "passed"


# ---------------------------------------------------------------- event dates

def test_event_dates_with_long_gaps_get_a_note_not_a_warning(tmp_path):
    # games in two short seasons a year apart: most days have none
    days = [f"2020-{m:02d}-{d:02d}" for m in (1, 2) for d in range(1, 29)] + \
           [f"2021-{m:02d}-{d:02d}" for m in (1, 2) for d in range(1, 29)]
    rows = ["date_game,team,pts"] + [f"{d},{t},{90 + i % 30}" for i, d in enumerate(days) for t in ("A", "B")]
    f = write(tmp_path, "games.csv", "\n".join(rows) + "\n")
    text, _ = build_config(f)
    assert "no_missing_periods: info" in text
    log = run_cfg(tmp_path, accept_all(text))
    gaps = [c for c in log["checks"].values() if c["kind"] == "no_missing_periods"]
    assert gaps and all(c["status"] == "INFO" for c in gaps) and log["validation"]["status"] == "passed"


def test_a_short_gap_in_daily_orders_still_warns(tmp_path):
    days = [f"2024-01-{d:02d}" for d in range(1, 32) if d not in (10, 11)]
    rows = ["order_date,order,amount"] + [f"{d},{i},{5 + i % 7}" for i, d in enumerate(days * 3)]
    f = write(tmp_path, "orders.csv", "\n".join(rows) + "\n")
    assert "no_missing_periods: info" not in build_config(f)[0]


# ---------------------------------------------------------------- a header with too few names

def test_a_header_with_too_few_names_is_said_not_silently_skipped(tmp_path):
    rows = ["Date,Average,Trend"] + [f"2024-{m:02d},{400 + m},{399 + m},{m % 3}" for m in range(1, 13)]
    f = write(tmp_path, "short_header.csv", "\n".join(rows) + "\n")
    _, notes = build_config(f)
    said = [n for n in notes if "looks like the column names" in n]
    assert said and "(Date, Average, Trend) but names 3 of the 4 columns" in said[0]


def test_title_lines_above_the_table_are_mentioned(tmp_path):
    rows = ["Monthly prices (export of 3 March)", "month,price"] + [f"2024-{m:02d},{10 + m}" for m in range(1, 13)]
    f = write(tmp_path, "titled.csv", "\n".join(rows) + "\n")
    _, notes = build_config(f)
    assert any(n.startswith("skipped 1 line(s) above the table") for n in notes)


def test_the_browser_shows_one_replace_step_per_column(tmp_path, monkeypatch):
    """Three codes in one table were three steps with one key: the page stopped."""
    from streamlit.testing.v1 import AppTest

    import dqp.gui.step_data as step_data
    from test_gui import APP, fill_reasons
    f = write(tmp_path, "co2.csv", co2(rows=40))
    monkeypatch.setattr(step_data, "EXAMPLE", f)
    at = AppTest.from_file(str(APP), default_timeout=120).run()
    at.radio(key="how").set_value("Try the example").run()
    at.button(key="analyse").click().run()
    at.button(key="next1").click().run()
    assert not at.exception
    labels = [c.label for c in at.checkbox if "empty" in c.label]
    assert labels == ["co2: make -1 in days empty (a code for missing)",
                      "co2: make -9.99 in stdev empty (a code for missing)"]
    fill_reasons(at)
    for k in ("next2", "next3", "run"):
        at.button(key=k).click().run()
    assert not at.exception and at.session_state.result["validation"]["status"] == "passed"
