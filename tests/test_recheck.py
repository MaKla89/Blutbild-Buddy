"""Saved values are compared with their reports again. Only a person changes them."""

import pytest
from conftest import ok, refused
from fake_model import copied
from sqlalchemy import select
from test_reports import LARGE, changed, get, two_samples, upload

from blutbild_buddy import samples
from blutbild_buddy.models import Check, Entry, Report, Result, Task
from blutbild_buddy.settings import load_model, save_model


@pytest.fixture
def owner(family):
    ok(family["owner"].patch(f"/api/people/{family['person']}", json={
        "sex": "female", "birth_date": "1980-03-15"}))
    return family["owner"]


@pytest.fixture
def base(family):
    return f"/api/people/{family['person']}"


@pytest.fixture
def scan(monkeypatch):
    """No text at all, or none that says anything: what a scanner guessed is not used."""
    monkeypatch.setattr("blutbild_buddy.pages._is_scan", lambda _page: True)


def saved(client, base):
    return {one["marker_id"] or one["name"]: one
            for one in ok(client.get(f"{base}/results"))["results"] if one["used"]}


def look(client, base):
    return ok(client.get(f"{base}/recheck"))


def imported(owner, base, home, model, page=samples.BLOOD, read=None):
    """Read, perhaps with mistakes that nobody noticed, and saved."""
    model.otherwise = read or copied(page)
    report = upload(owner, base, page)
    home.work()
    for one in get(owner, base, report)["items"]:
        if one["questions"] and one["decision"] is None:
            ok(owner.put(f"{base}/reports/{report}/entries/{one['id']}",
                         json={"decision": "use"}))
    ok(owner.post(f"{base}/reports/{report}/import"))
    model.otherwise = copied(page)
    model.requests.clear()
    return report


def check(owner, base, home, **body):
    count = ok(owner.post(f"{base}/recheck", json=body))["count"]
    home.work()
    return count


def answer(client, base, item, action, **more):
    return client.post(f"{base}/recheck/answer", json={
        "report_id": item["report_id"], "key": item["key"], "action": action} | more)


def misread(page=samples.BLOOD, without=(), **values):
    read = copied(page)
    read["rows"] = [one for one in read["rows"] if one["name"] not in without]
    for one in read["rows"]:
        if one["name"] in values:
            one["values"][0]["text"] = values[one["name"]]
    return read


@pytest.mark.usefixtures("scan")
def test_a_scan_is_read_again_and_a_mistake_is_found(owner, base, home, model):
    report = imported(owner, base, home, model, read=misread(Kalium="4,8"))
    assert look(owner, base) | {"items": []} == {
        "task": None, "reports": 1, "due": 1, "unread": [], "last": None, "values": 0,
        "in_review": 0, "without_report": 0, "items": []}
    assert check(owner, base, home) == 1
    assert len(model.requests) == 1 and len(model.checked) == 1  # the page, and one row
    found = look(owner, base)
    [item] = found["items"]
    assert (item["kind"], item["name"], item["page"], item["report_id"], item["sure"]) == (
        "differs", "Kalium", 1, report, True)
    assert (item["saved"]["value"], item["read"]["value"]) == ("4,8", "4,3")
    assert (found["due"], found["values"]) == (0, 14)
    assert saved(owner, base)["potassium"]["value"] == 4.8  # nothing changes by itself
    ok(answer(owner, base, item, "accept"))
    assert saved(owner, base)["potassium"]["value"] == 4.3
    assert look(owner, base)["items"] == []
    refused(answer(owner, base, item, "accept"), 404, "not_found")
    # As every other change, it can be undone.
    ok(owner.post(f"{base}/changes/{ok(owner.get(f'{base}/changes'))[0]['id']}/undo"))
    assert saved(owner, base)["potassium"]["value"] == 4.8


@pytest.mark.usefixtures("scan")
def test_the_model_does_not_learn_what_is_saved(owner, base, home, model):
    imported(owner, base, home, model, read=misread(Kalium="4,8"))
    check(owner, base, home)
    asked = "".join(model.checked) + "".join(
        part.get("text", "") for body in model.requests
        for part in body["messages"][1]["content"])
    assert "Kalium" in asked and not any(one in asked for one in ("4,8", "4,3", "Alex"))


@pytest.mark.usefixtures("scan")
def test_a_slip_of_the_new_reading_is_no_question(owner, base, home, model):
    imported(owner, base, home, model)
    model.otherwise = misread(Kalium="4,8", without=["CRP"])
    model.truth = copied(samples.BLOOD)
    check(owner, base, home)
    assert len(model.checked) == 2 and look(owner, base)["items"] == []


@pytest.mark.usefixtures("scan")
def test_three_different_readings_are_not_certain(owner, base, home, model):
    imported(owner, base, home, model, read=misread(Kalium="4,8"))
    model.truth = misread(Kalium="4,6")
    check(owner, base, home)
    [item] = look(owner, base)["items"]
    assert not item["sure"]
    assert [item[one]["value"] for one in ("saved", "read", "other")] == ["4,8", "4,3", "4,6"]
    # The saved one is right. The same difference is not asked about again.
    ok(answer(owner, base, item, "keep"))
    assert look(owner, base)["items"] == []
    assert check(owner, base, home) == 0 and check(owner, base, home, all=True) == 1
    assert look(owner, base)["items"] == [] and look(owner, base)["due"] == 0


@pytest.mark.usefixtures("scan")
def test_a_value_that_was_missed(owner, base, home, model):
    report = imported(owner, base, home, model, read=misread(without=["Kalium"]))
    assert "potassium" not in saved(owner, base)
    check(owner, base, home)
    [item] = look(owner, base)["items"]
    assert (item["kind"], item["sure"], item["read"]["value"]) == ("missed", True, "4,3")
    ok(answer(owner, base, item, "accept"))
    one = saved(owner, base)["potassium"]
    assert (one["value"], one["date"], one["report_id"], one["ai"]) == (
        4.3, "2024-05-02", report, False)
    assert check(owner, base, home, all=True) == 1
    assert look(owner, base)["items"] == [] and look(owner, base)["values"] == 14


@pytest.mark.usefixtures("scan")
def test_a_missed_value_can_be_corrected_first(owner, base, home, model):
    imported(owner, base, home, model, read=misread(without=["Kalium"]))
    model.otherwise = misread(Kalium="9,3")
    check(owner, base, home)
    [item] = look(owner, base)["items"]
    typed = item["content"] | {"value": "43"}
    refused(answer(owner, base, item, "accept", value=typed), 409, "please_confirm")
    ok(answer(owner, base, item, "accept", value=typed | {"value": "4,3"}))
    assert saved(owner, base)["potassium"]["value"] == 4.3


@pytest.mark.usefixtures("scan")
def test_what_was_left_out_does_not_come_back(owner, base, home, model):
    model.otherwise = copied(samples.BLOOD)
    report = upload(owner, base)
    home.work()
    entry = next(one for one in get(owner, base, report)["items"]
                 if one["printed"].get("name") == "Kalium")
    ok(owner.put(f"{base}/reports/{report}/entries/{entry['id']}", json={"decision": "skip"}))
    ok(owner.post(f"{base}/reports/{report}/import"))
    ok(owner.put(f"{base}/results/{saved(owner, base)['crp']['id']}/used", json={"used": False}))
    check(owner, base, home)
    assert look(owner, base)["items"] == [] and look(owner, base)["values"] == 12


@pytest.mark.usefixtures("scan")
def test_a_value_that_is_not_on_the_page(owner, base, home, model):
    read = copied(samples.BLOOD)
    read["rows"].append(read["rows"][0] | {
        "name": "Calcium", "unit": "mmol/l", "range": "2,1 - 2,6",
        "values": [{"column": 1, "text": "2,3"}]})
    imported(owner, base, home, model, read=read)
    check(owner, base, home)
    [item] = look(owner, base)["items"]
    assert (item["kind"], item["name"], item["read"]) == ("not_found", "Calcium", None)
    refused(answer(owner, base, item, "accept"), 409, "nothing_to_change")
    ok(owner.put(f"{base}/results/{item['results'][0]}/used", json={"used": False}))
    assert look(owner, base)["items"] == []


@pytest.mark.usefixtures("scan")
def test_a_column_that_was_copied_twice(owner, base, home, model):
    """The old mistake: one of two samples was written down for both."""
    imported(owner, base, home, model, LARGE, two_samples(same=False))
    with home.app.state.database.write() as db:
        for one in db.scalars(select(Result).where(Result.marker_id == "potassium")):
            one.value, one.printed = 4.0, one.printed | {"value": "4,0"}
        db.commit()
    model.otherwise = two_samples(same=False)
    check(owner, base, home)
    [item] = look(owner, base)["items"]
    assert (item["kind"], item["column"], item["read"]["value"]) == (
        "differs", "09.06.2026 14:30", "4,4")


@pytest.mark.usefixtures("scan")
def test_the_wrong_day_is_one_question(owner, base, home, model):
    imported(owner, base, home, model, read=copied(samples.BLOOD, sample_date="02.05.2021"))
    check(owner, base, home)
    [item] = look(owner, base)["items"]
    assert (item["kind"], item["was"], item["day"], len(item["results"])) == (
        "day", "2021-05-02", "2024-05-02", 14)
    ok(answer(owner, base, item, "accept"))
    assert {one["date"] for one in saved(owner, base).values()} == {"2024-05-02"}
    check(owner, base, home, all=True)
    assert look(owner, base)["items"] == []


@pytest.mark.usefixtures("scan")
def test_a_corrected_value_and_other_ways_to_write_it(owner, base, home, model):
    imported(owner, base, home, model, read=misread(Kalium="4,8"))
    one = saved(owner, base)["potassium"]
    ok(owner.put(f"{base}/results/{one['id']}", json={
        "marker_id": "potassium", "date": one["date"], "value": "4.30", "unit": "mmol/L",
        "range": "3.5-5.1", "confirmed": True}))
    check(owner, base, home)
    assert look(owner, base)["items"] == [] and not model.checked


def test_the_text_of_a_pdf_needs_no_model(owner, base, home, model):
    imported(owner, base, home, model)
    ok(owner.put(f"{base}/results/{saved(owner, base)['crp']['id']}/confirm"))
    check(owner, base, home)
    found = look(owner, base)
    assert not model.requests and not model.checked
    assert (found["values"], found["due"], found["items"]) == (14, 0, [])


def test_the_text_of_a_pdf_shows_what_is_wrong(owner, base, home, model):
    imported(owner, base, home, model, read=misread(without=["Kalium"]))
    one = saved(owner, base)["sodium"]
    with home.app.state.database.write() as db:
        row = db.get(Result, one["id"])
        row.value, row.printed = 193, row.printed | {"value": "193"}
        db.commit()
    check(owner, base, home)
    items = {one["name"]: one for one in look(owner, base)["items"]}
    assert len(model.requests) == 1 and not model.checked  # the text settles both
    assert (items["Kalium"]["kind"], items["Kalium"]["sure"]) == ("missed", True)
    assert (items["Natrium"]["kind"], items["Natrium"]["read"]["value"]) == ("differs", "139")


@pytest.mark.usefixtures("scan")
def test_the_ai_mark_stays_until_a_person_answers(owner, base, home, model):
    imported(owner, base, home, model, read=misread(Kalium="4,8"))
    with home.app.state.database.write() as db:
        for one in db.scalars(select(Result)):
            one.ai = True
        db.commit()
    check(owner, base, home)
    assert all(one["ai"] for one in saved(owner, base).values())
    ok(answer(owner, base, look(owner, base)["items"][0], "keep"))
    assert [one for one, each in saved(owner, base).items() if not each["ai"]] == ["potassium"]


@pytest.mark.usefixtures("scan")
def test_stop_and_go_on_with_the_next_page(owner, base, home, model):
    second = changed(samples.BLOOD, Kalium=(["4,5"], "3,5 - 5,1", "mmol/l"))
    model.answers = [copied(samples.BLOOD), copied(second, sample_date="02.06.2024")]
    report = upload(owner, base, samples.BLOOD, second)
    home.work()
    ok(owner.post(f"{base}/reports/{report}/import"))
    model.requests.clear()

    def stop(_body):
        with home.app.state.database.write() as db:
            db.scalar(select(Task).where(Task.kind == "recheck")).stop = True
            db.commit()
        return copied(samples.BLOOD)

    model.answers = [stop]
    assert check(owner, base, home) == 1
    assert look(owner, base)["due"] == 1 and len(model.requests) == 1
    model.otherwise = copied(second, sample_date="02.06.2024")
    assert check(owner, base, home) == 1
    assert len(model.requests) == 2  # the first page was not read again
    found = look(owner, base)
    assert (found["due"], found["values"], found["items"]) == (0, 28, [])
    with home.app.state.database.read() as db:
        assert db.scalar(select(Check)).work == {}


@pytest.mark.usefixtures("scan")
def test_another_model_begins_again(owner, base, home, model):
    imported(owner, base, home, model)
    check(owner, base, home)
    with home.app.state.database.write() as db:
        row = db.scalar(select(Check))
        row.at, row.work = None, {
            "reading": 1, "rules": 1, "model": "sample-model", "answers": {},
            "pages": {"1": misread(Kalium="9,9")}}
        settings = load_model(db)
        save_model(db, home.folder, settings.__class__(url=model.url, model="second-model"))
        db.commit()
    check(owner, base, home)
    assert look(owner, base)["items"] == []
    assert model.requests[-1]["model"] == "second-model"


@pytest.mark.usefixtures("scan")
def test_a_page_that_cannot_be_read_does_not_end_the_check(owner, base, home, model):
    bad = imported(owner, base, home, model)
    other = changed(samples.BLOOD, Kalium=(["4,5"], "3,5 - 5,1", "mmol/l"))
    good = imported(owner, base, home, model, other, copied(other, sample_date="02.06.2023"))
    model.answers = ["nonsense"] * 3
    model.otherwise = copied(other, sample_date="02.06.2023")
    assert check(owner, base, home) == 2
    found = look(owner, base)
    assert (found["unread"], found["due"], found["values"]) == ([bad], 1, 14) and good != bad
    with home.app.state.database.read() as db:
        task = db.scalar(select(Task).where(Task.kind == "recheck"))
        assert task.state == "done" and task.outcome == {
            "reports": 2, "values": 14, "found": 0, "failed": [bad]}
    model.otherwise = copied(samples.BLOOD)
    assert check(owner, base, home) == 1
    assert (look(owner, base)["unread"], look(owner, base)["due"]) == ([], 0)


@pytest.mark.usefixtures("scan")
def test_a_report_that_is_reviewed_again_waits(owner, base, home, model):
    report = imported(owner, base, home, model, read=misread(Kalium="4,8"))
    ok(owner.post(f"{base}/results", json={
        "marker_id": "potassium", "date": "2023-01-01", "value": "4", "unit": "mmol/l"}))
    check(owner, base, home)
    ok(owner.post(f"{base}/recheck", json={"all": True}))
    refused(owner.post(f"{base}/recheck", json={}), 409, "already_running")
    ok(owner.post(f"{base}/reports/{report}/by_hand"))
    home.work()
    found = look(owner, base)
    assert (found["reports"], found["in_review"], found["without_report"], found["items"]) == (
        0, 1, 1, [])
    ok(owner.delete(f"{base}/reports/{report}"))
    with home.app.state.database.read() as db:
        assert db.scalar(select(Check)) is None and db.scalar(select(Report)) is None


@pytest.mark.usefixtures("scan")
def test_only_editors_start_and_answer(owner, base, home, model, family):
    imported(owner, base, home, model, read=misread(Kalium="4,8"))
    check(owner, base, home)
    [item] = look(family["viewer"], base)["items"]
    refused(family["viewer"].post(f"{base}/recheck", json={}), 403, "not_allowed")
    refused(answer(family["viewer"], base, item, "keep"), 403, "not_allowed")
    refused(family["stranger"].get(f"{base}/recheck"), 404, "not_found")
    ok(answer(family["editor"], base, item, "accept"))


@pytest.mark.usefixtures("scan")
def test_lines_from_older_versions(owner, base, home, model):
    """They do not say which sample they belong to, or are not there any more."""
    imported(owner, base, home, model, read=misread(Kalium="4,8"))
    with home.app.state.database.write() as db:
        for number, one in enumerate(db.scalars(select(Entry).order_by(Entry.position))):
            if number % 2:
                db.delete(one)
            else:
                one.printed = {name: one.printed[name] for name in (
                    "name", "value", "unit", "range", "column")}
        db.commit()
    check(owner, base, home)
    assert [(one["kind"], one["name"]) for one in look(owner, base)["items"]] == [
        ("differs", "Kalium")]
