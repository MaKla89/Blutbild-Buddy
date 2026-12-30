"""Glucose from the laboratory is either fasting or not. Nobody guesses which one it is."""

import dataclasses

import pytest
from conftest import ok, refused
from fake_model import copied
from sqlalchemy import select
from test_reports import get, questions, upload
from test_results import add, one

from blutbild_buddy import samples
from blutbild_buddy.knowledge import names
from blutbild_buddy.models import Entry, Report, Result, Setting

NOT_FASTING = "Glukose (nicht nüchtern)"


@pytest.fixture
def owner(family):
    ok(family["owner"].patch(f"/api/people/{family['person']}", json={
        "sex": "female", "birth_date": "1980-03-15"}))
    return family["owner"]


@pytest.fixture
def base(family):
    return f"/api/people/{family['person']}"


def page(name="Glukose", value="118", day="02.05.2024"):
    return dataclasses.replace(samples.SHORT, taken=day, rows=[
        (name, [value], "70 - 99", "mg/dl"), ("Kalium", ["4,1"], "3,5 - 5,1", "mmol/l")])


def read(home, model, owner, base, printed="Glukose", *more, name="blood.pdf"):
    one = dataclasses.replace(page(printed, *more), laboratory=name)
    model.otherwise = copied(one)
    report = upload(owner, base, one, name=name)
    home.work()
    return report


def glucose(found):
    return next(one for one in found["items"] if one["printed"]["name"] != "Kalium")


def answer(client, base, report, marker, name, **more):
    entry = glucose(get(client, base, report))
    return client.put(f"{base}/reports/{report}/entries/{entry['id']}", json={
        "decision": "use", "value": entry["content"] | {"marker_id": marker, "name": name}} | more)


def saved(client, base):
    return [one for one in ok(client.get(f"{base}/results"))["results"]
            if (one["marker_id"] or "").startswith("glucose")]


def check(client, base):
    return [one for one in ok(client.get(f"{base}/check")) if one["kind"] == "fasting"]


@pytest.mark.parametrize(("name", "fasting"), [
    ("Glukose", None), ("GLU", None), ("Glukose i.P.", None), ("Glycémie", None),
    ("Glukose (nüchtern)", True), ("Nuechternblutzucker", True), ("Glucose, fasting", True),
    ("Glycémie à jeun", True), ("Glucosa en ayunas", True), ("Глюкоза натощак", True),
    ("Glukose (nicht nüchtern)", False), ("Glucose (not fasting)", False),
    ("Non-fasting glucose", False), ("Gelegenheitsblutzucker", False),
    ("Glycémie non à jeun", False), ("Glukose postprandial", False), ("Random glucose", False),
    ("Glukose (nicht nüchtern oder ohne Angabe)", None),
    ("Glucose (not fasting or not stated)", None), ("Glukose nüchtern/nicht nüchtern", None)])
def test_what_a_name_says(name, fasting):
    assert names.says_fasting(name) is fasting


def test_the_review_asks_and_nothing_is_saved_without_an_answer(owner, base, home, model):
    report = read(home, model, owner, base)
    found = get(owner, base, report)
    assert questions(found) == {"Glukose": ["fasting"]} and found["suggestions"] == 0
    refused(owner.post(f"{base}/reports/{report}/import"), 409, "questions_open")
    entry = glucose(found)
    refused(owner.put(f"{base}/reports/{report}/entries/{entry['id']}", json={
        "decision": "use"}), 422, "fasting_missing")
    ok(owner.post(f"{base}/reports/{report}/suggestions"))
    assert get(owner, base, report)["open"] == 1
    ok(answer(owner, base, report, "glucose_fasting", "Glukose, nüchtern"))
    ok(owner.post(f"{base}/reports/{report}/import"))
    [value] = saved(owner, base)
    assert (value["marker_id"], value["status"], value["range"]["source"]) == (
        "glucose_fasting", "above", "printed")
    assert not check(owner, base)


def test_not_fasting_has_no_range_and_no_urgency_below_the_limit(owner, base, home, model):
    report = read(home, model, owner, base, "Glukose", "250")
    ok(answer(owner, base, report, "glucose", NOT_FASTING))
    ok(owner.post(f"{base}/reports/{report}/import"))
    [value] = saved(owner, base)
    assert (value["status"], value["reason"], value["range"], value["notable"]) == (
        "unknown", "not_fasting", None, False)
    assert not value["fasting_open"] and not check(owner, base)
    assert "range_missing" not in {one["kind"] for one in ok(owner.get(f"{base}/check"))}
    high = one(owner, base, add(owner, base, "glucose", "400", "mg/dl", "70-99"))
    assert (high["status"], high["act_soon"]) == ("above", True)
    ok(owner.put(f"{base}/ranges/glucose", json={"range": "< 180", "unit": "mg/dl"}))
    assert saved(owner, base)[0]["status"] == "above"  # a personal range still counts


@pytest.mark.parametrize(("name", "marker"), [
    ("Glukose nüchtern", "glucose_fasting"), ("NBZ", "glucose_fasting"),
    ("Glukose (nicht nüchtern)", "glucose"), ("Gelegenheitsblutzucker", "glucose")])
def test_no_question_if_the_report_says_it(owner, base, home, model, name, marker):
    report = read(home, model, owner, base, name)
    found = get(owner, base, report)
    assert not questions(found) and glucose(found)["content"]["marker_id"] == marker


def test_an_answer_that_is_taken_back_is_a_question_again(owner, base, home, model):
    report = read(home, model, owner, base)
    ok(answer(owner, base, report, "glucose_fasting", "Glukose, nüchtern"))
    entry = glucose(get(owner, base, report))
    ok(owner.put(f"{base}/reports/{report}/entries/{entry['id']}", json={"decision": None}))
    entry = glucose(get(owner, base, report))
    assert (entry["content"]["marker_id"], entry["content"]["name"]) == ("glucose", "Glukose")
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2024-05-03", "confirmed": True}))
    assert questions(get(owner, base, report)) == {"Glukose": ["fasting"]}


def test_the_answer_goes_for_one_blood_sample_only(owner, base, home, model):
    """Also if the name itself had to be explained, which is asked only once."""
    model.meanings = {"Zuckerwert": "glucose"}
    first = read(home, model, owner, base, "Zuckerwert")
    second = read(home, model, owner, base, "Zuckerwert", "131", "03.06.2024", name="second.pdf")
    assert questions(get(owner, base, first))["Zuckerwert"] == ["marker_meant", "fasting"]
    ok(answer(owner, base, first, "glucose_fasting", "Glukose, nüchtern"))
    assert questions(get(owner, base, second)) == {"Zuckerwert": ["fasting"]}
    ok(owner.post(f"{base}/reports/{first}/import"))
    third = read(home, model, owner, base, "Zuckerwert", "95", "04.07.2024", name="third.pdf")
    found = get(owner, base, third)
    assert questions(found) == {"Zuckerwert": ["fasting"]}
    assert glucose(found)["content"]["marker_id"] == "glucose"


def test_the_ai_review_leaves_it_to_a_person(owner, base, home, model):
    report = read(home, model, owner, base)
    ok(owner.post(f"{base}/reports/{report}/ai_review"))
    home.work()
    assert questions(get(owner, base, report)) == {"Glukose": ["fasting"]}
    assert not saved(owner, base)


def test_a_copy_of_an_answered_value_is_not_asked_about(owner, base, home, model):
    first = read(home, model, owner, base)
    ok(answer(owner, base, first, "glucose_fasting", "Glukose, nüchtern"))
    ok(owner.post(f"{base}/reports/{first}/import"))
    second = read(home, model, owner, base, name="copy.pdf")
    found = get(owner, base, second)
    assert found["open"] == 0 and glucose(found)["decision"] == "skip"
    ok(owner.post(f"{base}/reports/{second}/import"))
    ok(owner.delete(f"{base}/reports/{first}"))
    [value] = saved(owner, base)  # the copy counts now, with the answer
    assert (value["marker_id"], value["report_id"]) == ("glucose_fasting", second)


def old_value(home, owner, base, value="118"):
    """As version 2.8 saved it, without asking."""
    result = add(owner, base, "glucose", value, "mg/dl", "70-99")
    with home.app.state.database.write() as db:
        row = db.get(Result, result)
        row.name, row.printed = "Glukose", row.printed | {"name": "Glukose"}
        db.commit()
    return result


def test_values_from_before_are_asked_about_and_never_guessed(home, owner, base):
    first, second = old_value(home, owner, base), old_value(home, owner, base, "131")
    assert {(one["reason"], one["fasting_open"]) for one in saved(owner, base)} == {
        ("fasting_open", True)}
    keys = {one["results"][0]: one["key"] for one in check(owner, base)}
    ok(owner.post(f"{base}/check/accept", json={"key": keys[first]}))
    ok(owner.post(f"{base}/check/accept", json={"key": keys[second], "other": True}))
    assert not check(owner, base)
    fasting, other = one(owner, base, first), one(owner, base, second)
    assert (fasting["marker_id"], fasting["status"]) == ("glucose_fasting", "above")
    assert (other["marker_id"], other["reason"]) == ("glucose", "not_fasting")
    ok(owner.post(f"{base}/changes/{ok(owner.get(f'{base}/changes'))[0]['id']}/undo"))
    assert [one["results"] for one in check(owner, base)] == [[second]]


def test_an_open_report_from_before_is_asked_about_at_the_first_start(home, owner, base, model):
    from blutbild_buddy import review

    report = read(home, model, owner, base)
    with home.app.state.database.write() as db:
        for entry in db.scalars(select(Entry).join(Report, Report.id == Entry.report_id)):
            entry.questions = []
        db.merge(Setting(key=review.RULES, value={"number": 2}))
        db.commit()
        review.use_new_rules(db, home.app.state.knowledge.knowledge(db))
        db.commit()
    assert questions(get(owner, base, report)) == {"Glukose": ["fasting"]}
