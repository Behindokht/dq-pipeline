"""Settings files are kept and run again months later, by a newer or older dqp. Each says
which settings format it uses (config_version), so a mismatch gets one clear sentence
instead of an error about an unknown option."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from dqp.cli import main
from dqp.config import CONFIG_VERSION, ConfigVersionError, load_config
from dqp.errors import explain
from dqp.init import analyse, build_config
from dqp.pipeline import run

EXAMPLE = Path(__file__).resolve().parents[1] / "src" / "dqp" / "gui" / "examples" / "shop_orders.csv"


def settings(tmp_path, **extra) -> Path:
    src = tmp_path / "a.csv"
    src.write_text("id,amount\n1,10\n2,20\n", encoding="utf-8")
    cfg = {**extra, "dataset": "a", "output_dir": str(tmp_path / "out"), "summary": {"provider": "none"},
           "sources": [{"name": "a", "type": "csv", "path": str(src)}]}
    p = tmp_path / "a.yaml"
    p.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return p


def test_init_and_the_gui_write_the_version():
    text, _ = build_config(EXAMPLE)
    lines = text.splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.startswith("dataset:"))
    assert lines[at - 1].startswith(f"config_version: {CONFIG_VERSION}  ")        # right above the dataset
    assert yaml.safe_load(text)["config_version"] == CONFIG_VERSION
    assert analyse(EXAMPLE).config()["config_version"] == CONFIG_VERSION


def test_the_current_version_runs_and_is_logged(tmp_path):
    log = run(settings(tmp_path, config_version=CONFIG_VERSION))
    assert log["status"] == "success" and log["config_version"] == CONFIG_VERSION
    assert "config_version_note" not in log


def test_a_file_without_a_version_is_read_as_version_1_and_said(tmp_path, capsys):
    log = run(settings(tmp_path))
    assert log["status"] == "success" and log["config_version"] == 1
    assert "no config_version" in log["config_version_note"]
    assert main(["run", str(settings(tmp_path))]) == 0
    assert "no config_version" in capsys.readouterr().out


def test_a_newer_file_gets_one_sentence_not_an_unknown_option_error(tmp_path, capsys):
    p = settings(tmp_path, config_version=CONFIG_VERSION + 1, some_future_option=True)
    with pytest.raises(ConfigVersionError) as exc:
        load_config(p)
    sentence, _ = explain(exc.value)
    assert f"settings format {CONFIG_VERSION + 1}" in sentence and "newer dqp" in sentence
    assert "pip install --upgrade" in sentence and "some_future_option" not in sentence
    assert main(["run", str(p)]) == 1
    err = capsys.readouterr().err
    assert "newer dqp" in err and "Traceback" not in err


@pytest.mark.parametrize("bad", [0, -1, "one", 1.5, True, None])
def test_a_version_that_is_not_a_known_number(tmp_path, bad):
    with pytest.raises(ConfigVersionError, match="config_version"):
        load_config(settings(tmp_path, config_version=bad))


def test_the_repository_configs_state_their_version():
    root = Path(__file__).resolve().parents[1]
    for p in [*(root / "configs").glob("*.yaml"), *(root / "configs" / "smoke").glob("*.yaml")]:
        if p.name.endswith(".schema.yaml"):           # a pinned schema (dqp pin-schema), not a config
            continue
        assert yaml.safe_load(p.read_text(encoding="utf-8")).get("config_version") == CONFIG_VERSION, p.name
