"""The browser interface, driven headless with Streamlit's AppTest: the same clicks a
person makes, without a browser. The GUI only builds a config and calls the pipeline,
so these tests check the wiring: suggestions in, the right config out, the result shown."""

from __future__ import annotations

import io
import json
import shutil
import urllib.request
from pathlib import Path

import duckdb
import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest

from dqp.gui.helpers import portable
from dqp.pipeline import run

APP = Path(__file__).resolve().parents[1] / "src" / "dqp" / "gui" / "app.py"


def start() -> AppTest:
    at = AppTest.from_file(str(APP), default_timeout=120).run()
    assert not at.exception
    return at


def analyse_example(at: AppTest) -> AppTest:
    at.radio(key="how").set_value("Try the example").run()
    at.button(key="analyse").click().run()
    assert not at.exception and at.session_state.step == 1
    return at


def fill_reasons(at: AppTest) -> None:
    for box in at.text_input:
        if box.key and box.key.startswith("reason:"):
            box.set_value("the till adds an export note and double scans")
    at.run()


def test_example_from_start_to_result():
    at = analyse_example(start())
    assert any("86 rows" in m.value for m in at.markdown)                 # the preview step
    at.button(key="next1").click().run()
    labels = [c.label for c in at.checkbox]
    assert "shop_orders: remove rows that are not data" in labels
    assert "shop_orders: Customer ID" in labels                            # an ID kept as text
    assert not at.button(key="next2").disabled                             # reasons are suggested ...
    at.text_input(key="reason:cleaning:shop_orders:drop_rows").set_value("").run()
    assert at.button(key="next2").disabled                                 # ... but one can't be left empty
    fill_reasons(at)
    assert not at.button(key="next2").disabled
    at.button(key="next2").click().run()
    at.button(key="next3").click().run()
    at.button(key="run").click().run()
    assert not at.exception
    log = at.session_state.result
    assert log["status"] == "success"
    assert log["cleaning"]["stg_shop_orders"] == {"rows_raw": 86, "rows_staging": 83, "rows_rejected": 3}
    assert log["validation"]["status"] == "passed"                         # Sundays: closed, not gaps
    assert any(">Looks good<" in m.value for m in at.markdown)
    reasons = {e["reason"] for e in log["cleaning_log"] if e["action"] in ("drop_rows", "drop_duplicates")}
    assert reasons == {"the till adds an export note and double scans"}   # the person's words, in the log


def test_choices_survive_going_back_and_forth():
    at = analyse_example(start())
    at.button(key="next1").click().run()
    at.checkbox(key="use:cleaning:shop_orders:trim_whitespace").uncheck().run()
    fill_reasons(at)
    at.button(key="next2").click().run()
    at.button(key="back3").click().run()                                    # back to cleaning
    assert at.checkbox(key="use:cleaning:shop_orders:trim_whitespace").value is False
    assert at.text_input(key="reason:cleaning:shop_orders:drop_duplicates").value.startswith("the till")


def test_rules_follow_the_column_names_that_are_kept():
    at = analyse_example(start())
    at.button(key="next1").click().run()
    at.checkbox(key="use:cleaning:shop_orders:snake_case").uncheck().run()
    fill_reasons(at)
    at.button(key="next2").click().run()
    assert "shop_orders: Unit Price is never below zero" in [c.label for c in at.checkbox]
    at.selectbox(key="r_col").set_value("Order No")
    at.selectbox(key="r_kind").set_value("unique").run()
    at.button(key="r_add").click().run()
    at.button(key="next3").click().run()
    at.button(key="run").click().run()
    log = at.session_state.result
    assert log["status"] == "success", log.get("error")
    names = {c["name"] for c in log["checks"].values() if c["stage"] == "staging"}
    assert any("Order No" in n for n in names) and any("Unit Price" in n for n in names)


def test_portable_config_reruns_from_the_command_line(tmp_path, monkeypatch):
    at = analyse_example(start())
    at.button(key="next1").click().run()
    fill_reasons(at)
    for k in ("next2", "next3", "run"):
        at.button(key=k).click().run()
    gui_log, cfg = at.session_state.result, at.session_state.result_cfg
    an = at.session_state.an

    # what the "Settings for next time" button hands out, used as the README says
    text = portable(cfg, an)
    (tmp_path / "data").mkdir()
    shutil.copy(an.local_path, tmp_path / "data" / an.local_path.name)
    (tmp_path / "shop.yaml").write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    cli_log = run(tmp_path / "shop.yaml")
    assert cli_log["validation"]["summary"] == gui_log["validation"]["summary"]
    assert cli_log["cleaning"] == gui_log["cleaning"]


def test_a_private_sheet_gets_a_clear_message(monkeypatch):
    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=0: Resp(b"<html>Sign in - Google Accounts</html>"))
    at = start()
    at.radio(key="how").set_value("Google Sheets link").run()
    at.text_input(key="url").set_value("https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQ/edit").run()
    at.button(key="analyse").click().run()
    assert at.session_state.step == 0
    assert "Anyone with the link" in at.error[0].value




def test_a_sheet_link_and_a_header_fix(monkeypatch):
    from test_gsheet import workbook_bytes

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: Resp(workbook_bytes()))
    url = "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQ/edit"
    at = start()
    at.radio(key="how").set_value("Google Sheets link").run()
    at.text_input(key="url").set_value(url).run()
    at.text_input(key="name").set_value("crm").run()
    at.button(key="analyse").click().run()
    an = at.session_state.an
    assert at.session_state.step == 1 and an.source["type"] == "gsheet" and an.source["url"] == url
    assert at.text_input(key="sheet_hr1").value == "3"                 # Owners: title, blank, then the header
    at.text_input(key="sheet_hr1").set_value("1").run()                  # a person says otherwise
    at.button(key="reread").click().run()
    assert not at.exception
    assert at.session_state.an.source["sheets"][1] == {"sheet": "Owners", "header_rows": 0}
    assert "Pipeline export" in at.session_state.an.profiles["raw_crm__owners"]["columns_profile"]


def test_saved_settings_run_again_on_new_data():
    at = analyse_example(start())
    at.button(key="next1").click().run()
    fill_reasons(at)
    for k in ("next2", "next3", "run"):
        at.button(key=k).click().run()
    first, settings = at.session_state.result, portable(at.session_state.result_cfg, at.session_state.an)

    at = start()                                          # later: a new session, a new month's file
    at.radio(key="how").set_value("Saved settings").run()
    at.file_uploader(key="saved_yaml").set_value(("shop_orders.yaml", settings.encode(), "text/yaml")).run()
    assert at.button(key="saved_run").disabled                         # the data file is still missing
    data = (APP.parent / "examples" / "shop_orders.csv").read_bytes()
    at.file_uploader(key="saved_data").set_value([("shop_orders_march.csv", data, "text/csv")]).run()
    at.button(key="saved_run").click().run()
    assert not at.exception and at.session_state.step == 4
    log = at.session_state.result
    assert log["cleaning"] == first["cleaning"] and log["validation"]["summary"] == first["validation"]["summary"]
    assert [t.label for t in at.tabs] == ["clean · shop_orders", "removed · shop_orders"]


def test_an_uploaded_workbook():
    from test_gsheet import workbook_bytes

    at = start()
    at.file_uploader(key="upload").set_value(
        ("pipeline.xlsx", workbook_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")).run()
    at.button(key="analyse").click().run()
    an = at.session_state.an
    assert an.source["type"] == "excel" and set(an.profiles) == {"raw_pipeline__deals", "raw_pipeline__owners"}


def test_a_damaged_workbook_gets_a_sentence_not_a_traceback():
    at = start()
    at.file_uploader(key="upload").set_value(
        ("pipeline.xlsx", b"PK\x03\x04garbage garbage",
         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")).run()
    at.button(key="analyse").click().run()
    assert not at.exception and at.session_state.step == 0
    assert "workbook could not be opened" in at.error[0].value
    assert at.expander[0].label.startswith("Details")


def test_a_header_only_file_is_said_at_the_layout_step():
    at = start()
    at.file_uploader(key="upload").set_value(("empty.csv", b"id,amount,date\n", "text/csv")).run()
    at.button(key="analyse").click().run()
    assert not at.exception and at.session_state.step == 1
    assert any("no data rows" in w.value for w in at.warning)


def test_a_run_that_stops_says_why(monkeypatch):
    import dqp.pipeline

    def boom(path, llm_client=None):
        raise dqp.pipeline.CleaningError("stg_shop_orders, cleaning step 2 (drop_rows): "
                                         'Binder Error: Referenced column "nosuch" not found in FROM clause!')
    monkeypatch.setattr(dqp.pipeline, "run", boom)
    at = analyse_example(start())
    at.button(key="next1").click().run()
    fill_reasons(at)
    for k in ("next2", "next3", "run"):
        at.button(key=k).click().run()
    assert not at.exception and "result" not in at.session_state
    assert "The run stopped. Cleaning step 2 (drop rows)" in at.error[0].value
    assert "no column called 'nosuch'" in at.error[0].value


def test_the_rule_builder_offers_what_fits_and_tries_it():
    at = analyse_example(start())
    at.button(key="next1").click().run()
    fill_reasons(at)
    at.button(key="next2").click().run()
    at.selectbox(key="r_col").set_value("product").run()
    shown = at.selectbox(key="r_kind").options                         # as the person reads them
    assert "between two values" not in shown and "one of a list" in shown     # text: no number range
    at.selectbox(key="r_col").set_value("qty").run()
    shown = at.selectbox(key="r_kind").options
    assert "between two values" in shown and "one of a list" not in shown

    at.selectbox(key="r_kind").set_value("a condition (SQL)").run()
    at.text_input(key="r_expr").set_value("nosuch > 0").run()
    assert "no column called 'nosuch'" in at.error[0].value
    assert at.button(key="r_add").disabled                               # a rule that cannot run stays out

    at.text_input(key="r_expr").set_value("qty <= 3").run()
    assert not at.error and not at.button(key="r_add").disabled
    assert any("rows break this rule now" in m.value or "rows meet this rule now" in m.value for m in at.markdown)
    at.button(key="r_add").click().run()
    assert at.session_state.custom_rules[0]["now"]
    at.button(key="next3").click().run()
    at.button(key="run").click().run()
    log = at.session_state.result
    assert not [c for c in log["checks"].values() if c["status"] == "ERROR"]


def finished_example():
    at = analyse_example(start())
    at.button(key="next1").click().run()
    fill_reasons(at)
    for k in ("next2", "next3", "run"):
        at.button(key=k).click().run()
    return at


def test_the_download_is_built_once_when_asked(monkeypatch):
    import dqp.export
    calls = []
    real = dqp.export.export_run

    def counted(*a, **k):
        calls.append(a[1])
        return real(*a, **k)
    monkeypatch.setattr(dqp.export, "export_run", counted)       # the GUI looks it up at call time
    at = finished_example()
    page = at.session_state.work if "work" in at.session_state else None
    assert calls == [] and not [b for b in at.get("download_button") if b.key == "dl_data"]
    at.button(key="prepare").click().run()
    assert calls == ["xlsx"] and at.session_state.download["name"] == "shop_orders_clean.xlsx"
    at.checkbox(key="rej").check().run()              # another choice: asked again, not rebuilt yet
    assert calls == ["xlsx"] and at.button(key="prepare")
    at.checkbox(key="rej").uncheck().run()            # back to the first choice: kept, not rebuilt
    at.run()
    assert calls == ["xlsx"]
    leftovers = [p for p in page.iterdir() if p.is_dir() and p.name.startswith("tmp")] if page else []
    assert leftovers == []                            # the export's temporary folder is gone


def test_old_work_folders_are_removed(tmp_path, monkeypatch):
    import os
    import tempfile
    import time

    from dqp.gui.common import prune_stale_work_dirs
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    old, new = tmp_path / "dqp-gui-old", tmp_path / "dqp-gui-new"
    old.mkdir(), new.mkdir()
    (tmp_path / "other").mkdir()
    os.utime(old, (time.time() - 2 * 86400,) * 2)
    assert prune_stale_work_dirs() == [old]
    assert not old.exists() and new.exists() and (tmp_path / "other").exists()


def test_saved_settings_from_a_newer_dqp_get_one_sentence():
    at = finished_example()
    settings = portable(at.session_state.result_cfg, at.session_state.an)
    assert settings.count("config_version: 1\n") == 1                  # the downloaded file says its format
    newer = settings.replace("config_version: 1\n", "config_version: 2\nsome_future_option: true\n")
    at = start()
    at.radio(key="how").set_value("Saved settings").run()
    at.file_uploader(key="saved_yaml").set_value(("shop_orders.yaml", newer.encode(), "text/yaml")).run()
    assert not at.exception
    msg = at.error[0].value
    assert "settings format 2" in msg and "newer dqp" in msg and "some_future_option" not in msg


def test_missing_value_markers_are_shown_and_can_be_changed():
    from test_missing_markers import SALES
    at = start()
    at.file_uploader(key="upload").set_value(("sales.csv", SALES.encode(), "text/csv")).run()
    at.button(key="analyse").click().run()
    an = at.session_state.an
    assert at.text_input(key="na_values").value == "#N/A, -, ?, N/A, NULL"
    assert an.profiles["raw_sales"]["columns_profile"]["amount"]["inferred_type"] == "numeric"
    at.text_input(key="na_values").set_value("").run()                     # a person says: these are data
    at.button(key="reread").click().run()
    an = at.session_state.an
    assert "na_values" not in an.source
    assert an.profiles["raw_sales"]["columns_profile"]["amount"]["inferred_type"] != "numeric"


def test_an_ambiguous_decimal_mark_is_asked_before_going_on():
    amb = "day,amount\n" + "".join(f"2026-01-{d:02d},€ {d}.{d:03d}\n" for d in range(1, 9))
    at = start()
    at.file_uploader(key="upload").set_value(("amb.csv", amb.encode(), "text/csv")).run()
    at.button(key="analyse").click().run()
    at.button(key="next1").click().run()
    key = "choice:cleaning:amb:parse_numbers:?"
    assert at.radio(key=key).value is None
    assert at.button(key="next2").disabled                              # not guessed: asked
    at.radio(key=key).set_value(",").run()
    assert not at.button(key="next2").disabled
    for k in ("next2", "next3", "run"):
        at.button(key=k).click().run()
    log = at.session_state.result
    assert log["status"] == "success", log.get("error")
    con = duckdb.connect(log["db_path"], read_only=True)
    try:
        first = con.execute("SELECT amount FROM stg_amb ORDER BY _row LIMIT 1").fetchall()[0][0]
    finally:
        con.close()
    assert first == 1001.0                                               # € 1.001 with ',' as decimal mark


def test_ambiguous_dates_are_asked_on_the_layout_step():
    from test_date_order import AMB
    at = start()
    at.file_uploader(key="upload").set_value(("amb.csv", AMB.encode(), "text/csv")).run()
    at.button(key="analyse").click().run()
    assert at.radio(key="date_order").value is None
    assert at.button(key="next1").disabled                                # not guessed: asked
    assert at.radio(key="date_order").options == ["1 February 2026  (day first)", "2 January 2026  (month first)"]
    at.radio(key="date_order").set_value("month_first").run()
    an = at.session_state.an
    assert an.date_order == "month_first" and not at.button(key="next1").disabled
    assert an.profiles["raw_amb"]["columns_profile"]["day"]["date"]["min"] == "2026-01-02"
    for k in ("next1", "next2", "next3", "run"):
        at.button(key=k).click().run()
    log = at.session_state.result
    assert log["status"] == "success", log.get("error")
    assert at.session_state.result_cfg["profiling"] == {"date_order": "month_first"}
    check = next(c for c in log["checks"].values() if c["kind"] == "date_order_known")
    assert check["status"] == "PASS"


def test_totals_rows_are_a_step_of_their_own():
    import tempfile
    from pathlib import Path

    from test_totals_rows import workbook
    data = workbook(Path(tempfile.mkdtemp())).read_bytes()
    at = start()
    at.file_uploader(key="upload").set_value(
        ("sales.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")).run()
    at.button(key="analyse").click().run()
    at.button(key="next1").click().run()
    assert "sales__sales: remove totals rows" in [c.label for c in at.checkbox]
    totals = at.text_input(key="reason:cleaning:sales__sales:drop_rows:totals")
    assert totals.value == "totals of other rows: counted again they would double the numbers"
    totals.set_value("subtotals and the total").run()
    for k in ("next2", "next3", "run"):
        at.button(key=k).click().run()
    log = at.session_state.result
    assert log["cleaning"]["stg_sales__sales"]["rows_rejected"] == 3


def test_a_hidden_sheet_can_be_ticked_in():
    import tempfile
    from pathlib import Path

    from test_hidden_sheets import workbook
    data = workbook(Path(tempfile.mkdtemp())).read_bytes()
    at = start()
    at.file_uploader(key="upload").set_value(
        ("book.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")).run()
    at.button(key="analyse").click().run()
    labels = [c.label for c in at.checkbox if (c.key or "").startswith("sheet_use")]
    assert labels == ["Sheet “Sales”", "Sheet “Lookup” (hidden in the workbook)", "Sheet “Old” (hidden in the workbook)"]
    assert set(at.session_state.an.profiles) == {"raw_book__sales"}
    at.checkbox(key="sheet_use1").check().run()
    at.button(key="reread").click().run()
    assert not at.exception
    assert set(at.session_state.an.profiles) == {"raw_book__sales", "raw_book__lookup"}


def test_closed_days_can_be_turned_into_gaps():
    at = analyse_example(start())                       # the example shop is shut on Sundays
    box = at.checkbox(key="closed_none")
    assert "no rows on any Sunday" in box.label and box.value is False
    box.check().run()
    an = at.session_state.an
    assert an.closed_days == "none" and an.config()["profiling"] == {"closed_days": "none"}
    at.checkbox(key="closed_none").uncheck().run()
    assert at.session_state.an.config()["profiling"] == {"closed_days": ["Sun"]}


def test_a_second_run_in_the_session_says_what_changed_and_offers_the_state():
    at = finished_example()
    assert at.session_state.result["comparison_detail"] is None
    assert not any("Since the earlier run" in m.value for m in at.markdown)
    at.button(key="run").click().run()
    assert not at.exception
    assert any("### Since the earlier run" in m.value or "Since the earlier run" in m.value for m in at.markdown)
    assert any("Nothing changed in the cleaned tables" in m.value for m in at.markdown)
    assert at.get("download_button")                       # report, settings, run state
    labels = [b.proto.label for b in at.get("download_button")]
    assert "Snapshot for next time" in labels


class Upload:
    def __init__(self, data: bytes, name: str = "shop_state.json"):
        self.data, self.name = data, name

    def getvalue(self) -> bytes:
        return self.data


def test_an_uploaded_earlier_state_is_compared_with(monkeypatch):
    import streamlit as st_mod
    at = finished_example()
    state = (Path(at.session_state.result_cfg["output_dir"]) / "state.json").read_text(encoding="utf-8")
    earlier = json.loads(state)
    earlier["tables"] = {t: {**v, "rows": v["rows"] * 3} for t, v in earlier["tables"].items()}
    real = st_mod.file_uploader
    monkeypatch.setattr(st_mod, "file_uploader", lambda label, **kw: Upload(json.dumps(earlier).encode())
                        if kw.get("key") == "earlier" else real(label, **kw))
    at.run()
    at.button(key="run").click().run()
    assert not at.exception
    found = at.session_state.result["comparison_detail"]["findings"]
    assert found and found[0]["kind"] == "rows" and found[0]["level"] == "warn"


def test_an_upload_that_is_not_a_run_state_is_said(monkeypatch):
    import streamlit as st_mod
    at = finished_example()
    real = st_mod.file_uploader
    monkeypatch.setattr(st_mod, "file_uploader", lambda label, **kw: Upload(b'{"a": 1}', "notes.json")
                        if kw.get("key") == "earlier" else real(label, **kw))
    at.run()
    assert "notes.json is not a run state file" in at.error[0].value


def test_the_whole_flow_works_on_the_hosted_demo(monkeypatch):
    from dqp import hosted
    monkeypatch.setenv(hosted.ENV, "1")
    at = start()
    assert any("This is a public demo" in m.value for m in at.markdown)
    at = finished_example()
    assert not at.exception and at.session_state.result["status"] == "success"
    assert "hosted_note" not in at.session_state.result          # the GUI's summary is the template anyway
    assert any("no AI model is used" in c.value for c in at.caption)
    at.button(key="prepare").click().run()                       # export under the lock too
    assert not at.exception and at.session_state.download["name"] == "shop_orders_clean.xlsx"
    hosted._root.set(None)


def test_the_sheets_box_takes_only_google_sheets_links():
    at = start()
    at.radio(key="how").set_value("Google Sheets link").run()
    at.text_input(key="url").set_value("/etc/passwd").run()
    assert "This is not a Google Sheets link" in at.error[0].value
    assert at.button(key="analyse").disabled


def test_the_first_step_says_where_the_data_goes(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    at = start()
    panel = next(m.value for m in at.markdown if "class='dqp-privacy'" in m.value)
    assert "Your file stays on this computer" in panel and "no tracking" in panel
    assert "What could leave: Nothing" in panel and "dqp gui --offline" in panel
    assert not any("googleapis" in m.value for m in at.markdown)      # the page asks no other site


def test_the_whole_flow_works_offline(monkeypatch):
    from dqp import hosted, privacy
    monkeypatch.setenv(privacy.ENV, "1")
    monkeypatch.setenv("GEMINI_API_KEY", "would-be-sent")
    try:
        at = start()
        head = next(m.value for m in at.markdown if 'class="dqp-head"' in m.value)
        assert ">Offline</span>" in head
        panel = next(m.value for m in at.markdown if "class='dqp-privacy'" in m.value)
        assert "Offline mode: nothing leaves this computer" in panel and "was refused" in panel
        assert "Google Sheets link" not in at.radio(key="how").options
        at = finished_example()
        assert not at.exception and at.session_state.result["status"] == "success"
        assert at.session_state.result["offline"]["check"].endswith("was refused")
        assert any("Offline mode: the summary is written by the built-in template" in c.value for c in at.caption)
        at.button(key="prepare").click().run()                      # the export under the lock too
        assert not at.exception and at.session_state.download["name"] == "shop_orders_clean.xlsx"
    finally:
        privacy.unblock_network()
        hosted._root.set(None)


def test_quick_check_goes_from_file_to_result_in_one_click():
    at = start()
    at.radio(key="how").set_value("Try the example").run()
    at.button(key="quick").click().run()
    assert not at.exception and at.session_state.step == 4 and at.session_state.quick
    log = at.session_state.result
    assert log["status"] == "success" and log["validation"]["status"] == "passed"
    reasons = [e["reason"] for e in log["cleaning_log"] if e["action"] in ("drop_rows", "drop_duplicates")]
    assert reasons == ["the rows under the data are notes, not data (reason suggested by dq-pipeline, accepted)",
                       "exact copies of another row: each record is counted once "
                       "(reason suggested by dq-pipeline, accepted)"]
    fixes = " ".join(m.value for m in at.markdown if "dqp-fixed" in m.value)
    assert "Removed 1 row that was not data" in fixes and "Removed 2 rows that appeared twice" in fixes
    assert any("applied every suggested fix" in c.value for c in at.caption)
    at.button(key="change_fixes").click().run()                 # every fix can still be seen and changed
    assert at.session_state.step == 2 and not at.session_state.quick
    boxes = {b.key: b.value for b in at.text_input if (b.key or "").startswith("reason:")}
    assert "the rows under the data are notes, not data" in boxes.values()


def test_a_reason_written_by_the_person_is_not_marked_as_suggested():
    at = analyse_example(start())
    at.button(key="next1").click().run()
    boxes = [b for b in at.text_input if (b.key or "").startswith("reason:")]
    assert all(b.value for b in boxes)                          # filled in, so Next is possible at once
    boxes[0].set_value("the till writes an export note under the data").run()
    for k in ("next2", "next3", "run"):
        at.button(key=k).click().run()
    reasons = [e["reason"] for e in at.session_state.result["cleaning_log"]
               if e["action"] in ("drop_rows", "drop_duplicates")]
    assert reasons[0] == "the till writes an export note under the data"
    assert reasons[1].endswith("(reason suggested by dq-pipeline, accepted)")


def test_quick_check_asks_first_what_the_file_cannot_say(tmp_path, monkeypatch):
    import dqp.gui.step_data as step_data
    f = tmp_path / "visits.csv"
    f.write_text("date,visitors\n" + "".join(f"0{m}/0{d}/2026,{10 + d}\n" for m in range(1, 4) for d in range(1, 10)),
                 encoding="utf-8")
    monkeypatch.setattr(step_data, "EXAMPLE", f)
    at = start()
    at.radio(key="how").set_value("Try the example").run()
    at.button(key="quick").click().run()
    assert not at.exception and at.session_state.step == 1
    assert "how the dates are written" in at.info[0].value


def test_the_result_says_what_was_found_and_fixed_first():
    at = start()
    at.radio(key="how").set_value("Try the example").run()
    at.button(key="quick").click().run()
    md = [m.value for m in at.markdown]
    verdict = next(i for i, m in enumerate(md) if "dqp-verdict" in m and "Looks good" in m)
    found = next(i for i, m in enumerate(md) if m == "### What we found")
    assert verdict < found < next(i for i, m in enumerate(md) if m == "### Download")
    assert any("86 rows in your file · 83 kept · 3 removed" in m for m in md)
    assert any("Nothing needs your attention" in m for m in md)
    assert any("✓ Removed 2 rows that appeared twice" in m for m in md)
    labels = [x.label for x in at.expander]
    assert any(x.startswith("Details: every check") for x in labels) and labels[-1] == "Check again with other options"
