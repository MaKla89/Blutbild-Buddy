"""A photo or PDF with readings from home that was uploaded as a report."""

import json

import pytest
from conftest import ok, refused
from fake_model import copied
from test_copy import answer, one, picture

from blutbild_buddy import samples

DIARY = {"kind": "home", "readings": ["pressure"]}
BOTH = {"kind": "home", "readings": ["weight", "pressure", "weight"]}
OTHER = {"kind": "other", "readings": []}
REPORT = {"kind": "report", "readings": []}


@pytest.fixture
def place(family):
    ok(family["owner"].patch(f"/api/people/{family['person']}", json={
        "sex": "female", "birth_date": "1980-03-15"}))  # as in the invented reports
    return family["owner"], f"/api/people/{family['person']}/reports"


def upload(home, place, content=None, name="list.jpg"):
    owner, base = place
    report = ok(owner.post(f"{base}?name={name}", content=content or picture()))["id"]
    home.work()
    return f"{base}/{report}", ok(owner.get(f"{base}/{report}"))


def test_the_app_asks_instead_of_reading(home, place, model):
    owner, base = place
    model.kinds = [BOTH]
    path, found = upload(home, place)
    assert (found["state"], found["home"], found["entries"], found["task"]) == (
        "home", ["pressure", "weight"], 0, None)
    assert model.requests == []  # nothing was read
    refused(owner.post(f"{path}/import"), 409, "not_in_review")
    # The import gets the same file, and the report goes once everything is saved.
    assert owner.get(f"{path}/file").content == picture()
    assert ok(owner.post(f"{path}/home", json={"table": "weight"})) == {"left": ["pressure"]}
    assert ok(owner.get(base))[0]["home"] == ["pressure"]
    refused(owner.post(f"{path}/home", json={"table": "other"}), 422, "invalid")
    assert ok(owner.post(f"{path}/home", json={"table": "pressure"})) == {"left": []}
    assert ok(owner.get(base)) == [] and not list(home.folder.reports.iterdir())


def test_a_person_can_say_that_it_is_a_report(home, place, model):
    owner, _base = place
    model.kinds = [DIARY]
    path, _found = upload(home, place)
    ok(owner.post(f"{path}/read?as_report=true"))
    refused(owner.post(f"{path}/home", json={"table": "pressure"}), 409, "not_in_review")
    home.work()
    found = ok(owner.get(path))
    assert (found["state"], found["home"], model.looked) == ("review", [], 1)
    assert found["entries"] == 14
    refused(owner.post(f"{path}/home", json={"table": "pressure"}), 409, "not_in_review")
    # Also not asked when it is read once more.
    model.kinds = [DIARY]
    ok(owner.post(f"{path}/read"))
    home.work()
    assert (ok(owner.get(path))["state"], model.looked) == ("review", 1)


def test_values_by_hand_also_make_it_a_report(home, place, model):
    owner, _base = place
    model.kinds = [DIARY]
    path, _found = upload(home, place)
    ok(owner.post(f"{path}/by_hand"))
    found = ok(owner.get(path))
    assert (found["state"], found["home"], found["head"]["questions"]) == ("review", [], [])


def test_what_was_read_as_a_report_before_can_be_recognized_later(home, place, model):
    owner, _base = place
    path, found = upload(home, place)
    assert found["state"] == "review"
    model.kinds = [DIARY]
    ok(owner.post(f"{path}/read"))
    home.work()
    assert ok(owner.get(path))["state"] == "home"


def test_never_if_results_of_it_are_saved(home, place, model):
    owner, _base = place
    path, _found = upload(home, place, samples.pdf(samples.BLOOD), "blood.pdf")
    ok(owner.post(f"{path}/import"))
    model.kinds = [DIARY]
    ok(owner.post(f"{path}/read"))
    home.work()
    assert ok(owner.get(path))["state"] != "home" and model.kinds == [DIARY]


@pytest.mark.parametrize(("kinds", "state", "looked"), [
    ([REPORT, DIARY], "review", 1),  # a laboratory report is only looked at once
    ([OTHER, DIARY, DIARY], "home", 3),  # a cover page
    ([DIARY, REPORT], "review", 2),  # a real report behind the diary must not get lost
    ([OTHER, OTHER, OTHER, DIARY], "review", 3),
    ([{"kind": "home", "readings": []}] * 3, "review", 3),
    ([{"kind": "home", "readings": ["cholesterol"]}] * 3, "review", 3),
    (["Sorry, I cannot help with that."], "review", 1),
    ([{"kind": "diary", "readings": ["pressure"]}], "review", 1)])
def test_when_it_is_a_report(home, place, model, kinds, state, looked):
    model.kinds = list(kinds)
    model.otherwise = copied(samples.SHORT)
    _path, found = upload(home, place, samples.pdf(*[samples.SHORT] * 4), "scan.pdf")
    assert (found["state"], model.looked) == (state, looked)


def test_the_copy_knows_where_its_file_came_from(home, place, model):
    owner, base = place
    model.kinds = [DIARY]
    path, found = upload(home, place)
    row = one("5.3.2026", systolic="128", diastolic="82", pulse="64")
    model.answers = [answer(row), answer(row)]
    tables = base.replace("reports", "tables")
    task = ok(owner.post(f"{tables}/copy?table=pressure&report={found['id']}",
                         content=picture()))["task"]
    home.work()
    assert ok(owner.get(f"{tables}/copy/{task}"))["report"] == path.rsplit("/", 1)[1]
    assert "Alex" not in json.dumps(model.requests)


def test_others_may_only_look(home, family, place, model):
    model.kinds = [DIARY]
    path, _found = upload(home, place)
    assert ok(family["viewer"].get(path))["state"] == "home"
    refused(family["viewer"].post(f"{path}/home", json={"table": "pressure"}), 403, "not_allowed")
