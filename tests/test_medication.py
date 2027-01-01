"""Medication: its course, and what the analyses learn from it. Everything is invented."""

import io
from datetime import date

import pytest
from conftest import ok, refused
from openpyxl import load_workbook

from blutbild_buddy import medication, numbers, texts
from blutbild_buddy.medication import Medication, Step
from blutbild_buddy.models import Person

START = {"day": "2025-01-10", "amount": 2.5, "unit": "mg", "frequency": "daily",
         "reason": "high blood pressure"}


@pytest.fixture
def base(family):
    return f"/api/people/{family['person']}"


def add(client, base, name="Invented-pril", first=START, **more):
    return ok(client.post(f"{base}/medications", json={"name": name, "first": first, **more}))["id"]


def saved(client, base):
    return ok(client.get(f"{base}/results"))["medications"]


def about(home, family, language="en", today=None):
    with home.app.state.database.read() as session:
        knowledge = home.app.state.knowledge.knowledge(session)
        return texts.facts_of(session, session.get(Person, family["person"]), knowledge, language,
                              today)


def test_a_course_from_the_start_to_the_end(family, base):
    owner = family["owner"]
    one = add(owner, base, substance="  Invented  substance ")
    steps = f"{base}/medications/{one}/steps"
    ok(owner.post(steps, json=START | {"day": "2025-03-01", "amount": 5, "reason": "too little"}))
    # An amount of 0 is the end. A unit and a frequency mean nothing then.
    ok(owner.post(steps, json={"day": "2025-06-17", "precision": "month", "amount": 0,
                               "unit": "mg", "frequency": "daily", "reason": "cough"}))
    add(owner, base, "Another")
    other, found = saved(family["viewer"], base)
    assert other["name"] == "Another"  # what is still taken comes first
    assert (found["name"], found["substance"]) == ("Invented-pril", "Invented substance")
    assert [(step["day"], step["amount"], step["unit"]) for step in found["steps"]] == [
        ("2025-01-10", 2.5, "mg"), ("2025-03-01", 5, "mg"), ("2025-06-01", 0, None)]
    assert found["steps"][-1]["frequency"] is None


def test_steps_that_make_no_course_are_refused(family, base):
    owner = family["owner"]
    end = {"day": "2025-05-01", "amount": 0}
    refused(owner.post(f"{base}/medications", json={"name": "A", "first": end}), 409,
            "medication_not_taken")
    one = add(owner, base)
    steps = f"{base}/medications/{one}/steps"
    first = saved(owner, base)[0]["steps"][0]["id"]
    refused(owner.post(steps, json=START), 409, "medication_same_day")
    refused(owner.post(steps, json=end | {"day": "2024-05-01"}), 409, "medication_not_taken")
    refused(owner.delete(f"{steps}/{first}"), 409, "medication_last_step")
    last = ok(owner.post(steps, json=end))["id"]
    refused(owner.post(steps, json=end | {"day": "2025-06-01"}), 409, "medication_not_taken")
    refused(owner.delete(f"{steps}/{first}"), 409, "medication_not_taken")
    refused(owner.put(f"{steps}/{first}", json=START | {"day": "2025-07-01"}), 409,
            "medication_not_taken")
    ok(owner.post(steps, json=START | {"day": "2025-08-01"}))  # taken again
    refused(owner.delete(f"{base}/medications/{'0' * 16}/steps/{last}"), 404, "not_found")
    assert len(saved(owner, base)[0]["steps"]) == 3


def test_wrong_input(family, base):
    owner = family["owner"]
    for change, code in (
            ({"unit": None}, "unit_missing"), ({"amount": -1}, "invalid"),
            ({"unit": "spoons"}, "invalid"), ({"day": "2999-01-01"}, "invalid"),
            ({"day": "1970-01-01"}, "before_birth")):
        refused(owner.post(f"{base}/medications", json={"name": "A", "first": START | change}),
                422, code)
    refused(owner.post(f"{base}/medications", json={"name": " ", "first": START}), 422, "invalid")
    # Born in May 1974: "1974" is possible, although the first day of that year is not.
    add(owner, base, first={"day": "1974-08-01", "precision": "year"})


def test_nobody_overwrites_the_change_of_somebody_else(family, base):
    owner = family["owner"]
    one = add(owner, base)
    seen = saved(owner, base)[0]
    path, step = f"{base}/medications/{one}", seen["steps"][0]
    ok(family["editor"].put(f"{path}/steps/{step['id']}", json=START | {"amount": 4}))
    refused(owner.put(f"{path}/steps/{step['id']}", json=START | {"seen": step}), 409,
            "changed_meanwhile")
    step = saved(owner, base)[0]["steps"][0]
    ok(owner.put(f"{path}/steps/{step['id']}", json=START | {"seen": step}))
    ok(family["editor"].put(path, json={"name": "Other"}))
    refused(owner.put(path, json={"name": "Mine", "seen": seen}), 409, "changed_meanwhile")
    ok(owner.delete(path))
    assert saved(owner, base) == []


def test_the_model_learns_the_course_and_only_then_texts_are_outdated(home, family, base):
    owner = family["owner"]
    for day, value in (("2025-01-05", "5.0"), ("2025-02-05", "4.0"), ("2025-04-05", "3.9")):
        ok(owner.post(f"{base}/results", json={
            "marker_id": "potassium", "date": day, "value": value, "unit": "mmol/l"}))
    before = about(home, family).interpretation("potassium")
    assert "edication" not in before
    one = add(owner, base)
    ok(owner.post(f"{base}/medications/{one}/steps", json={
        "day": "2025-06-01", "precision": "month", "amount": 0, "reason": "cough"}))
    add(owner, base, "Long-known", {"day": "2019-01-01", "precision": "year", "amount": 0.5,
                                    "unit": "tablet", "frequency": "twice"})
    found = about(home, family)
    facts = found.interpretation("potassium")
    assert texts.basis(before) != texts.basis(facts)
    assert "- Long-known, taken now:\n  - from 2019: 0.5 tablets, twice a day" in facts
    assert ('- Invented-pril, not taken any more:\n  - from 2025-01-10: 2.5 mg, once a day. '
            'Reason: "high blood pressure"\n  - from June 2025: stopped. Reason: "cough"') in facts
    assert ("- Between 2025-01-05 and 2025-02-05: Invented-pril was started (2.5 mg, once a day), "
            "2025-01-10") in facts
    assert "- After the newest result (2025-04-05): Invented-pril was stopped, June 2025" in facts
    for kind, key in (("area", "kidneys"), ("overall", ""), ("holistic", "")):
        assert "Invented-pril, not taken any more" in found.about(kind, key)
    german = about(home, family, "de").interpretation("potassium")
    assert "from Juni 2025: stopped" in german and "0,5 Tabletten" in german
    # Time alone changes nothing.
    assert about(home, family, today=date(2030, 1, 1)).profile()[2:] == found.profile()[2:]


def test_no_order_is_claimed_if_it_is_not_known(home, family, base):
    for day in ("2025-03-10", "2025-03-20"):
        ok(family["owner"].post(f"{base}/results", json={
            "marker_id": "potassium", "date": day, "value": "4", "unit": "mmol/l"}))
    add(family["owner"], base, first=START | {"day": "2025-03-01", "precision": "month"})
    assert about(home, family).medication_around("potassium") == []


def test_an_end_and_a_new_start():
    def step(day, amount):
        return Step(0, date(2025, day, 1), "day", amount, "mg" if amount else None, None)

    one = Medication("a", "A", "", (step(1, 5), step(2, 0), step(3, 10), step(4, None)))
    assert [medication.happened(*change, "en") for change in medication.changes([one])] == [
        "A was started (5 mg)", "A was stopped", "A was started again (10 mg)",
        "A was changed from 10 mg to dose not known"]
    assert one.taken


@pytest.mark.parametrize(("text", "wrong"), [
    ("Du nimmst eine halbe Tablette.", False), ("You take half a tablet.", False),
    ("Du nimmst 0,5 Tabletten.", False), ("Nimm zwei Tabletten.", True),
    ("Take one tablet.", True)])
def test_only_the_dose_that_the_person_takes_may_be_named(text, wrong):
    given = "0,5 Tabletten, twice a day\n0.5 tablets, twice a day"
    assert bool(numbers.strange(text, given)) == wrong


def test_excel_has_the_course(family, base):
    owner = family["owner"]
    one = add(owner, base, "=Invented")
    ok(owner.post(f"{base}/medications/{one}/steps", json={
        "day": "2025-06-01", "precision": "month", "amount": 0}))
    content = owner.get(f"{base}/results.xlsx?language=de").content
    rows = list(load_workbook(io.BytesIO(content))["Medikamente"].values)
    assert rows[0][0] == "Medikament"
    assert rows[1][0] == "'=Invented" and rows[1][3:6] == (2.5, "mg", "einmal täglich")
    assert rows[2][2:4] == ("Juni 2025", "nicht mehr eingenommen")
