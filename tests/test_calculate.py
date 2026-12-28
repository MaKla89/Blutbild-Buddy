import pytest

from blutbild_buddy import calculate
from blutbild_buddy.calculate import Request, Value

VALUES = {"R1": Value(98, "98 mg/dl"), "R2": Value(12, "12 mU/l"), "R3": Value(0.9, "0,9 mg/dl"),
          "AGE": Value(46, "46"), "HEIGHT": Value(186, "186 cm"), "WEIGHT": Value(105, "105 kg")}


@pytest.mark.parametrize(("formula", "result"), [
    ("[R1] * [R2] / 405", "2.90"), ("[WEIGHT] / ([HEIGHT] / 100)^2", "30.4"),
    ("R1 × R2 ÷ 405", "2.90"), ("-[R1] + 100", "2.00"), ("sqrt([R2] * 3)", "6.00"),
    # CKD-EPI 2021 for women, with powers and a choice of the smaller one.
    ("142 * min([R3]/0.7, 1)^-0.241 * max([R3]/0.7, 1)^-1.2 * 0.9938^[AGE] * 1.012", "79.8"),
    ("[R1] / 100000", "0.00098"),
])
def test_formulas(formula, result):
    assert calculate.run(Request("x", formula), VALUES).shown("en") == result


@pytest.mark.parametrize("formula", [
    "", "[R9] * 2", "98 * 12 / 405", "[R1] / 0", "[R1] mg/dl * 2", "min([R3], 0,7)", "[R1] / 1,5",
    "__import__('os')", "[R1].real", "open([R1])", "sqrt(-[R1])", "(-[R1])^0.5", "9^9^9^9 * [R1]",
    "[R1] if 1 else 2", "[R1] and 1", "(" * 200 + "[R1]", "[R1] + 1" * 100, "[R1] * 'a'", "ln(0)",
])
def test_everything_else_is_refused(formula):
    with pytest.raises(calculate.Impossible):
        calculate.run(Request("x", formula), VALUES)


def test_a_number_of_the_person_and_names():
    asked = Request("BMI", "95 / 1.86^2")
    with pytest.raises(calculate.Impossible):
        calculate.run(asked, {})
    assert calculate.run(asked, {}, {95}).shown("de") == "27,5"
    calculate.run(Request("eGFR (CKD-EPI 2021)", "[R1]"), VALUES)
    with pytest.raises(calculate.Impossible):  # it would be shown like a result
        calculate.run(Request("Kalium 9,8 mmol/l", "[R1]"), VALUES)


def test_requests_in_an_answer():
    text = ("Moment.\n- **CALC** HOMA-IR = [R1] * [R2] ** 1 / 405 = 2.9\n`CALC [R1] / 2`\n"
            "CALCIUM = 2")
    assert calculate.requests(text) == [
        Request("HOMA-IR", "[R1] * [R2] ** 1 / 405"), Request("", "[R1] / 2")]
    assert calculate.without_requests(text) == "Moment.\n\n\nCALCIUM = 2"
    found = calculate.run(Request("Test", "min([R1] / 0.7, 1) * [R2]"), VALUES)
    assert calculate.written(found, VALUES, "de") == (
        "Test = min(98 mg/dl [R1] / 0,7; 1) × 12 mU/l [R2] = 12,0")


@pytest.mark.parametrize(("height", "weight", "age", "expected"), [
    (186, 105, 46, "counts as obesity"), (180, 81, 30, "counts as overweight"),
    (180, 80, None, "counts as normal weight"), (180, 59, 30, "counts as underweight"),
    (140, 50, 11, "do not apply at this age"),
])
def test_bmi(height, weight, age, expected):
    assert expected in calculate.bmi(height, weight, age, "de")
