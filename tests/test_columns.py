"""Which column holds results, and which one the reference ranges."""

import pytest
from fake_model import copied
from pydantic import ValidationError

from blutbild_buddy import columns, extract, samples


def page(heads, rows, ranges=(), **more):
    """`heads`: (heading, role) of all columns behind the name. `rows`: name -> cells."""
    ranges = dict(ranges)
    return extract.Page.model_validate({
        "columns": [{"index": 0, "header": "Untersuchung", "role": "name"}] + [
            {"index": number, "header": header, "role": role}
            for number, (header, role) in enumerate(heads, 1)],
        "rows": [{"name": name, "unit": "", "range": ranges.get(name, ""), "values": [
            {"column": number, "text": text} for number, text in enumerate(cells, 1) if text]}
            for name, cells in rows.items()],
        "findings": []} | more)


def seen(checked):
    return ({one.header: one.role for one in checked.columns if one.role != "name"},
            {row.name: ([cell.text for cell in row.values], row.range) for row in checked.rows})


TWO = {"PH": ("7.38", "7.40"), "PCO2": ("38.0", "41.5"), "HCO3": ("24.0", "25.5"),
       "QPO2/FO2": ("250", "240")}
RANGES = {"PH": "7,35 - 7,45", "PCO2": "35,0 - 45,0", "HCO3": "22,0 - 26,0"}
RIGHT = {name: (list(cells), RANGES.get(name, "")) for name, cells in TWO.items()}


@pytest.mark.parametrize("sample", samples.ALL, ids=lambda one: one.name)
def test_a_page_that_was_copied_correctly_stays_as_it_is(sample):
    right = extract.Page.model_validate(copied(sample))
    assert columns.check(right) == right


def test_two_samples_and_a_range():
    right = page([("08:10", "result"), ("14:30", "result"), ("REFERENZ-BEREICH", "range")], TWO,
                 RANGES)
    assert columns.check(right) == right


@pytest.mark.parametrize("header", ["REFERENZ-BEREICH", "", "alters- und geschlechtsspezifisch"])
@pytest.mark.parametrize("ranges", [{}, RANGES], ids=["empty", "copied"])
def test_the_range_was_called_a_sample(header, ranges):
    rows = {name: (*cells, RANGES.get(name, "")) for name, cells in TWO.items()}
    roles, found = seen(columns.check(page(
        [("08:10", "result"), ("14:30", "result"), (header, "result")], rows, ranges)))
    assert found == RIGHT and roles == {"08:10": "result", "14:30": "result", header: "range"}


def test_a_sample_was_called_the_range():
    rows = {name: (cells[0], "", RANGES.get(name, "")) for name, cells in TWO.items()}
    wrong = page([("08:10", "result"), ("14:30", "range"), ("Normbereich", "result")], rows,
                 {name: cells[1] for name, cells in TWO.items()})
    roles, found = seen(columns.check(wrong))
    assert found == RIGHT
    assert roles == {"08:10": "result", "14:30": "result", "Normbereich": "range"}


def test_a_sample_with_a_date_was_called_the_range():
    wrong = page([("01.02.2026", "result"), ("09.06.2026", "range")],
                 {name: (cells[0],) for name, cells in TWO.items()},
                 {name: cells[1] for name, cells in TWO.items()})
    roles, found = seen(columns.check(wrong))
    assert set(roles.values()) == {"result"}
    assert found == {name: (list(cells), "") for name, cells in TWO.items()}


def test_limits_in_two_columns():
    rows = {"Kalium": ("4,0", "4,4", "3,5", "5,1"), "CRP": ("2", "3", "", "5"),
            "HDL": ("48", "51", "40", "")}
    _roles, found = seen(columns.check(page(
        [("a", "result"), ("b", "result"), ("von", "result"), ("bis", "result")], rows)))
    assert found == {"Kalium": (["4,0", "4,4"], "3,5 - 5,1"), "CRP": (["2", "3"], "< 5"),
                     "HDL": (["48", "51"], "> 40")}


def test_a_column_that_repeats_the_limits():
    rows = {"Kalium": ("4,0", "5,1"), "Natrium": ("141", "145"), "Calcium": ("2,4", "2,55")}
    ranges = {"Kalium": "3,5 - 5,1", "Natrium": "136 - 145", "Calcium": "2,2 - 2,55"}
    _roles, found = seen(columns.check(page([("a", "result"), ("b", "result")], rows, ranges)))
    assert found == {name: ([cells[0]], ranges[name]) for name, cells in rows.items()}


def test_one_row_that_slipped():
    rows = TWO | {"PO2": ("52.0", "48.0", "80,0 - 90,0")}
    _roles, found = seen(columns.check(page(
        [("08:10", "result"), ("14:30", "result"), ("x", "result")], rows, RANGES)))
    assert found["PO2"] == (["52.0", "48.0"], "80,0 - 90,0")
    # Value and range in each other's place: put right, and a person has a look.
    checked = columns.check(page([("Ergebnis", "result"), ("Norm", "range")], {
        "Kalium": ("3,5 - 5,1",), "Natrium": ("141",)}, {"Kalium": "4,0", "Natrium": "136 - 145"}))
    assert seen(checked)[1]["Kalium"] == (["4,0"], "3,5 - 5,1") and checked.rows[0].unsure


def test_real_results_that_look_like_ranges():
    # Counted cells in urine, and allergy tests without any reaction.
    cells = {"Leukozyten": ("0-5", "5-10"), "Erythrozyten": ("0-2", "0-2"), "Epithelien": ("0-1",)}
    urine = page([("a", "result"), ("b", "result"), ("Norm", "range")], cells,
                 {"Leukozyten": "0-4", "Erythrozyten": "0-3", "Epithelien": "0-5"})
    assert columns.check(urine) == urine
    names = ("Birke", "Gräser", "Katze", "Milben")
    allergy = page([("a", "result"), ("b", "result"), ("Norm", "range")],
                   {one: ("<0,35", "<0,35") for one in names}, dict.fromkeys(names, "<0,35"))
    assert columns.check(allergy) == allergy
    zeros = page([("a", "result"), ("b", "result"), ("Norm", "range")],
                 {one: ("0", "1") for one in names}, dict.fromkeys(names, "0 - 2"))
    assert columns.check(zeros) == zeros


def test_what_nothing_proves_is_a_question():
    rows = {"LDL": ("156", "116"), "HDL": ("48", "40"), "Triglyceride": ("167", "150")}
    checked = columns.check(page([("a", "result"), ("Zielwert", "result")], rows))
    assert checked.doubtful == [2] and len(checked.rows[0].values) == 2
    signs = {name: (one, f"<{other}") for name, (one, other) in rows.items()}
    assert columns.check(page([("a", "result"), ("b", "result")], signs)).doubtful == [2]


def test_a_range_cell_among_the_values():
    """The column is right, only the cell was copied twice. That is no reason to start again."""
    found = extract.Page.model_validate({
        "columns": [{"index": 0, "header": "a", "role": "result"},
                    {"index": 1, "header": "Norm", "role": "range"}],
        "rows": [{"name": "Kalium", "values": [{"column": 0, "text": "4,0"},
                                               {"column": 1, "text": "3,5 - 5,1"}]}],
        "findings": []})
    assert seen(found)[1] == {"Kalium": (["4,0"], "3,5 - 5,1")}
    # A measurement there is a mistake that could lose a value. Then the model is asked again.
    with pytest.raises(ValidationError):
        extract.Page.model_validate({
            "columns": [{"index": 0, "header": "a", "role": "result"},
                        {"index": 1, "header": "Norm", "role": "range"}],
            "rows": [{"name": "Kalium", "range": "3,5 - 5,1", "values": [
                {"column": 0, "text": "4,0"}, {"column": 1, "text": "4,4"}]}], "findings": []})
