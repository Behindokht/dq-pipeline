"""Dataset configuration.

Every dataset is described by one YAML file. The YAML is validated with pydantic
before anything runs, so a typo in a config fails loudly at the start instead of
producing a half-finished run.

Relative paths in the config are resolved against the current working directory
(the repo root when you run `dqp run configs/<name>.yaml`).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

NAME_PATTERN = r"^[a-z][a-z0-9_]*$"


CONFIG_VERSION = 1
"""The settings format this dqp writes and reads. Raised only when a change would make an
older file mean something else or fail; adding an optional setting does not raise it."""


class ConfigVersionError(ValueError):
    pass


def check_config_version(raw: dict, where: str = "this settings file") -> tuple[int, str | None]:
    """(version, note). Runs before anything else in the file is read, so a file from a
    newer dqp gets this sentence instead of an error about an option this dqp does not know."""
    if "config_version" not in raw:
        return 1, (f"{where} has no config_version; read as version 1 (the format before versions "
                   f"were written). Add `config_version: {CONFIG_VERSION}` at the top to say so")
    v = raw["config_version"]
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise ConfigVersionError(f"{where}: config_version must be a whole number such as "
                                 f"{CONFIG_VERSION}, not {v!r}")
    if v > CONFIG_VERSION:
        raise ConfigVersionError(
            f"{where} uses settings format {v}, written by a newer dqp; this dqp reads format "
            f"{CONFIG_VERSION} and older. Update it with  pip install --upgrade \"dq-pipeline[gui] @ "
            f"git+https://github.com/Behindokht/dq-pipeline\"  and run again")
    return v, None


class _Strict(BaseModel):
    # Unknown keys are an error: a misspelled option should never be silently ignored.
    model_config = ConfigDict(extra="forbid")


class Download(_Strict):
    """Fetch the source file when it is not on disk yet (e.g. in CI). The file is
    kept at the source's `path`, so later runs reuse it."""
    url: str = Field(pattern=r"^https://", description="Where to download from (https only).")
    sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$",
                               description="Expected SHA-256 of the downloaded file; a mismatch stops the run.")
    extract: str | None = Field(None, description="If the download is a zip: the member to extract to `path`.")


class CsvSource(_Strict):
    type: Literal["csv"]
    name: str = Field(pattern=NAME_PATTERN, description="Becomes the table name raw_<name>.")
    path: Path
    download: Download | None = None
    delimiter: str = ","
    header: bool = True
    encoding: Literal["utf-8", "utf-16", "latin-1"] = "utf-8"
    skip_rows: int = Field(0, ge=0)
    na_values: list[str] = Field(
        default_factory=list,
        description="Cell values that mean 'missing', e.g. ['N/A', '-']. They become empty in every column "
                    "of this file; an empty cell is always missing.")


HeaderRows = int | list[int]


def _as_header_list(value: HeaderRows) -> list[int]:
    rows = [value] if isinstance(value, int) else list(value)
    if not rows or any(r < 0 for r in rows):
        raise ValueError("header_rows must be one or more 0-based row numbers")
    if rows != sorted(set(rows)):
        raise ValueError("header_rows must be increasing and without repeats")
    return rows


class SheetSpec(_Strict):
    """Per-sheet settings, for workbooks where every sheet has its own layout."""
    sheet: str
    header_rows: HeaderRows | None = Field(
        None, description="Row(s) holding column names, 0-based. Several rows are joined, e.g. [5, 6, 7].")

    @field_validator("header_rows")
    @classmethod
    def _check_rows(cls, v):
        return None if v is None else _as_header_list(v)


class ExcelSource(_Strict):
    """Reads .xlsx and legacy .xls; the format is detected from the file content,
    so names like data.xlsx.xlsx work."""
    type: Literal["excel"]
    name: str = Field(pattern=NAME_PATTERN, description="Prefix for the tables raw_<name>__<sheet>.")
    path: Path
    download: Download | None = None
    engine: Literal["auto", "openpyxl", "calamine"] = Field(
        "auto", description="auto: the fast calamine reader when installed, else openpyxl/xlrd.")
    sheets: Literal["all"] | list[str | SheetSpec] = "all"
    header_rows: HeaderRows = Field(
        0, description="Default header row(s) for sheets without their own setting. Rows above are title lines.")
    na_values: list[str] = Field(
        default_factory=list, description="Extra cell values that mean 'missing', e.g. ['…', 'n/a'].")

    @field_validator("header_rows")
    @classmethod
    def _check_rows(cls, v):
        return _as_header_list(v)

    def sheet_specs(self, available: list[str]) -> list[SheetSpec]:
        if self.sheets == "all":
            return [SheetSpec(sheet=s) for s in available]
        return [SheetSpec(sheet=s) if isinstance(s, str) else s for s in self.sheets]


GSHEET_URL = r"^https://docs\.google\.com/spreadsheets/d/"


class GSheetSource(_Strict):
    """A Google Sheet shared as 'Anyone with the link can view' (or published to the web).
    The whole workbook is downloaded as .xlsx on every run, because a sheet is live data,
    and then read exactly like an Excel source: every tab can become a table."""
    type: Literal["gsheet"]
    name: str = Field(pattern=NAME_PATTERN, description="Prefix for the tables raw_<name>__<tab>.")
    url: str = Field(pattern=GSHEET_URL, description="The sheet's link, as copied from the browser.")
    sheets: Literal["all"] | list[str | SheetSpec] = "all"
    header_rows: HeaderRows = 0
    na_values: list[str] = Field(default_factory=list)
    cache_dir: Path = Field(Path("data/downloads"), description="Where the downloaded copy is kept.")

    @field_validator("header_rows")
    @classmethod
    def _check_rows(cls, v):
        return _as_header_list(v)


Source = Annotated[CsvSource | ExcelSource | GSheetSource, Field(discriminator="type")]


class ProfilingConfig(_Strict):
    type_threshold: float = Field(0.95, gt=0.5, le=1.0,
                                  description="Share of values that must fit a type to call the column that type.")
    outlier_iqr_k: float = Field(3.0, gt=0, description="Outlier if outside Q1 - k*IQR .. Q3 + k*IQR.")
    max_examples: int = Field(3, ge=1, le=20)
    date_order: str | None = Field(
        None, description="How to read dates like 01/02/2026 when the values do not tell (no day above 12): "
                          "day_first (1 February) or month_first (January 2). Unset: day first, with a warning.")

    closed_days: str | list[str] = Field(
        "auto", description="Weekdays without rows by design (a shop shut on Sundays): auto (detected: a weekday "
                            "with no row in 3 or more weeks), a list such as [Sun] or [Sat, Sun], or none "
                            "(every day should have rows).")

    @field_validator("closed_days")
    @classmethod
    def _closed(cls, v):
        days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        if v in ("auto", "none"):
            return v
        if isinstance(v, str):
            v = [v]
        out = []
        for d in v:
            hit = next((x for x in days if str(d).strip().lower()[:3] == x.lower()), None)
            if hit is None:
                raise ValueError(f"closed_days: {d!r} is not a weekday; use Mon, Tue, Wed, Thu, Fri, Sat or Sun, "
                                 f"or auto, or none")
            out.append(hit)
        if len(set(out)) == 7:
            raise ValueError("closed_days: a business closed on every day has no days to check")
        return sorted(set(out), key=days.index)

    @field_validator("date_order")
    @classmethod
    def _order(cls, v):
        if v not in (None, "day_first", "month_first"):
            raise ValueError(f"date_order must be day_first or month_first, not {v!r}: say how a date like "
                             f"01/02/2026 is meant. day_first: 1 February 2026; month_first: January 2, 2026")
        return v


def _no_swallowing_comment(sql: str | None) -> str | None:
    """`sql: >` in YAML folds the lines into one, so a `--` comment would swallow
    everything after it. Catch that here instead of as an obscure SQL error."""
    if sql and "--" in sql and "\n" not in sql.strip():
        raise ValueError("this SQL is on one line (YAML `>` joins lines), so the `--` comment would swallow the "
                         "rest of the query; move the comment to a YAML `#` comment, or use `sql: |`")
    return sql


Severity = Literal["fail", "warn", "info"]


class Between(_Strict):
    column: str
    min: float | None = None
    max: float | None = None

    @model_validator(mode="after")
    def _one_bound(self):
        if self.min is None and self.max is None:
            raise ValueError("between needs min, max or both")
        return self


class Allowed(_Strict):
    column: str
    values: list[str | float | int | bool] = Field(min_length=1)


class RowCount(_Strict):
    min: int | None = Field(None, ge=0)
    max: int | None = Field(None, ge=0)


class DateCoverage(_Strict):
    column: str
    start: str | None = Field(None, description="Data must start on or before this date.")
    end: str | None = Field(None, description="Data must reach at least this date.")
    no_gaps: bool = False


RULE_KINDS = ("expr", "unique", "not_null", "between", "allowed", "row_count", "date_coverage", "sql")


class Rule(_Strict):
    """One user-defined check. Exactly one of the rule kinds must be given:

      expr:          SQL condition every row must meet, e.g.  "amount >= 0"
      unique:        columns that together identify a row, e.g. [merchant_id, date]
      not_null:      columns that must always have a valid value
      between:       {column, min, max}
      allowed:       {column, values}
      row_count:     {min, max}
      date_coverage: {column, start, end, no_gaps}
      sql:           a query returning the FAILING rows; {table} is replaced
                     by the table being checked (for checks across rows or tables)

    Rules see typed values (numbers as numbers, dates as dates). A value that
    could not be typed is NULL; NULLs are not counted as failing an expr,
    between or allowed rule (use not_null for that)."""
    table: str
    name: str | None = None
    stage: Literal["staging", "raw"] = Field(
        "staging", description="staging (default): check the cleaned table or a mart. raw: check the data as it arrived.")
    severity: Severity = "fail"
    max_failing: int = Field(0, ge=0, description="Failing rows tolerated before the rule triggers.")
    description: str = ""

    expr: str | None = None
    unique: list[str] | None = None
    not_null: list[str] | None = None
    between: Between | None = None
    allowed: Allowed | None = None
    row_count: RowCount | None = None
    date_coverage: DateCoverage | None = None
    sql: str | None = None

    @model_validator(mode="after")
    def _exactly_one_kind(self):
        given = [k for k in RULE_KINDS if getattr(self, k) is not None]
        if len(given) != 1:
            raise ValueError(f"a rule needs exactly one of {list(RULE_KINDS)}, got {given or 'none'}")
        return self

    @property
    def kind(self) -> str:
        return next(k for k in RULE_KINDS if getattr(self, k) is not None)

    @field_validator("sql", "expr")
    @classmethod
    def _sql_comment(cls, v):
        return _no_swallowing_comment(v)


GENERIC_CHECKS = ("closed_days_known", "date_order_known", "table_not_empty", "no_duplicate_rows", "values_fit_type", "no_empty_columns",
                  "no_duplicate_dates", "no_missing_periods", "no_missing_codes")


class ValidationConfig(_Strict):
    rules: list[Rule] = Field(default_factory=list)
    generic: dict[str, Severity | Literal["off"]] = Field(
        default_factory=dict, description="Change the severity of a generic check, or switch it off.")

    @field_validator("generic", mode="before")
    @classmethod
    def _yaml_off(cls, v):
        # YAML 1.1 reads an unquoted `off` as false: accept it as "off"
        return {k: ("off" if x is False else x) for k, x in v.items()} if isinstance(v, dict) else v

    @field_validator("generic")
    @classmethod
    def _known_checks(cls, v):
        unknown = sorted(set(v) - set(GENERIC_CHECKS))
        if unknown:
            raise ValueError(f"unknown generic checks {unknown}; known: {list(GENERIC_CHECKS)}")
        return v


# ---------------------------------------------------------------- cleaning

Scalar = str | float | int | bool | None
Reason = Annotated[str, Field(min_length=3, description="Why this change is made. Required: it goes into the cleaning log.")]


class DropRows(_Strict):
    where: str = Field(description="SQL condition on the staging table; matching rows move to rejected_<table>.")
    reason: Reason


class DropDuplicates(_Strict):
    columns: list[str] | None = Field(None, description="Key columns. Omit for exact duplicates (all columns).")
    reason: Reason = "exact duplicate of an earlier row"


class Replace(_Strict):
    column: str
    values: dict[str, Scalar] = Field(min_length=1, description="old value -> new value")
    reason: Reason


class DropColumns(_Strict):
    columns: list[str] = Field(min_length=1)
    reason: Reason


class FillForward(_Strict):
    column: str
    order_by: str = Field(description="Column that orders the rows, usually the date.")
    limit: int | None = Field(None, ge=1, description="Fill at most this many consecutive missing values.")
    reason: Reason


class ParseNumbers(_Strict):
    columns: list[str] = Field(min_length=1)
    decimal: str = Field(description="The decimal mark in these values: '.' or ','.")
    reason: str = "numbers written with currency signs, thousands separators, % or brackets"

    @field_validator("decimal")
    @classmethod
    def _mark(cls, v: str) -> str:
        if v not in (".", ","):
            raise ValueError(f"decimal must be '.' or ',', not {v!r}: say which mark separates the decimals in "
                             f"these values. With '.', 1.234 is one point two three four; with ',', it is "
                             f"one thousand two hundred thirty-four")
        return v


STEP_KINDS = ("rename", "snake_case", "trim_whitespace", "drop_rows", "drop_duplicates",
              "replace", "drop_columns", "fill_forward", "parse_numbers")


class CleaningStep(_Strict):
    """One cleaning step. Exactly one kind per step; steps run in the order written.

      rename:          {old name: new name}
      snake_case:      true   -> every column name to lower_snake_case
      trim_whitespace: true   -> strip spaces around text values
      drop_rows:       {where, reason}            rows move to rejected_<table>
      drop_duplicates: {columns, reason}          later copies move to rejected_<table>
      replace:         {column, values, reason}   e.g. {"n.a.": null}
      drop_columns:    {columns, reason}
      fill_forward:    {column, order_by, limit, reason}  adds <column>_filled flag
      parse_numbers:   {columns, decimal}         € 1.234,50  12%  (1200) -> numbers
    """
    rename: dict[str, str] | None = None
    snake_case: Literal[True] | None = None
    trim_whitespace: Literal[True] | None = None
    drop_rows: DropRows | None = None
    drop_duplicates: DropDuplicates | None = None
    replace: Replace | None = None
    drop_columns: DropColumns | None = None
    fill_forward: FillForward | None = None
    parse_numbers: ParseNumbers | None = None

    @model_validator(mode="after")
    def _exactly_one_kind(self):
        given = [k for k in STEP_KINDS if getattr(self, k) is not None]
        if len(given) != 1:
            raise ValueError(f"a cleaning step needs exactly one of {list(STEP_KINDS)}, got {given or 'none'}")
        return self

    @property
    def kind(self) -> str:
        return next(k for k in STEP_KINDS if getattr(self, k) is not None)


class Mart(_Strict):
    name: str = Field(pattern=NAME_PATTERN, description="Becomes the table mart_<name>.")
    description: str = ""
    sql: str = Field(description="SELECT over stg_<table> tables (and earlier marts).")

    @field_validator("sql")
    @classmethod
    def _sql_comment(cls, v):
        return _no_swallowing_comment(v)


class ReportConfig(_Strict):
    """Layer 6: the HTML report (outputs/<dataset>/report.html)."""
    show_values: bool = Field(
        True, description="false: hide data values (headline numbers, charts, example and rejected row values) "
                          "and show only quality results. Use for licensed data on a public site.")
    max_coverage_columns: int = Field(30, ge=1, le=500, description="Columns drawn per table in the coverage chart.")
    max_rejected_rows: int = Field(10, ge=0, le=200)


class SummaryConfig(_Strict):
    """Layer 5: the plain-language summary.

    provider auto: use Anthropic if ANTHROPIC_API_KEY is set, else an
    OpenAI-compatible API if OPENAI_API_KEY is set, else Gemini if GEMINI_API_KEY
    is set, else the template.
    API keys are read from environment variables only, never from this file."""
    provider: Literal["auto", "none", "anthropic", "openai", "gemini"] = "auto"
    model: str | None = Field(None, description="Model name; anthropic defaults to claude-sonnet-5-5, "
                                                "gemini to gemini-flash-lite-latest.")
    base_url: str | None = Field(None, description="For OpenAI-compatible servers (Azure, Ollama, ...).")
    api_key_env: str | None = Field(None, description="Env var holding the key; default per provider.")
    max_retries: int = Field(1, ge=0, le=3, description="Retries with the checker's feedback before falling back.")
    max_words: int = Field(300, ge=50, le=2000)
    key_columns: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Headline numbers per table (staging or mart), e.g. {monthly_series: [cu_usd]}. "
                    "Default: the first 5 numeric columns of each mart.")


class ComparisonConfig(_Strict):
    """Compare each run with an earlier one (see dqp/compare.py).

    baseline: previous compares with the last successful run in the same output folder;
    a path compares with a fixed run (its folder, or its state.json); none switches it off."""
    baseline: str = Field("previous", min_length=1,
                          description="previous | none | path to an earlier run folder or its state.json")
    as_checks: bool = Field(False, description="true: changes beyond the limits below become WARN checks after "
                                               "cleaning and count towards the verdict. false: only reported.")
    row_change: float = Field(0.2, ge=0, le=100, description="Allowed change in a table's row count, as a share "
                                                             "(0.2 = 20%).")
    null_rise: float = Field(0.1, ge=0, le=1, description="Allowed rise in a column's share of empty values, in "
                                                         "points (0.1 = 10 points).")
    schema_file: str | None = Field(None, description="Pinned columns and types (written by dqp pin-schema). "
                                                      "A missing column or changed type FAILs; a new column WARNs.")


class DatasetConfig(_Strict):
    config_version: int = Field(default=1, description="Settings format; see CONFIG_VERSION.")
    dataset: str = Field(pattern=NAME_PATTERN)
    _version_note: str | None = PrivateAttr(default=None)       # set by load_config, goes into the run log

    @model_validator(mode="before")
    @classmethod
    def _known_version(cls, raw):
        # before the fields: a newer file must not fail on an option this dqp does not know yet
        if isinstance(raw, dict):
            check_config_version(raw)
        return raw
    description: str = ""
    sources: list[Source] = Field(min_length=1)
    profiling: ProfilingConfig = Field(default_factory=ProfilingConfig)
    text_columns: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Columns to keep as text whatever their values look like, per raw table, e.g. "
                    "{retail__year_2009_2010: [Invoice]}: IDs such as 489434 / C489449 are codes, not numbers.")
    cleaning: dict[str, list[CleaningStep]] = Field(
        default_factory=dict, description="Steps per table, keyed by table name (e.g. artprice__data).")
    marts: list[Mart] = Field(default_factory=list)
    validation: ValidationConfig = Field(default_factory=ValidationConfig)
    summary: SummaryConfig = Field(default_factory=SummaryConfig)
    report: ReportConfig = Field(default_factory=ReportConfig)
    comparison: ComparisonConfig = Field(default_factory=ComparisonConfig)
    output_dir: Path | None = None

    @field_validator("profiling", "text_columns", "cleaning", "marts", "validation", "summary", "report",
                     "comparison", mode="before")
    @classmethod
    def _empty_section(cls, v, info):
        # an uncommented but empty section (`validation:` with nothing under it) is YAML null:
        # read it as "nothing set" instead of refusing the file
        if v is None:
            return [] if info.field_name == "marts" else {}
        return v

    @field_validator("marts")
    @classmethod
    def _unique_marts(cls, marts: list) -> list:
        names = [m.name for m in marts]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"mart names must be unique, duplicated: {dupes}")
        return marts

    @field_validator("sources")
    @classmethod
    def _unique_source_names(cls, sources: list) -> list:
        names = [s.name for s in sources]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"source names must be unique, duplicated: {dupes}")
        return sources

    @model_validator(mode="after")
    def _default_output_dir(self) -> DatasetConfig:
        if self.output_dir is None:
            self.output_dir = Path("outputs") / self.dataset
        return self


def load_config(path: str | Path) -> tuple[DatasetConfig, str]:
    """Read and validate a YAML config. Returns the config and a short hash of the
    file contents, which goes into the run log so every output can be traced back
    to the exact config that produced it."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    raw = yaml.safe_load(text)
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: config must be a YAML mapping")
    _, note = check_config_version(raw, str(path))
    config = DatasetConfig.model_validate(raw)
    config._version_note = note
    return config, hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def slugify(text: str) -> str:
    """Turn a sheet name like 'Prices 1998-2025' into 'prices_1998_2025'."""
    slug = re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")
    return slug or "sheet"
