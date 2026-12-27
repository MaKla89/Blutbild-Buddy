"""Unknown names: which mean the same, which are known after all, and are the ranges possible?"""

import json
import re

import pytest
from conftest import ok, refused
from fake_model import copied
from test_reports import get, questions, upload
from test_results import add, base, one, owner  # noqa: F401

from blutbild_buddy import samples, unknown

ANSWERS = {
    "Phantasin": {"en": "Fantasin", "de": "Phantasin", "area": "liver", "low": 10, "high": 35},
    "Fantasine": {"same": "Phantasin", "en": "Fantasin", "de": "Phantasin", "area": "liver"},
    "Zebrin IgG": {"en": "Zebrin IgG", "de": "Zebrin-IgG", "area": "immunity"},
    "Zebrin IgM": {"same": "Zebrin IgG", "en": "Zebrin IgM", "de": "Zebrin-IgM",
                   "area": "nowhere"},
}


def reply(body: dict) -> str:
    """Answers like a model that overlooks the difference between IgG and IgM."""
    lines = body["messages"][-1]["content"].split("ALL TESTS")[1].split("ANSWER FOR")
    names = {name: int(number) for number, name in re.findall(r"^(\d+): (.*?);", lines[0], re.M)}
    wanted = [int(one) for one in re.findall(r"\d+", lines[1])]
    tests = []
    for name, number in names.items():
        if number in wanted:
            answer = {"en": "", "de": "", "area": "other", "low": None, "high": None} | (
                ANSWERS.get(name, {}))
            same = names.get(answer.pop("same", None), 0)
            tests.append(answer | {"number": number, "same_as": same})
    return json.dumps({"tests": tests})


@pytest.fixture
def clever(model):
    model.otherwise = reply
    return model


def save(owner, base, name, value="20", unit="U/l", range_="", **more):  # noqa: F811
    return add(owner, base, None, value, unit, range_, name=name, **more)


def suggestions(owner, base, kind):  # noqa: F811
    return [found for found in ok(owner.get(f"{base}/check")) if found["kind"] == kind]


def ask(owner, base, home, path="/names/ask", **body):  # noqa: F811
    task = ok(owner.post(f"{base}{path}", json=body or None))["task"]
    home.work()
    found = next(one for one in ok(owner.get("/api/tasks"))["tasks"] if one["id"] == task)
    assert found["state"] == "done"
    return found["outcome"]


def test_names_that_mean_the_same_are_put_together(owner, base, home, clever):  # noqa: F811
    for day in ("2026-01-02", "2026-02-02"):
        save(owner, base, "Phantasin", range_="100 - 350", day=day)
    other = [save(owner, base, "Fantasine", day=day) for day in ("2026-03-02", "2026-04-02")]
    save(owner, base, "Zebrin IgG")
    save(owner, base, "Zebrin IgM")
    assert not suggestions(owner, base, "same_name")
    ask(owner, base, home)
    [found] = suggestions(owner, base, "same_name")  # and not IgG with IgM
    assert (found["results"], found["change"]) == (other, {"name": "Phantasin"})
    assert found["by_model"]
    ok(owner.post(f"{base}/check/accept", json={"key": found["key"]}))
    changed = one(owner, base, other[0])
    assert (changed["name"], changed["printed"]["name"]) == ("Phantasin", "Fantasine")
    names = {found["name"]: found for found in ok(owner.get(f"{base}/names"))["names"]}
    assert set(names) == {"Phantasin", "Zebrin IgG", "Zebrin IgM"}
    assert names["Phantasin"]["count"] == 4
    assert set(names["Phantasin"]["spellings"]) == {"Phantasin", "Fantasine"}
    answer = names["Phantasin"]["answer"]
    assert (answer["low"], answer["high"], answer["far"]) == (10, 35, True)
    assert names["Zebrin IgM"]["answer"]["area"] == "other"  # an invented area is not taken


def test_a_declined_suggestion_stays_away(owner, base, home, clever):  # noqa: F811
    save(owner, base, "Phantasin")
    save(owner, base, "Fantasine")
    ask(owner, base, home)
    key = suggestions(owner, base, "same_name")[0]["key"]
    ok(owner.post(f"{base}/check/dismiss", json={"key": key}))
    save(owner, base, "Phantasin", day="2026-01-02")
    ask(owner, base, home)
    assert [found["dismissed"] for found in suggestions(owner, base, "same_name")] == [True]


def test_the_model_recognizes_a_known_marker(owner, base, home, clever):  # noqa: F811
    clever.meanings = {"Kaliémie": "potassium", "Phantasin": "potassium"}
    results = [save(owner, base, "Kaliémie", "4,2", "mmol/l", day=day)
               for day in ("2026-01-02", "2026-02-02")]
    save(owner, base, "Phantasin", "20", "U/l")  # cannot be potassium, because of the unit
    ask(owner, base, home)
    [found] = suggestions(owner, base, "marker_known")
    assert (found["marker"], found["results"], found["by_model"]) == ("potassium", results, True)
    ok(owner.post(f"{base}/check/accept", json={"key": found["key"]}))
    assert {one(owner, base, each)["marker_id"] for each in results} == {"potassium"}
    # Each result can be undone, as after any other change.
    change = ok(owner.get(f"{base}/changes"))[0]
    ok(owner.post(f"{base}/changes/{change['id']}/undo"))
    assert suggestions(owner, base, "marker_known")


def test_the_model_sees_no_person_and_no_date(owner, base, home, clever):  # noqa: F811
    save(owner, base, "Phantasin", range_="100 - 350", note="Invented note")
    ask(owner, base, home)
    sent = json.dumps(clever.requests) + "".join(clever.asked)
    assert "Phantasin" in sent
    for secret in ("Alex Sample", "2026-11-02", "02.11.2026", "Invented note"):
        assert secret not in sent


def test_a_new_marker_and_its_results(owner, base, admin):  # noqa: F811
    first = save(owner, base, "Phantasin", range_="10 - 35")
    second = save(owner, base, "phantasin ", "50", day="2026-03-02")
    ok(admin.put("/api/admin/knowledge/markers/own_phantasin", json={"content": {
        "id": "own_phantasin", "name": {"de": "Phantasin", "en": "Phantasin"}, "area": "liver",
        "unit": "U/l", "units": ["U/l"],
        "ranges": [{"low": 10, "high": 35, "unit": "U/l", "review": {"source": "Invented"}}]}}))
    key = ok(owner.get(f"{base}/names"))["names"][0]["key"]
    refused(owner.post(f"{base}/names/assign", json={"key": key, "marker_id": "nothing"}), 422,
            "invalid")
    assert ok(owner.post(f"{base}/names/assign", json={
        "key": key, "marker_id": "own_phantasin"})) == {"count": 2}
    assert one(owner, base, first)["range"]["source"] == "printed"
    judged = one(owner, base, second)
    assert (judged["status"], judged["range"]["checked"]) == ("above", False)
    assert ok(owner.get(f"{base}/names"))["names"] == []
    refused(owner.post(f"{base}/names/ask"), 409, "names_known")


def test_a_printed_range_that_cannot_be_right(owner, base):  # noqa: F811
    add(owner, base, "potassium", "4,2", "mmol/l", "35 - 51")
    add(owner, base, "sodium", "140", "mmol/l", "135 - 147")
    [found] = suggestions(owner, base, "range_far")
    assert found["marker"] == "potassium" and found["change"] == {}
    assert found["range"][1] < 6
    ok(owner.post(f"{base}/check/dismiss", json={"key": found["key"]}))
    add(owner, base, "potassium", "4,3", "mmol/l", "35 - 51", day="2026-11-20")
    assert suggestions(owner, base, "range_far")[0]["dismissed"]  # the same range again


def test_while_typing(owner, base, home, clever):  # noqa: F811
    def look(**body):
        return ok(owner.post(f"{base}/names/look", json=body))

    assert look(name="Ferritin")["marker"] == "ferritin"
    assert look(name="Phantasin") == {"marker": None, "same": None, "usual": None, "far": False}
    save(owner, base, "Phantasin-Antigen")
    assert look(name="phantasin antigen")["same"] == "Phantasin-Antigen"
    assert look(name="Phantasine-Antigen", value="3", unit="U/l")["same"] == "Phantasin-Antigen"
    assert look(name="Phantasine-Antigen", value="3", unit="mg/l")["same"] is None
    found = look(marker_id="potassium", value="4,2", unit="mmol/l", range="35-51")
    assert found["far"] and found["usual"]["unit"] == "mmol/l"
    assert not look(marker_id="potassium", value="4,2", unit="mmol/l", range="3,5-5,1")["far"]
    outcome = ask(owner, base, home, "/names/look/ask", name="Phantasin", value="20", unit="U/l",
                  range="100-350")
    [answer] = outcome["names"]
    assert (answer["high"], answer["far"], outcome["all"]) == (35, True, False)
    assert ok(owner.get(f"{base}/names"))["asked_at"] is None  # only about the one typed in


def test_without_a_language_model(owner, base):  # noqa: F811
    save(owner, base, "Phantasin")
    refused(owner.post(f"{base}/names/ask"), 409, "not_configured")
    refused(owner.post(f"{base}/names/look/ask", json={"name": "Zebrin"}), 409, "not_configured")


def test_a_name_is_only_asked_about_once(owner, base, home, model):  # noqa: F811
    def sample(day):
        return samples.Sample("Invented", "Alex Sample", "14.05.1974", day, day, "Labor", [
            ("Phantasin", ["20"], "10 - 35", "U/l")])

    first = upload(owner, base, sample("02.01.2026"))
    model.otherwise = copied(sample("02.01.2026"))
    home.work()
    found = get(owner, base, first)
    assert questions(found)["Phantasin"] == ["marker_unknown"]
    entry = found["items"][0]
    path = f"{base}/reports/{first}"
    ok(owner.put(path, json={"date": "2026-01-02", "date_source": "sample", "lab": "",
                             "confirmed": True}))
    ok(owner.put(f"{path}/entries/{entry['id']}", json={
        "decision": "use", "value": entry["content"] | {"name": "Phantasin total"}}))
    ok(owner.post(f"{path}/import"))
    model.otherwise = copied(sample("02.02.2026"))
    second = upload(owner, base, sample("02.02.2026"))
    asked = len(model.asked)
    home.work()
    found = get(owner, base, second)
    assert questions(found).get("Phantasin", []) == [] and len(model.asked) == asked
    assert found["items"][0]["content"]["name"] == "Phantasin total"


def test_a_name_that_was_typed_in_is_known_too(owner, base, home, model):  # noqa: F811
    ok(owner.post(f"{base}/results", json={
        "marker_id": None, "name": "Phantasin", "value": "20", "unit": "U/l", "range": "",
        "date": "2026-01-02"}))
    sample = samples.Sample("Invented", "Alex Sample", "14.05.1974", "02.02.2026", "02.02.2026",
                            "Labor", [("PHANTASIN", ["22"], "10 - 35", "U/l")])
    model.otherwise = copied(sample)
    report = upload(owner, base, sample)
    home.work()
    found = get(owner, base, report)
    assert found["items"][0]["questions"] == []
    assert found["items"][0]["content"]["name"] == "Phantasin"


def test_protein_in_words_is_not_the_blood(owner, base, home, model):  # noqa: F811
    """The heading "urine" was overlooked. The amount in the blood is always a number."""
    def sample(day, value="negativ", value_range="negativ", unit=""):
        return samples.Sample("Invented", "Alex Sample", "14.05.1974", day, day, "Labor", [
            ("Eiweiß", [value], value_range, unit)])

    def read(one):
        model.otherwise = copied(one)
        report = upload(owner, base, one)
        home.work()
        [entry] = get(owner, base, report)["items"]
        return report, entry, [one["code"] for one in entry["questions"]]

    # An earlier choice of the blood for this name must not hide the question.
    ok(owner.post(f"{base}/results", json={
        "marker_id": "total_protein", "name": "Eiweiß", "value": "7,2", "unit": "g/dl",
        "range": "", "date": "2026-01-01"}))
    report, entry, asked = read(sample("02.01.2026"))
    assert (entry["content"]["marker_id"], asked) == ("urine_protein", ["marker_unclear"])
    path = f"{base}/reports/{report}"
    ok(owner.put(path, json={"date": "2026-01-02", "date_source": "sample", "lab": "",
                             "confirmed": True}))
    value = {name: entry["content"][name] for name in (
        "marker_id", "name", "value", "unit", "range", "note")}
    ok(owner.put(f"{path}/entries/{entry['id']}", json={"decision": "use", "value": value}))
    ok(owner.post(f"{path}/import"))
    _report, entry, asked = read(sample("02.02.2026"))
    assert (entry["content"]["marker_id"], asked) == ("urine_protein", [])  # once is enough
    _report, entry, asked = read(sample("02.03.2026", "7,1", "6,4 - 8,3", "g/dl"))
    assert (entry["content"]["marker_id"], asked) == ("total_protein", [])


def test_ranges_that_are_far_apart():
    assert not unknown.is_far(10, 35, 8, 40)
    assert unknown.is_far(100, 350, 10, 35)  # not one value in common
    assert unknown.is_far(None, 9, None, 34) and not unknown.is_far(None, 20, None, 34)
    assert unknown.is_far(40, None, 400, None) and not unknown.is_far(None, None, 1, 2)
