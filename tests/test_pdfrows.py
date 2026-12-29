"""The text inside a PDF says in which row and column a value stands. Unknown is always better
than wrong: a value may only be proven if nothing else in its row is left over."""

import pytest
from conftest import ok
from fake_model import copied
from test_reports import base, changed, get, owner, questions, send, upload  # noqa: F401

from blutbild_buddy import columns, cutout, extract, pdfrows, samples
from blutbild_buddy.pdfrows import Word

HEADS = [{"index": 0, "header": "Untersuchung", "role": "name"}]


def line(*cells):
    """Cells as (place, text). A space separates two words of a cell."""
    found = []
    for place, text in cells:
        for number, word in enumerate(text.split(" ")):
            found.append(Word(place, place + 5 * len(word), word, number == 0))
            place += 5 * len(word) + 3
    return found


def page(*rows, results=("Ergebnis",)):
    """(name, {column: value}, unit, range)"""
    return extract.Page.model_validate({
        "columns": HEADS + [{"index": number, "header": one, "role": "result"}
                            for number, one in enumerate(results, 1)],
        "rows": [{"name": name, "unit": unit, "range": limits, "values": [
            {"column": column, "text": text} for column, text in values.items()]}
            for name, values, unit, limits in rows], "findings": []})


def judged(value, *cells, unit="mmol/l", limits="3,5 - 5,1", name="Kalium"):
    found = pdfrows.compare(page((name, {1: value}, unit, limits)), [line((0, name), *cells)])
    if found.proven:
        return "proven"
    return found.other[0, 1].text if found.other else "unknown"


@pytest.mark.parametrize(("value", "cells", "expected"), [
    ("4,3", [(100, "4,3"), (150, "mmol/l"), (200, "3,5 - 5,1")], "proven"),
    ("4,3", [(100, "3,5 - 5,1"), (150, "4,3 mmol/l")], "proven"),
    ("5,9", [(100, "5,9 +"), (150, "mmol/l"), (200, "3,5 - 5,1")], "proven"),
    ("5,9", [(100, "5,9H"), (150, "mmol/l"), (200, "(3,5 - 5,1)")], "proven"),
    ("4,3", [(60, "......"), (100, "4,3mmol/l"), (200, "3,5-5,1")], "proven"),
    # Another number stands there.
    ("139", [(100, "4,3"), (150, "mmol/l"), (200, "3,5 - 5,1")], "4,3"),
    ("43", [(100, "4,3"), (150, "mmol/l"), (200, "3,5 - 5,1")], "4,3"),
    ("0,5", [(100, "< 0,5"), (150, "mmol/l"), (200, "3,5 - 5,1")], "<0,5"),
    ("5,1", [(100, "4,3 +"), (150, "mmol/l"), (200, "3,5 - 5,1")], "4,3"),
    ("139", [(100, "4,3"), (150, "mmol/l"), (200, "1,0 - 2,0")], "4,3"),  # another range, too
    # The same number, but not copied exactly.
    ("4.3", [(100, "4,3"), (150, "mmol/l"), (200, "3,5 - 5,1")], "unknown"),
    # Something is left over, or missing: nobody can tell.
    ("4,3", [(100, "4,3"), (130, "4,1"), (150, "mmol/l"), (200, "3,5 - 5,1")], "unknown"),
    ("4,3", [(100, "4,3"), (150, "mmol/l"), (200, "3,5 - 5,3")], "unknown"),
    ("4,3", [(100, "4,3"), (150, "µmol/l"), (200, "3,5 - 5,1")], "unknown"),
    ("4,3", [(100, "4,3 siehe Kommentar"), (200, "mmol/l 3,5 - 5,1")], "unknown"),
    ("4,3", [(150, "mmol/l"), (200, "3,5 - 5,1")], "unknown"),  # the value is a line below
    ("0,5", [(100, "- 0,5"), (150, "mmol/l"), (200, "3,5 - 5,1")], "unknown"),
])
def test_one_row(value, cells, expected):
    assert judged(value, *cells) == expected


def test_words_and_titers():
    assert judged("negativ", (100, "negativ"), (200, "negativ"), unit="", limits="negativ") == (
        "proven")
    assert judged("(+)", (100, "(+)"), unit="", limits="") == "proven"
    assert judged("+", (100, "(+)"), unit="", limits="") == "unknown"
    assert judged("1:380", (100, "1:380"), (200, "< 1:80"), unit="", limits="<1:80") == "proven"


def test_the_name_must_be_certain():
    row = [(100, "4,3"), (150, "mmol/l"), (200, "3,5 - 5,1")]
    read = page(("Kalium", {1: "4,3"}, "mmol/l", "3,5 - 5,1"))
    urine = [line((0, "Kalium"), (100, "9,9"), (150, "mmol/l"), (200, "3,5 - 5,1"))]
    assert pdfrows.compare(read, [line((0, "Kalium"), *row), *urine]) == pdfrows.Rows()
    assert pdfrows.compare(read, [line((0, "Kaliumchlorid"), *row)]) == pdfrows.Rows()
    # "Kalium" is the one that stands alone in its cell.
    longer = line((0, "Kalium im Urin"), (100, "9,9"), (150, "mmol/l"), (200, "3,5 - 5,1"))
    assert pdfrows.compare(read, [longer, line((0, "Kalium"), *row)]).proven == {(0, 1)}


def test_the_column_of_an_empty_cell():
    lines = [line((0, "Untersuchung"), (100, "Ergebnis"), (160, "Vorwert")),
             line((0, "Kalium"), (160, "4,3"), (250, "mmol/l"))]
    both = ("Ergebnis", "Vorwert")
    right = pdfrows.compare(page(("Kalium", {2: "4,3"}, "mmol/l", ""), results=both), lines)
    assert right.proven == {(0, 2)}
    wrong = pdfrows.compare(page(("Kalium", {1: "4,3"}, "mmol/l", ""), results=both), lines)
    assert wrong.other == {(0, 1): pdfrows.Other(column="Vorwert")}
    # Between the columns, or without a line of headings: unknown.
    middle = [lines[0], line((0, "Kalium"), (143, "4,3"), (250, "mmol/l"))]
    for text in (middle, lines[1:]):
        assert pdfrows.compare(page(("Kalium", {1: "4,3"}, "mmol/l", ""), results=both),
                               text) == pdfrows.Rows()


@pytest.mark.parametrize("sample", [samples.BLOOD, samples.COLUMNS])
def test_no_mistake_of_a_real_page_is_proven(tmp_path, sample):
    """Every value is replaced by the one of the next row, and by one with another digit."""
    file = tmp_path / "report.pdf"
    file.write_bytes(samples.pdf(sample))
    lines = cutout.words(file, 1)
    read = columns.check(extract.Page.model_validate(copied(sample)))
    every = {(place, cell.column) for place, row in enumerate(read.rows) for cell in row.values}
    assert pdfrows.compare(read, lines).proven == every
    for place, column in every:
        cell, after = (next(one for one in read.rows[number % len(read.rows)].values
                            if one.column == column) for number in (place, place + 1))
        for wrong in (after.text, cell.text.replace(cell.text[-1], str(9 - int(cell.text[-1])))):
            page_ = read.model_copy(deep=True)
            next(one for one in page_.rows[place].values if one.column == column).text = wrong
            found = pdfrows.compare(page_, lines)
            assert found.other[place, column].text == cell.text, (cell.text, wrong)
            assert found.proven == every - {(place, column)} or len(sample.dates) > 1


# From the file to the review


def exchanged(sample, *names):
    """The values of these two rows were mixed up."""
    first = copied(sample)
    rows = [next(row for row in first["rows"] if row["name"] == one) for one in names]
    rows[0]["values"], rows[1]["values"] = rows[1]["values"], rows[0]["values"]
    return first


def test_two_rows_that_were_mixed_up(owner, base, home, model):  # noqa: F811
    # Nobody could notice this before: both values are on the page, and possible.
    model.otherwise = exchanged(samples.BLOOD, "GPT (ALT)", "Gamma-GT")
    report = upload(owner, base)
    home.work()
    found = get(owner, base, report)
    asked = {one["printed"]["name"]: one for one in found["items"] if one["questions"]}
    assert {name: one["questions"] for name, one in asked.items()} == {
        "GPT (ALT)": [{"code": "not_in_row", "column": "", "suggest": {"value": "23"}}],
        "Gamma-GT": [{"code": "not_in_row", "column": "", "suggest": {"value": "17"}}]}
    # The AI review looks at the page, and reads what the PDF says.
    model.truth = copied(samples.BLOOD)
    ok(owner.post(f"{base}/reports/{report}/ai_review"))
    home.work()
    found = get(owner, base, report)
    assert found["open"] == 0
    assert {one["printed"]["name"]: one["content"]["value"] for one in found["items"]
            if one["questions"]} == {"GPT (ALT)": "23", "Gamma-GT": "17"}


def slipped(sample):
    """Every value stands one row too high."""
    first = copied(sample)
    values = [row["values"] for row in first["rows"]]
    for row, new in zip(first["rows"], values[1:] + values[:1], strict=True):
        row["values"] = new
    return first


def test_a_page_that_slipped_is_read_again(owner, base, home, model):  # noqa: F811
    model.answers = [slipped(samples.BLOOD), copied(samples.BLOOD)]
    report = upload(owner, base)
    home.work()
    told = model.requests[1]["messages"][1]["content"][2]["text"]
    assert '"Leukozyten"' in told and "4,71" not in told and "6,42" not in told
    assert (len(model.requests), get(owner, base, report)["open"]) == (2, 0)


def test_one_question_if_it_slips_again(owner, base, home, model):  # noqa: F811
    model.otherwise = slipped(samples.BLOOD)
    report = upload(owner, base)
    home.work()
    [question] = get(owner, base, report)["head"]["questions"]
    assert (question["code"], question["rows"], len(model.requests)) == ("text_differs", True, 2)
    assert question["count"] > 10
    assert "not_in_row" not in sum(questions(get(owner, base, report)).values(), [])


def test_what_the_text_settles(owner, base, home, model):  # noqa: F811
    page_ = changed(samples.BLOOD, **{"Gamma-GT": (["612"], "< 40", "U/l"),
                                      "Kalium": (["7,9"], "3,5 - 5,1", "mmol/l")})
    model.otherwise = copied(page_)
    for row in model.otherwise["rows"]:
        row["unsure"] = row["name"] in ("Natrium", "Kalium")
    report = upload(owner, base, page_)
    home.work()
    found = get(owner, base, report)
    # Fifteen times the limit, and hard to read, but the PDF has the same row. "Act soon" stays.
    assert questions(found) == {"Kalium": ["unlikely"]}
    entry = next(one for one in found["items"] if one["printed"]["name"] == "Gamma-GT")
    assert entry["printed"]["proven"]
    # Another day, and the values are compared again. It is still proven.
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2024-05-01", "confirmed": True}))
    assert questions(get(owner, base, report)) == {"Kalium": ["unlikely"]}


def test_a_scan_settles_nothing(owner, base, home, model, monkeypatch):  # noqa: F811
    monkeypatch.setattr("blutbild_buddy.pages._is_scan", lambda _page: True)
    model.otherwise = copied(changed(samples.BLOOD, **{"Gamma-GT": (["612"], "< 40", "U/l")}))
    report = ok(send(owner, base))["id"]
    home.work()
    assert questions(get(owner, base, report)) == {"Gamma-GT": ["unlikely"]}
