"""Numbers written for people: currency signs, thousands separators, % and (brackets)."""

from __future__ import annotations

import pytest

from dqp.cleaning.numbers import decimal_votes, detect, parse_number


@pytest.mark.parametrize("value, decimal, number", [
    ("€ 1.234,50", ",", 1234.5), ("$1,234.50", ".", 1234.5), ("1 234,5", ",", 1234.5),
    ("1 234,5", ",", 1234.5), ("1'234.50", ".", 1234.5), ("12%", ".", 12.0), ("3,5 %", ",", 3.5),
    ("(1200)", ".", -1200.0), ("(€ 1.200,00)", ",", -1200.0), ("-€ 5", ".", -5.0), ("€ -5", ".", -5.0),
    ("5-", ".", -5.0), ("+7", ".", 7.0), ("EUR 10", ".", 10.0), ("10 USD", ".", 10.0), ("1,234,567", ".", 1234567.0),
    ("0,5", ",", 0.5), (",5", ",", 0.5), ("42", ".", 42.0), ("1.234", ".", 1.234), ("1.234", ",", 1234.0),
])
def test_what_a_person_wrote(value, decimal, number):
    assert parse_number(value, decimal) == pytest.approx(number)


@pytest.mark.parametrize("value, decimal", [
    ("+31 6 1234 5678", "."), ("2026-01-01", "."), ("12abc", "."), ("1,23,456", "."), ("1.234,5", "."),
    ("12 34", ","), ("€", "."), ("", "."), (None, "."), ("1.2.3", ","), ("--5", "."), ("()", "."),
])
def test_what_is_not_one_number(value, decimal):
    assert parse_number(value, decimal) is None


def test_the_decimal_mark_comes_from_the_values_or_is_asked():
    assert decimal_votes(["1.234,50", "987,00"])[0] == {","}
    assert decimal_votes(["1,234,567"])[0] == {"."}
    assert decimal_votes(["1.234", "5.678"]) == (set(), 2)               # thousands or decimal? no vote
    assert detect(["€ 1.234,50", "€ 987,00", "€ 5,25"])["decimal"] == ","
    assert detect(["$1,234.50", "$987.00"])["decimal"] == "."
    assert detect(["€ 1.234", "€ 5.678", "€ 9.999"])["decimal"] is None  # ask, do not guess


def test_detection_wants_a_reason_to_act():
    assert detect(["1", "2.5", "3"]) is None                            # plain numbers: typing reads them
    assert detect(["Delft", "Rotterdam", "€ 5"]) is None                # mostly text
    assert detect(["+31 6 1234 5678", "+31 10 123 4567"]) is None      # phone numbers
    d = detect(["12%", "3.5%", "100%", "0%"])
    assert d["decimal"] == "." and d["percent"] and not d["currency"]
    d = detect(["(1200)", "300", "(15)", "42"])
    assert d["brackets"] and d["decimal"] == "."
