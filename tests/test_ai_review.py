"""The language model answers questions of the review. What it says counts, but stays marked."""

import dataclasses

import pytest
from conftest import ok, refused
from fake_model import copied
from sqlalchemy import select
from test_reports import FACTOR, LARGE, changed, get, questions, two_samples, upload

from blutbild_buddy import samples
from blutbild_buddy.models import Entry, Result


@pytest.fixture
def owner(family):
    ok(family["owner"].patch(f"/api/people/{family['person']}", json={
        "sex": "female", "birth_date": "1980-03-15"}))
    return family["owner"]


@pytest.fixture
def base(family):
    return f"/api/people/{family['person']}"


def results(client, base):
    return {one["marker_id"] or one["name"]: one
            for one in ok(client.get(f"{base}/results"))["results"]}


def items(report):
    return {one["printed"].get("name", "finding"): one for one in report["items"]}


def read(owner, base, home, model, page, first=None):
    """Read a page, perhaps with mistakes, and start the AI review."""
    model.otherwise = first or copied(page)
    report = upload(owner, base, page)
    home.work()
    before = get(owner, base, report)
    model.truth = copied(page)
    ok(owner.post(f"{base}/reports/{report}/ai_review"))
    home.work()
    return report, before


def unsure_page():
    """(the page, what was read): one lost decimal sign, one doubt, one wrong number."""
    page = changed(samples.BLOOD, Kreatinin=(["0,94"], "0,50 - 0,90", "mg/dl"))
    first = copied(page)
    rows = {one["name"]: one for one in first["rows"]}
    rows["Kreatinin"]["values"][0]["text"] = "94"
    rows["Hämoglobin"]["unsure"] = True
    rows["Kalium"]["values"][0]["text"] = "4,9"
    rows["Kalium"]["unsure"] = True
    return page, first


def test_clear_answers_count_at_once_and_are_marked(owner, base, home, model):
    page, first = unsure_page()
    report, before = read(owner, base, home, model, page, first)
    assert set(questions(before)) == {"Kreatinin", "Hämoglobin", "Kalium"}
    found = get(owner, base, report)
    entries = items(found)
    # Both readings agree, or the second one is what the rules had suggested.
    assert entries["Hämoglobin"]["ai"] == {
        "state": "answered", "value": "13,8", "unit": "g/dl", "range": "12,0 - 15,6"}
    assert entries["Kreatinin"]["content"]["value"] == "0,94"
    # They do not agree: a person decides, and sees what the AI has read.
    assert (entries["Kalium"]["decision"], entries["Kalium"]["ai"]["why"]) == (None, "differs")
    assert (found["state"], found["open"], found["live"]) == ("review", 1, True)
    saved = results(owner, base)
    assert len(saved) == 13 and "potassium" not in saved
    assert saved["creatinine"]["value"] == 0.94 and all(one["ai"] for one in saved.values())


def test_the_model_is_never_told_what_was_read(owner, base, home, model):
    page, first = unsure_page()
    read(owner, base, home, model, page, first)
    assert len(model.checked) == 3  # one question at a time, and only the open ones
    asked = "".join(model.checked)
    assert not any(one in asked for one in ("94", "13,8", "4,9", "Alex"))


def test_a_person_goes_on_afterwards(owner, base, home, model):
    page, first = unsure_page()
    report, _before = read(owner, base, home, model, page, first)
    path = f"{base}/reports/{report}/entries"
    entries = items(get(owner, base, report))
    # An answer to the open question counts at once, and is not marked.
    content = entries["Kalium"]["content"] | {"value": "4,2"}
    ok(owner.put(f"{path}/{entries['Kalium']['id']}", json={
        "decision": "use", "value": content, "confirmed": True}))
    saved = results(owner, base)
    assert (saved["potassium"]["value"], saved["potassium"]["ai"]) == (4.2, False)
    # So does a correction of what the AI has answered.
    content = entries["Hämoglobin"]["content"] | {"value": "13,7"}
    ok(owner.put(f"{path}/{entries['Hämoglobin']['id']}", json={
        "decision": "use", "value": content, "confirmed": True}))
    saved = results(owner, base)
    assert (saved["hemoglobin"]["value"], saved["hemoglobin"]["ai"]) == (13.7, False)
    # Taken back: a question again, as it was read, and the value does not count.
    creatinine = ok(owner.put(f"{path}/{entries['Kreatinin']['id']}", json={"decision": None}))
    assert (creatinine["content"]["value"], creatinine["item_id"]) == ("94", None)
    assert "creatinine" not in results(owner, base)
    ok(owner.put(f"{path}/{entries['Kreatinin']['id']}", json={"decision": "skip"}))
    # Left out, and used again.
    ok(owner.put(f"{path}/{entries['CRP']['id']}", json={"decision": "skip"}))
    assert "crp" not in results(owner, base)
    ok(owner.put(f"{path}/{entries['CRP']['id']}", json={"decision": "use"}))
    assert results(owner, base)["crp"]["used"]
    # The end of the review confirms the rest, and saves nothing twice.
    ok(owner.post(f"{base}/reports/{report}/import"))
    saved = ok(owner.get(f"{base}/results"))["results"]
    assert len(saved) == 13 and not any(one["ai"] for one in saved)
    assert get(owner, base, report)["by_ai"] == 0


def test_undo_the_whole_ai_review(owner, base, home, model):
    page, first = unsure_page()
    report, before = read(owner, base, home, model, page, first)
    entries = items(get(owner, base, report))
    ok(owner.put(f"{base}/reports/{report}/entries/{entries['CRP']['id']}",
                 json={"decision": "use"}))
    assert ok(owner.post(f"{base}/reports/{report}/ai_review/undo")) == {"count": 12}
    found = get(owner, base, report)
    assert questions(found) == questions(before) and found["open"] == 3 and not found["live"]
    assert items(found)["Kreatinin"]["content"]["value"] == "94"
    # What a person had confirmed stays.
    assert list(results(owner, base)) == ["crp"]
    ok(owner.post(f"{base}/reports/{report}/ai_review"))
    home.work()
    assert len(results(owner, base)) == 13


def test_undo_everything_leaves_nothing_behind(owner, base, home, model):
    report, _before = read(owner, base, home, model, samples.BLOOD)
    assert len(results(owner, base)) == 14 and not model.checked
    ok(owner.post(f"{base}/reports/{report}/ai_review/undo"))
    found = get(owner, base, report)
    assert results(owner, base) == {} and found["imported_at"] is None
    assert ok(owner.post(f"{base}/reports/{report}/import"))["count"] == 14


def test_a_value_that_would_be_urgent_stays_a_question(owner, base, home, model):
    ok(owner.post(f"{base}/results", json={
        "marker_id": "potassium", "date": "2023-01-01", "value": "7,1", "unit": "mmol/l",
        "confirmed": True}))
    # Read without doubt, because a value like this one is saved already.
    page = changed(samples.BLOOD, Kalium=(["7,2"], "3,5 - 5,1", "mmol/l"))
    report, before = read(owner, base, home, model, page)
    assert before["open"] == 0
    found = get(owner, base, report)
    assert questions(found) == {"Kalium": ["urgent"]}
    values = [one["value"] for one in ok(owner.get(f"{base}/results"))["results"]
              if one["marker_id"] == "potassium"]
    assert values == [7.1]
    entry = items(found)["Kalium"]["id"]
    ok(owner.put(f"{base}/reports/{report}/entries/{entry}", json={"decision": "use"}))
    assert get(owner, base, report)["open"] == 0
    assert results(owner, base)["potassium"]["ai"] is False


def test_two_equal_readings_do_not_overrule_the_rules(owner, base, home, model):
    page = changed(samples.BLOOD, Kalium=(["9,8"], "3,5 - 5,1", "mmol/l"))
    report, before = read(owner, base, home, model, page)
    assert questions(before) == {"Kalium": ["unlikely"]}
    entry = items(get(owner, base, report))["Kalium"]
    assert (entry["decision"], entry["ai"]["why"], entry["ai"]["value"]) == (None, "rules", "9,8")


def test_nothing_counts_while_the_person_is_unclear(owner, base, home, model):
    page, first = unsure_page()
    report, _before = read(owner, base, home, model, page, first | {"person": "Robin Other"})
    found = get(owner, base, report)
    assert results(owner, base) == {} and found["open"] == 2
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2024-05-02", "confirmed": True}))
    assert len(results(owner, base)) == 13


def test_another_day_moves_what_counts_already(owner, base, home, model):
    report, _before = read(owner, base, home, model, samples.BLOOD)
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2024-05-01", "confirmed": True}))
    saved = ok(owner.get(f"{base}/results"))["results"]
    assert {one["date"] for one in saved} == {"2024-05-01"} and len(saved) == 14


def test_names_that_the_ai_agrees_with(owner, base, home, model):
    page = dataclasses.replace(samples.SHORT, rows=[
        ("Kaliémie", ["4,2"], "3,5 - 5,1", "mmol/l"), ("Erfunden", ["3"], "1 - 9", "U/l")])
    model.meanings = {"Kaliémie": "potassium"}
    report, before = read(owner, base, home, model, page)
    assert questions(before) == {"Kaliémie": ["marker_meant"], "Erfunden": ["marker_unknown"]}
    saved = results(owner, base)
    assert saved["potassium"]["ai"] and saved["Erfunden"]["ai"]
    # Only what a person says about a name goes for later reports.
    second = dataclasses.replace(page, taken="02.06.2024")
    model.otherwise = model.truth = copied(second)
    later = upload(owner, base, second, name="later.pdf")
    home.work()
    assert questions(get(owner, base, later)) == questions(before)
    entry = items(get(owner, base, report))["Erfunden"]
    ok(owner.put(f"{base}/reports/{report}/entries/{entry['id']}", json={
        "decision": "use", "value": entry["content"] | {"marker_id": "alt", "name": "GPT"},
        "confirmed": True}))
    assert "Erfunden" not in results(owner, base) and not results(owner, base)["alt"]["ai"]
    assert questions(get(owner, base, later))["GPT"] == ["marker_unknown"]
    assert get(owner, base, later)["open"] == 1


def test_a_person_corrects_a_name_that_the_ai_had_kept(owner, base, home, model):
    report, _before = read(owner, base, home, model, FACTOR)
    assert [one["ai"] for one in ok(owner.get(f"{base}/results"))["results"]
            if one["name"] == "Erfundener Faktor"] == [True, True]
    entry = get(owner, base, report)["items"][0]
    ok(owner.put(f"{base}/reports/{report}/entries/{entry['id']}", json={
        "decision": "use", "value": entry["content"] | {"marker_id": "alt", "name": "GPT"},
        "confirmed": True}))
    assert sorted((one["marker_id"], one["ai"]) for one in ok(
        owner.get(f"{base}/results"))["results"]) == [
        ("alt", False), ("alt", False), ("potassium", True), ("potassium", True)]


def test_a_name_that_means_nothing_alone_stays_a_question(owner, base, home, model):
    page = dataclasses.replace(samples.SHORT, rows=[("Titer", ["12"], "< 20", "U/ml")])
    report, before = read(owner, base, home, model, page)
    assert before["open"] == 1 and get(owner, base, report)["open"] == 1


def test_findings(owner, base, home, model):
    page = dataclasses.replace(samples.URINE, remarks=[
        "Die Leber ist leicht vergrößert.", "Wir empfehlen eine Kontrolle in einem Jahr."])
    first = copied(page)
    first["findings"][0]["quote"] = "Die Leber ist nicht vergrößert."
    report, _before = read(owner, base, home, model, page, first)
    found = ok(owner.get(f"{base}/results"))["findings"]
    assert [(one["quote"], one["ai"]) for one in found] == [(page.remarks[1], True)]
    [left] = [one for one in get(owner, base, report)["items"]
              if one["questions"] and one["decision"] is None]
    assert left["ai"]["quote"] == page.remarks[0]
    ok(owner.put(f"{base}/findings/{found[0]['id']}/confirm"))
    assert not ok(owner.get(f"{base}/results"))["findings"][0]["ai"]
    # Confirmed among the results: undoing the AI review does not take it away.
    ok(owner.post(f"{base}/reports/{report}/ai_review/undo"))
    assert len(ok(owner.get(f"{base}/results"))["findings"]) == 1


def test_samples_with_the_same_values_are_read_again(owner, base, home, model):
    model.otherwise = two_samples(same=True)
    report = upload(owner, base, LARGE)
    home.work()
    assert [one["code"] for one in get(owner, base, report)["head"]["questions"]] == ["same_values"]
    model.truth = two_samples(same=False)
    ok(owner.post(f"{base}/reports/{report}/ai_review"))
    home.work()
    assert get(owner, base, report)["open"] == 1 and results(owner, base) == {}
    model.truth = two_samples(same=True)  # it is really printed like this
    ok(owner.post(f"{base}/reports/{report}/ai_review"))
    home.work()
    found = get(owner, base, report)
    assert found["open"] == 0 and found["results"] == 8
    ok(owner.post(f"{base}/reports/{report}/ai_review/undo"))
    assert get(owner, base, report)["open"] == 1 and results(owner, base) == {}


def test_a_copy_in_another_report_counts_after_the_undo(owner, base, home, model):
    report, _before = read(owner, base, home, model, samples.BLOOD)
    other = upload(owner, base, dataclasses.replace(samples.BLOOD, laboratory="Copy"))
    home.work()
    ok(owner.post(f"{base}/reports/{other}/import"))
    ok(owner.post(f"{base}/reports/{report}/ai_review/undo"))
    saved = ok(owner.get(f"{base}/results"))["results"]
    assert len(saved) == 14 and {one["report_id"] for one in saved} == {other}


def test_all_reports_at_once(owner, base, home, model, family):
    page, first = unsure_page()
    model.answers = [first, copied(dataclasses.replace(samples.SHORT, taken="01.02.2024"))]
    one, two = upload(owner, base, page), upload(owner, base, samples.SHORT, name="two.pdf")
    home.work()
    model.truth = copied(page)
    refused(family["viewer"].post(f"{base}/reports/ai_review"), 403, "not_allowed")
    assert ok(owner.post(f"{base}/reports/ai_review")) == {"count": 2}
    refused(owner.post(f"{base}/reports/{one}/ai_review"), 409, "already_running")
    refused(owner.post(f"{base}/reports/{one}/read"), 409, "already_running")
    home.work()
    assert [get(owner, base, each)["live"] for each in (one, two)] == [True, True]
    assert ok(owner.post(f"{base}/reports/ai_review")) == {"count": 1}  # only one has a question


def test_what_a_person_decides_in_the_meantime_stays(owner, base, home, model):
    page, first = unsure_page()
    model.otherwise = first
    report = upload(owner, base, page)
    home.work()
    model.truth = copied(page)
    ok(owner.post(f"{base}/reports/{report}/ai_review"))
    entry = items(get(owner, base, report))["Hämoglobin"]
    ok(owner.put(f"{base}/reports/{report}/entries/{entry['id']}", json={"decision": "skip"}))
    home.work()
    found = items(get(owner, base, report))["Hämoglobin"]
    assert (found["decision"], found["by_ai"]) == ("skip", False)
    assert "hemoglobin" not in results(owner, base)


def test_an_answer_that_cannot_be_used_leaves_the_question(owner, base, home, model):
    page, first = unsure_page()
    model.look = lambda _question: {"nonsense": 1}
    report, _before = read(owner, base, home, model, page, first)
    found = get(owner, base, report)
    assert found["open"] == 3 and items(found)["Kalium"]["ai"]["why"] == "no_answer"


def test_a_value_is_confirmed_or_corrected_among_the_results(owner, base, home, model):
    report, _before = read(owner, base, home, model, samples.BLOOD)
    saved = results(owner, base)
    ok(owner.put(f"{base}/results/{saved['crp']['id']}/confirm"))
    ok(owner.put(f"{base}/results/{saved['tsh']['id']}/used", json={"used": False}))
    assert sum(one["ai"] for one in results(owner, base).values()) == 12
    ok(owner.post(f"{base}/reports/{report}/ai_review/undo"))
    assert set(results(owner, base)) == {"crp", "tsh"}
    with home.app.state.database.read() as db:
        assert len(list(db.scalars(select(Entry).where(Entry.item_id.is_not(None))))) == 2
        assert len(list(db.scalars(select(Result)))) == 2
