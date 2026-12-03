"""Try dq-pipeline on 18 public datasets nobody prepared for it.

Downloads each file into a temporary folder (nothing is kept in the repository), then:
dqp init -> run the config as written -> accept every suggestion -> run again.
Prints one line per file and writes the details to <out>/results.json.

    python scripts/try_public_datasets.py [--out /tmp/dqp-public]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
import urllib.request
from pathlib import Path

import yaml

from dqp.errors import explain
from dqp.init import build_config
from dqp.pipeline import run

GH = "https://raw.githubusercontent.com/"
DATASETS = {   # file name: (address, what it is)
    "airline_safety.csv": (GH + "fivethirtyeight/data/master/airline-safety/airline-safety.csv", "FiveThirtyEight"),
    "recent_grads.csv": (GH + "fivethirtyeight/data/master/college-majors/recent-grads.csv", "FiveThirtyEight"),
    "nba_elo.csv": (GH + "fivethirtyeight/data/master/nba-elo/nbaallelo.csv", "FiveThirtyEight, 126k games"),
    "police_killings.csv": (GH + "fivethirtyeight/data/master/police-killings/police_killings.csv", "Latin-1"),
    "bechdel_movies.csv": (GH + "fivethirtyeight/data/master/bechdel/movies.csv", "FiveThirtyEight"),
    "co2_mlo.csv": (GH + "datasets/co2-ppm/main/data/co2-mm-mlo.csv", "NOAA via DataHub"),
    "gdp.csv": (GH + "datasets/gdp/main/data/gdp.csv", "World Bank via DataHub"),
    "sp500.csv": (GH + "datasets/s-and-p-500/main/data/data.csv", "Shiller via DataHub"),
    "global_temp.csv": (GH + "datasets/global-temp/main/data/monthly.csv", "two sources interleaved"),
    "owid_co2.csv": (GH + "owid/co2-data/master/owid-co2-data.csv", "Our World in Data, 79 columns"),
    "apple_stock.csv": (GH + "plotly/datasets/master/2014_apple_stock.csv", "Plotly"),
    "wine_red.csv": (GH + "zygmuntz/wine-quality/master/winequality/winequality-red.csv", "semicolons"),
    "titanic.csv": (GH + "datasciencedojo/datasets/master/titanic.csv", "Kaggle classic"),
    "superstore.xlsx": (GH + "afcks/SampleData/main/Sample%20Database.xlsx", "Tableau Superstore, 3 sheets"),
    "period_sales.xlsx": (GH + "afcks/SampleData/main/PeriodSalesData2Years.xlsx", "Excel"),
    "employee_survey.xlsx": (GH + "afcks/SampleData/main/EmployeeSurvey.xlsx", "6 sheets"),
    "invoice_sales.xlsx": (GH + "afcks/SampleData/main/Customer%20Invoice%20Sales%20Data.xlsx", "Excel"),
    "adventureworks.xlsx": (GH + "microsoft/powerbi-desktop-samples/main/AdventureWorks%20Sales%20Sample/"
                            "AdventureWorks%20Sales.xlsx", "Microsoft, 7 sheets, 264k rows"),
}


def accept_all(text: str) -> dict:
    """What a person does who agrees with every suggestion (reasons filled in for them)."""
    lines = []
    for line in text.splitlines():
        rest = line[2:]
        if line.startswith("# ") and (rest.startswith(" ") or rest in ("cleaning:", "validation:", "text_columns:")):
            line = rest
        lines.append(line)
    cfg = yaml.safe_load("\n".join(lines))
    for steps in (cfg.get("cleaning") or {}).values():
        for step in steps:
            body = next(iter(step.values()))
            if isinstance(body, dict) and str(body.get("reason", "")).startswith("TODO"):
                body["reason"] = "accepted as suggested (test run)"
    return cfg


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="/tmp/dqp-public")
    out = Path(ap.parse_args().out)
    (out / "files").mkdir(parents=True, exist_ok=True)
    results = {}
    for name, (url, _) in DATASETS.items():
        f = out / "files" / name
        if not f.exists():
            req = urllib.request.Request(url, headers={"User-Agent": "dq-pipeline"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                f.write_bytes(resp.read())
        r = results[name] = {}
        try:
            text, r["init_notes"] = build_config(f)
            for label, cfg in (("as_written", yaml.safe_load(text)), ("accept_all", accept_all(text))):
                cfg["output_dir"] = str(out / "runs" / f.stem / label)
                cfg["summary"] = {**(cfg.get("summary") or {}), "provider": "none"}
                path = out / "runs" / f.stem / f"{label}.yaml"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
                t = time.time()
                try:
                    log = run(path)
                    r[label] = {"seconds": round(time.time() - t, 1), "verdict": log["validation"]["status"],
                                "rows": sum(ld["rows"] for ld in log["loads"] if ld.get("table")),
                                "set_aside": sum(c["rows_rejected"] for c in log["cleaning"].values()),
                                "not_passed": [f'{c["status"]} {c["table"]}: {c["name"]}: {c["detail"]}'
                                               for c in log["checks"].values() if c["status"] not in ("PASS", "INFO")]}
                except Exception as exc:
                    r[label] = {"error": explain(exc)[0], "trace": traceback.format_exc()[-1500:]}
        except Exception as exc:
            r["init_error"] = explain(exc)[0]
        a, b = r.get("as_written", {}), r.get("accept_all", {})
        print(f"{name:22} {a.get('rows', 0):>9,} rows  as written: {a.get('verdict', a.get('error', 'init failed')):<22}"
              f"suggestions accepted: {b.get('verdict', b.get('error', '-'))}", flush=True)
    (out / "results.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    failed = [n for n, r in results.items() if "init_error" in r or any("error" in r.get(k, {}) for k in
                                                                       ("as_written", "accept_all"))]
    print(f"\n{len(results)} files, {len(failed)} that stopped with an error{': ' + ', '.join(failed) if failed else ''}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
