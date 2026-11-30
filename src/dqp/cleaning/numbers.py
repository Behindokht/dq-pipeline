"""Numbers written for people: € 1.234,50  $1,234.50  12%  (1200)  1 234,5  1'234.50  EUR -5.

One reader, used twice: by `dqp init` to see which text columns hold such numbers, and by
the cleaning step parse_numbers (as a DuckDB function) to read them. So what init
proposes is exactly what the step does.

What it accepts, around one number:
  - a currency sign or code before or after it: € $ £ ¥ ₹ EUR USD GBP CHF JPY
  - a sign: -5, +5, 5- and (5) for a negative amount (accounting style)
  - a % sign; the number is kept as written: 12% is 12, not 0.12
  - thousands separators in groups of three: , . space, non-breaking space, '
The decimal mark is not guessed per value: the step names it ('.' or ','). Anything else
(letters, a date, a phone number, two numbers) is not a number: None.
"""

from __future__ import annotations

import re

CURRENCY = r"(?:[€$£¥₹]|EUR|USD|GBP|CHF|JPY)"
_CUR_START = re.compile(rf"^{CURRENCY}\s*", re.I)
_CUR_END = re.compile(rf"\s*{CURRENCY}$", re.I)
SPACES = (" ", " ", " ", " ")
_SEPS = {".": (",", " ", " ", " ", " ", "'"), ",": (".", " ", " ", " ", " ", "'")}
_PATTERNS = {
    d: [re.compile(r"^(\d+)(?:" + re.escape(d) + r"(\d+))?$")]
       + [re.compile(r"^(\d{1,3}(?:" + re.escape(t) + r"\d{3})+)(?:" + re.escape(d) + r"(\d+))?$") for t in seps]
       + [re.compile(r"^()" + re.escape(d) + r"(\d+)$")]
    for d, seps in _SEPS.items()
}


def _strip_currency(s: str) -> tuple[str, bool]:
    t = _CUR_END.sub("", _CUR_START.sub("", s)).strip()
    return t, t != s


def parse_number(value: str | None, decimal: str) -> float | None:
    """The number a person wrote, or None when it is not one number."""
    if value is None:
        return None
    s = str(value).strip()
    if not s or decimal not in _SEPS:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1].strip()
    s, _ = _strip_currency(s)
    if s.endswith("%"):
        s = s[:-1].strip()
    signed = neg
    for _ in range(2):              # a sign may stand outside or inside the currency: -€ 5, € -5
        if not signed and s[:1] in "+-" and s[1:2] != "":
            neg, signed, s = s[0] == "-", True, s[1:].strip()
        elif not signed and s.endswith("-") and len(s) > 1:
            neg, signed, s = True, True, s[:-1].strip()
        s, _ = _strip_currency(s)
    for p in _PATTERNS[decimal]:
        m = p.match(s)
        if m:
            whole = re.sub(r"\D", "", m.group(1)) or "0"
            x = float(f"{whole}.{m.group(2) or '0'}")
            return -x if neg else x
    return None


def decimal_votes(values: list[str]) -> tuple[set[str], int]:
    """Which decimal mark the values point to, and how many values are ambiguous on their own.
    1.234,5 -> ','   1,234,567 -> '.'   1,5 -> ','   1.234 -> no vote (thousands or decimal)."""
    votes, unclear = set(), 0
    for v in values:
        core = re.sub(r"[^\d.,]", "", str(v))
        dots, commas = core.count("."), core.count(",")
        if dots and commas:
            votes.add("." if core.rfind(".") > core.rfind(",") else ",")
        elif dots > 1 or commas > 1:
            votes.add("," if dots > 1 else ".")
        elif dots == 1 or commas == 1:
            mark = "." if dots else ","
            after = len(core) - core.rfind(mark) - 1
            if after == 3 and core.rfind(mark) > 0:
                unclear += 1
            else:
                votes.add(mark)
    return votes, unclear


def plain_number(value: str) -> bool:
    """Already a number as SQL reads it: no step needed for it."""
    try:
        float(str(value).strip())
        return True
    except ValueError:
        return False


def detect(values: list[str], min_share: float = 0.9) -> dict | None:
    """For a column's distinct non-empty values: is this a column of formatted numbers?
    Returns {'decimal': '.' | ',' | None (ask), 'share', 'examples', 'percent', 'brackets',
    'currency'} or None. At least one value must need the step (else typing reads it already)."""
    vals = [str(v).strip() for v in values if v is not None and str(v).strip()]
    if not vals or all(plain_number(v) for v in vals):
        return None
    share = {d: sum(parse_number(v, d) is not None for v in vals) / len(vals) for d in _SEPS}
    fits = [d for d, s in share.items() if s >= min_share]
    if not fits:
        return None
    votes, _ = decimal_votes(vals)
    if len(fits) == 1:
        decimal = fits[0]
    elif len(votes) == 1:
        decimal = next(iter(votes))
    elif not votes and not any(m in v for v in vals for m in ".,"):
        decimal = "."                            # no marks at all: nothing to decide
    else:
        decimal = None                           # 1.234 only, or values that disagree: ask
    use = decimal or fits[0]
    formatted = [v for v in vals if not plain_number(v) and parse_number(v, use) is not None]
    if not formatted:
        return None
    return {"decimal": decimal, "share": round(share[use], 3), "examples": formatted[:3],
            "percent": any(v.endswith("%") for v in formatted),
            "brackets": any(v.startswith("(") for v in formatted),
            "currency": any(_strip_currency(v.strip("()-+ "))[1] for v in formatted)}
