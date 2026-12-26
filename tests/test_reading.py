"""What is printed in reports. Several of these were read wrongly by version 1."""

import pytest

from blutbild_buddy import reading
from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.knowledge.store import shipped

KNOWLEDGE = Knowledge(shipped())


@pytest.mark.parametrize(("text", "unit", "expected"), [
    ("13,18", None, 13.18), ("13.18", None, 13.18), ("1.234,5", None, 1234.5),
    ("1,234.5", None, 1234.5), ("7.500", "/µl", 7500), ("7.500", "mg/dl", 7.5),
    ("250.000", None, 250000), ("0.250", None, 0.25), ("1.234.567", None, 1234567),
    ("150 000", None, 150000), ("-3", None, -3), ("−3,5", None, -3.5), ("5.", None, 5),
    ("1.2.3", None, None), ("12.34,5", None, None), ("abc", None, None), ("", None, None),
])
def test_numbers(text, unit, expected):
    assert reading.number(text, unit) == expected


def read(text, unit=None):
    one = reading.value(text, KNOWLEDGE, unit)
    return one.kind, one.sign, one.value or one.word or one.titer


@pytest.mark.parametrize(("text", "expected"), [
    ("168 mg/dl", ("number", None, 168)), ("12,3 (H)", ("number", None, 12.3)),
    ("5 x10^3/µl", ("number", None, 5)),
    ("<0,5", ("number", "<", 0.5)), ("> 90", ("number", ">", 90)), ("≤5", ("number", "<", 5)),
    ("kleiner 0,5", ("number", "<", 0.5)),
    ("negativ", ("words", None, "negative")), ("Negativ (-)", ("words", None, "negative")),
    ("nicht nachweisbar", ("words", None, "negative")),
    ("not detected", ("words", None, "negative")),
    ("Spur", ("words", None, "trace")), ("(+)", ("words", None, "trace")),
    ("++", ("words", None, "plus_2")), ("2+", ("words", None, "plus_2")),
    ("1:320", ("titer", None, 320)), ("1 : 1.280", ("titer", None, 1280)),
    ("<1:80", ("titer", "<", 80)),
    ("s. Kommentar", ("none", None, None)), ("4,2-6,1", ("none", None, None)),
    ("120/80", ("none", None, None)), ("5 x 10^3", ("none", None, None)),
    ("-3 - 3", ("none", None, None)), ("", ("none", None, None)),
])
def test_values(text, expected):
    assert read(text) == expected


@pytest.mark.parametrize(("text", "low", "high"), [
    ("4,2-6,1", 4.2, 6.1), ("4.2 – 6.1 mmol/l", 4.2, 6.1), ("-3 - 3", -3, 3), ("0 bis 5", 0, 5),
    ("< 5", None, 5), ("≤ 5", None, 5), ("bis 5", None, 5), ("> 60", 60, None),
    ("4.000-10.000", 4000, 10000), ("[3,5 - 5,1]", 3.5, 5.1),
])
def test_ranges(text, low, high):
    one = reading.expected(text, KNOWLEDGE)
    assert (one.low, one.high) == (low, high)


def test_other_ranges():
    assert reading.expected("negativ", KNOWLEDGE).words == ("negative",)
    assert reading.expected("negativ / Spur", KNOWLEDGE).words == ("negative", "trace")
    assert reading.expected("<1:80", KNOWLEDGE).titer == 40
    assert reading.expected("bis 1:80", KNOWLEDGE).titer == 80
    for text in ("", "s. Befund", "6-4", "4-6-7", "< 5 - 6", "5"):
        assert reading.expected(text, KNOWLEDGE) is None, text
    assert reading.looks_reversed("6-4") and not reading.looks_reversed("4-6")
