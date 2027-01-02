"""Everything that is known reaches every place that needs it, and no mark or reading gets lost.
All of it is invented."""

import io
from datetime import date, timedelta

import pytest
from conftest import ok, refused
from openpyxl import load_workbook
from test_ai_review import read
from test_medication import about
from test_results import add

from blutbild_buddy import assistant, samples, suggest, texts
from blutbild_buddy.excel import range_text
from blutbild_buddy.numbers import strange

STRANGE = "Inventin 12 antigen"


@pytest.fixture
def base(family):
    return f"/api/people/{family['person']}"


@pytest.fixture
def owner(family, base):
    ok(family["owner"].patch(base, json={"sex": "female", "birth_date": "1980-03-15"}))
    return family["owner"]


def every(facts, *skip):
    """The facts for each text about everything, and for the assistant."""
    return {"overall": facts.overall(), "holistic": facts.holistic(),
            "assistant": assistant.facts(facts, [])[0]}


# Names that the app does not know


def test_a_name_that_the_app_does_not_know_reaches_every_text(owner, base, home, family):
    for day, value in (("2026-09-01", "9"), ("2026-10-01", "31")):
        add(owner, base, None, value, "U/l", "<20", day, name=STRANGE)
    add(owner, base, None, "5", "U/l", "<20", name="Harmlessin")
    facts = about(home, family)
    found = every(facts)
    for one in found.values():
        assert f"{STRANGE} (a test that the app does not know)" in one
        assert "2026-10-01: 31 U/l, range up to 20, above its range" in one
    assert "9 U/l" in found["assistant"] and "Harmlessin" in found["assistant"]
    assert "Harmlessin" not in found["overall"]  # the short text only names what stands out
    area = facts.area("other")
    assert STRANGE in area and "Harmlessin" in area
    # So nothing is listed as missing that could never be written.
    wanted = facts.everything(texts.KINDS)
    assert ("area", "other") in wanted and ("holistic", "") in wanted
    assert all(facts.about(*one) for one in wanted)
    # The number in its name is no value.
    assert strange(f"{STRANGE} is at 31 U/l.", found["overall"], facts.names()) == []


def test_the_name_of_an_unknown_test_can_be_the_id_of_a_marker(owner, base, home, family):
    add(owner, base, "crp", "3", "mg/l", "<5")
    add(owner, base, None, "77", "", "", name="c r p")
    text = assistant.facts(about(home, family), [])[0]
    assert text.count("77") == 1 and text.count("3 mg/l") == 1


def test_the_assistant_can_correct_a_test_that_the_app_does_not_know(owner, base, home, family):
    one = add(owner, base, None, "31", "U/l", "<20", name=STRANGE)
    facts = about(home, family)
    refs = assistant.facts(facts, [])[1]
    name = next(ref for ref, result in refs.items() if result == one)
    said = ["The right number is 13."]
    changes, faults = suggest.read(f'CHANGE CORRECT {name} = 13 | "The right number is 13"',
                                   suggest.offer(facts, [], refs), said)
    assert not faults and changes[0]["value"] == "13"


# What people and doctors said


def test_notes_and_talks_with_a_doctor_reach_every_text(owner, base, home, family):
    add(owner, base, "ldl_cholesterol", "168", "mg/dl", "<116", note="after the holidays",
        date_source="report")
    [risk] = ok(owner.get(f"{base}/results"))["risks"]
    before = about(home, family)
    ok(owner.put(f"{base}/risks/{risk['key']}/discussed", json={
        "date": "2026-11-10", "note": "first more sport"}))
    facts = about(home, family)
    found = every(facts) | {"risk": facts.risk(risk["key"])}
    for kind, one in found.items():
        assert 'discussed it with a doctor on 2026-11-10: "first more sport"' in one, kind
        assert 'Note of the person: "after the holidays"' in one, kind
        assert "2026-11-02 (day of the report, the sample can be older): 168 mg/dl" in one, kind
    assert 'Note of the person: "after the holidays"' in facts.interpretation("ldl_cholesterol")
    # The text was written without it, so it is outdated now.
    assert texts.basis(before.risk(risk["key"])) != texts.basis(found["risk"])


def test_the_note_of_a_personal_range(owner, base, home, family):
    add(owner, base, "ldl_cholesterol", "90", "mg/dl", "<116")
    ok(owner.put(f"{base}/ranges/ldl_cholesterol", json={
        "range": "<70", "unit": "mg/dl", "note": "since the invented stroke"}))
    line = about(home, family).interpretation("ldl_cholesterol")
    assert 'up to 70, set by a doctor for this person ("since the invented stroke")' in line


def test_texts_know_what_else_belongs_to_it(owner, base, home, family):
    day = str(date.today() - timedelta(20))
    add(owner, base, "ferritin", "8", "µg/l", "15 - 150", day)
    add(owner, base, "hemoglobin", "10.9", "g/dl", "12 - 16", day)
    ok(owner.post(f"{base}/findings", json={
        "date": day, "title": "Invented pallor", "area": "blood", "follow_up": "needed"}))
    facts = about(home, family)
    found = {one.key: facts.risk(one.key) for one in facts.assessment.risks}
    [finding] = [text for key, text in found.items() if key.startswith("finding")]
    # The text about a finding knows the results of the same part of the body, and the others
    # know the finding.
    assert "Other results that belong to it" in finding and "10.9 g/dl" in finding
    assert finding.count("Invented pallor (") + finding.count("Invented pallor,") >= 1
    others = [text for key, text in found.items() if not key.startswith("finding")]
    assert others and all("Invented pallor, follow-up needed" in one for one in others)
    assert "Invented pallor, follow-up needed" in facts.interpretation("hemoglobin")


def test_medication_between_the_results_for_the_assistant_and_areas(owner, base, home, family):
    for day in ("2025-01-05", "2025-02-05"):
        add(owner, base, "potassium", "4", "mmol/l", "3.5 - 5.1", day)
    for name, first in (("Invented-pril", "2025-01-10"), ("Long-known", "2019-03-01"),
                        ("New-one", "2025-04-01")):
        ok(owner.post(f"{base}/medications", json={"name": name, "first": {
            "day": first, "amount": 2.5, "unit": "mg", "frequency": "daily"}}))
    facts = about(home, family)
    for text in (facts.holistic(), assistant.facts(facts, [])[0]):
        part = text.split("Changes of the medication between the results.")[1]
        assert ("- Between the results of 2025-01-05 and 2025-02-05: Invented-pril was started "
                "(2.5 mg, once a day), 2025-01-10") in part
        assert "- After the newest results (2025-02-05): New-one was started" in part
        assert "Long-known" not in part  # before all results. The list of the medication has it
    assert "Between 2025-01-05 and 2025-02-05: Invented-pril was started" in facts.area("kidneys")


def test_left_out_points_are_counted(owner, base, home, family, monkeypatch):
    for marker in ("ldl_cholesterol", "triglycerides", "crp"):
        add(owner, base, marker, "400", "mg/l" if marker == "crp" else "mg/dl", "<5")
    monkeypatch.setattr(texts, "MOST_RISKS", 1)
    facts = about(home, family)
    left = len(facts.assessment.risks) - 1
    assert f"- {left} more points, which are less urgent, are not listed here" in facts.overall()


# Excel


def test_excel_has_notes_sources_and_personal_ranges(owner, base, home, model):
    read(owner, base, home, model, samples.BLOOD)
    add(owner, base, "platelets", "150000", "/µl", "140000 - 360000")
    add(owner, base, "urine_leukocytes", ">1250000", "/µl", "<12345")
    ok(owner.post(f"{base}/readings/one", json={
        "day": "2026-11-02", "time": "07:30", "systolic": 128, "diastolic": 82,
        "note": "=after coffee"}))
    ok(owner.put(f"{base}/ranges/ldl_cholesterol", json={
        "range": "<70", "unit": "mg/dl", "note": "after the stroke"}))
    book = load_workbook(io.BytesIO(owner.get(f"{base}/results.xlsx?language=en").content))
    head, *rows = book["Results"].values
    found = {row[2]: dict(zip(head, row, strict=True)) for row in rows}
    assert found["Platelets"]["Range"] == "140000 – 360000"
    assert (found["Platelets"]["Date is from"], found["Platelets"]["Report"]) == ("sample", None)
    hemoglobin = found["Hemoglobin"]
    assert hemoglobin["Laboratory"] == samples.BLOOD.laboratory and hemoglobin["Report"]
    assert any(row[5] == "> 1250000" and row[7] == "≤ 12345" for row in rows)
    assert list(book["Blood pressure"].values)[1][6] == "'=after coffee"
    assert list(book["Personal ranges"].values)[1] == (
        "LDL cholesterol", "<70", "mg/dl", "after the stroke")


def test_numbers_of_ranges_keep_their_digits(home):
    from types import SimpleNamespace

    def shown(low, high, language="en"):
        return range_text(SimpleNamespace(words=(), titer=None, low=low, high=high), None, language)

    assert shown(150000, 1234567) == "150000 – 1234567"
    assert shown(3.5, 5.125, "de") == "3,5 – 5,125"
    assert shown(1.23456789, 9.87654321) == "1.23456789 – 9.87654321"
    assert shown(0.123456789, None) == "≥ 0.123456789"
    assert shown(0.123456789, None, "de") == "≥ 0,123456789"


# What a person undoes comes back as it was


def test_undoing_brings_back_that_only_the_ai_has_read_it(owner, base, home, model):
    report, _before = read(owner, base, home, model, samples.BLOOD)

    def result(name):
        return next(one for one in ok(owner.get(f"{base}/results"))["results"]
                    if one["name"] == name)

    def undo():
        ok(owner.post(f"{base}/changes/{ok(owner.get(f'{base}/changes'))[0]['id']}/undo"))

    def unconfirmed():
        return {one["item"]["id"] for one in ok(owner.get(f"{base}/unconfirmed"))}

    one = result("Kalium")
    assert one["ai"] and one["id"] in unconfirmed()
    ok(owner.put(f"{base}/results/{one['id']}/used", json={"used": False}))
    assert not result("Kalium")["ai"]
    undo()
    assert result("Kalium")["ai"] and result("Kalium")["used"] and one["id"] in unconfirmed()
    # A correction that is undone as well.
    full = ok(owner.get(f"{base}/results/{one['id']}"))
    body = {"marker_id": one["marker_id"], "name": one["name"], "date": one["date"],
            "value": "4,8", "unit": full["printed"]["unit"], "range": full["printed"]["range"],
            "confirmed": True}
    ok(owner.put(f"{base}/results/{one['id']}", json=body))
    assert not result("Kalium")["ai"]
    undo()
    assert result("Kalium")["ai"]
    # Somebody has confirmed it now. Undoing something else does not change that.
    ok(owner.put(f"{base}/results/{one['id']}/confirm"))
    ok(owner.put(f"{base}/results/{one['id']}/used", json={"used": False}))
    undo()
    assert not result("Kalium")["ai"] and one["id"] not in unconfirmed()
    assert report


# Readings at home


@pytest.mark.parametrize(("kind", "body"), [
    ("glucose", {"value": "104", "unit": "mg/dl", "context": "fasting"}),
    ("weight", {"value": "71.4", "unit": "kg"})])
def test_a_typed_reading_is_not_saved_twice(owner, base, kind, body):
    path, body = f"{base}/{kind}", body | {"day": "2026-11-02", "time": "07:30"}
    one = ok(owner.post(path, json=body))["id"]
    refused(owner.post(path, json=body), 409, "reading_known")
    ok(owner.post(path, json=body | {"time": "07:45"}))
    # Without a time, two equal ones can both be real.
    for _ in range(2):
        ok(owner.post(path, json=body | {"time": None}))
    assert ok(owner.get(path))["count"] == 4
    # What was deleted comes back instead of standing beside its old row.
    ok(owner.delete(f"{path}/{one}"))
    assert ok(owner.post(path, json=body | {"note": "again"}))["id"] == one
    assert ok(owner.get(path))["count"] == 4


@pytest.mark.parametrize(("very", "other", "urgency"), [
    ({"time": "08:00"}, {"time": "20:00"}, "discuss"),
    ({"time": "08:00"}, {}, "act"), ({}, {"time": "20:00"}, "act"), ({}, {}, "act"),
    ({"part": "morning"}, {"part": "evening"}, "discuss"),
    ({"part": "evening"}, {"part": "morning"}, "act")])
def test_a_very_high_reading_without_a_known_order(owner, base, very, other, urgency):
    day = str(date.today())
    for reading, systolic in ((very, 195), (other, 130)):
        ok(owner.post(f"{base}/readings/one", json={
            "day": day, "systolic": systolic, "diastolic": 80, **reading}))
    [risk] = [one for one in ok(owner.get(f"{base}/results"))["risks"]
              if one["key"] == "pressure:very_high"]
    assert risk["urgency"] == urgency
