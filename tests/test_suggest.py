"""Changes that the assistant suggests. All values and people are invented."""

# ruff: noqa: F811 (fixtures of other tests)

import re

import pytest
from conftest import ok, refused
from test_results import add
from test_texts import ask, base, owner, told  # noqa: F401

from blutbild_buddy.models import Person, Share


def ref(model_or_text, name, value):
    """The reference of a value in what the model was told."""
    text = model_or_text if isinstance(model_or_text, str) else told(model_or_text)
    block = text.split(f"\n{name}", 1)[1]
    return re.search(rf"\[(R\d+)\] [^\n]*?: {re.escape(value)},", block)[1]


def changing(*lines, text="Gut, dass du nachgefragt hast."):
    """A model that suggests something. {ldl} is the newest LDL."""
    def answer(body):
        facts = body["messages"][0]["content"]
        known = {"ldl": ref(facts, "LDL", "168 mg/dl"), "old": ref(facts, "LDL", "152 mg/dl")}
        return "\n".join([text, *(one.format(**known) for one in lines)])
    return answer


def results(client, base):
    return {one["value"]: one for one in ok(client.get(f"{base}/results"))["results"]}


SAID = "Oh, der LDL-Wert war ein Messfehler, sagt mein Arzt."


def test_a_suggestion_changes_nothing_by_itself(owner, base, home, model):
    model.otherwise = changing('CHANGE NOT_USED [{ldl}] "der LDL-Wert war ein Messfehler"')
    answer = ask(owner, base, home, SAID)
    ldl = results(owner, base)[168]
    assert answer["text"] == "Gut, dass du nachgefragt hast."
    assert answer["suggestions"] == [{
        "kind": "not_used", "state": "open", "reason": "der LDL-Wert war ein Messfehler",
        "results": [ldl["id"]], "was": [{"text": "168", "unit": "mg/dl"}]}]
    assert ldl["used"] and ok(owner.get(f"{base}/changes"))[0]["before"] is None


def test_the_reason_joins_the_note_and_can_be_undone(owner, base):
    ldl = results(owner, base)[168]["id"]
    path = f"{base}/results/{ldl}"
    now = ok(owner.get(path))
    ok(owner.put(path, json={"marker_id": "ldl_cholesterol", "value": "168", "unit": "mg/dl",
                             "range": "<116", "date": now["date"], "note": "Nüchtern"}))
    ok(owner.put(f"{path}/used", json={"used": False, "reason": "Messfehler"}))
    found = ok(owner.get(path))
    assert (found["used"], found["note"]) == (False, "Nüchtern; Messfehler")
    ok(owner.post(f"{base}/changes/{ok(owner.get(f'{base}/changes'))[0]['id']}/undo"))
    found = ok(owner.get(path))
    assert (found["used"], found["note"]) == (True, "Nüchtern")
    ok(owner.put(f"{path}/used", json={"used": False}))
    assert ok(owner.get(path))["note"] == "Nüchtern"


@pytest.mark.parametrize(("question", "line"), [
    # The person never said it.
    ("Wie ist mein LDL?", 'CHANGE NOT_USED [{ldl}] "das war ein Messfehler"'),
    ("Wie ist mein LDL?", "CHANGE NOT_USED [{ldl}]"),
    # They only asked.
    ("Kann das LDL ein Messfehler sein?", 'CHANGE NOT_USED [{ldl}] "das LDL ein Messfehler"'),
    ("Ist mein LDL okay?", 'CHANGE CLARIFIED [{ldl}] "mein LDL okay"'),
    # No such result, no form, and a number that nobody wrote.
    (SAID, 'CHANGE NOT_USED [R99] "ein Messfehler"'), (SAID, "CHANGE it please"),
    (SAID, 'CHANGE CORRECT [{ldl}] = 118 "ein Messfehler"'),
    # Two results cannot get one number, and another unit needs the page of the value.
    ("LDL war falsch, richtig ist 118.", 'CHANGE CORRECT [{ldl}] [{old}] = 118 "richtig ist 118"'),
    ("LDL ist 3,1 mmol/l, nicht 168.", 'CHANGE CORRECT [{ldl}] = 3,1 "LDL ist 3,1 mmol/l"'),
    ("LDL ist 1.234 und nicht 168.", 'CHANGE CORRECT [{ldl}] = 1.234 "LDL ist 1.234"'),
    # Only the newest result behind a risk can be clarified.
    ("Mein Arzt sagt, 152 ist okay.", 'CHANGE CLARIFIED [{old}] "152 ist okay"'),
])
def test_what_the_app_refuses(owner, base, home, model, question, line):
    model.otherwise = changing(line)
    answer = ask(owner, base, home, question)
    assert len(model.requests) == 2  # it was asked once more
    assert "The app cannot use these lines" in model.requests[1]["messages"][-1]["content"]
    assert answer["suggestions"] == [{"kind": "unclear", "state": "open"}]
    assert answer["text"] == "Gut, dass du nachgefragt hast."


def test_a_second_attempt_can_be_right(owner, base, home, model):
    model.answers = [changing('CHANGE NOT_USED [{ldl}] "ein Messfehler laut Arzt"'),
                     changing('CHANGE NOT_USED [{ldl}] "ein Messfehler"')]
    assert [one["kind"] for one in ask(owner, base, home, SAID)["suggestions"]] == ["not_used"]
    # A wrong number in the second attempt does not lose the first answer.
    model.answers = [changing('CHANGE NOT_USED [{ldl}] "ein Messfehler laut Arzt"'), "Es sind 999."]
    assert ask(owner, base, home, SAID)["text"] == "Gut, dass du nachgefragt hast."


@pytest.mark.parametrize(("question", "said", "value"), [
    ("Tippfehler! LDL war am 02.11.2026 nicht 168, sondern 118.", "nicht 168, sondern 118", "118"),
    ("Der Wert ist „118,5“ mg/dl", "Der Wert ist \"118,5\"", "118,5"),
])
def test_a_corrected_value_comes_from_the_person(
        owner, base, home, model, question, said, value):
    model.otherwise = changing(f'CHANGE CORRECT [{{ldl}}] = {value} mg/dl "{said}"')
    one = ask(owner, base, home, question)["suggestions"][0]
    assert (one["kind"], one["value"]) == ("correct", value)


def test_only_open_results_can_be_clarified(owner, base, home, model):
    add(owner, base, "ferritin", "9", "µg/l", "30-400", day="2026-11-02")
    add(owner, base, "potassium", "4,2", "mmol/l", "3,5-5,1", day="2026-11-02")

    def answer(body):
        facts = body["messages"][0]["content"]
        every = " ".join(f"[{one}]" for one in dict.fromkeys(re.findall(r"- \[(R\d+)\]", facts)))
        return f'Schön.\nCHANGE CLARIFIED {every} "Blutwerte sind okay"'

    model.otherwise = answer
    one = ask(owner, base, home, "Mein Arzt sagt, meine Blutwerte sind okay.")["suggestions"][0]
    found = results(owner, base)
    assert set(one["results"]) == {found[168]["id"], found[9]["id"]}  # not 152, not potassium


def test_points_and_values_that_were_left_out(owner, base, home, model):
    old = results(owner, base)[152]["id"]
    ok(owner.put(f"{base}/results/{old}/used", json={"used": False}))
    model.otherwise = ('Gern [U1].\nCHANGE USE_AGAIN [U1] "nimm die 152 wieder"\n'
                       '- CHANGE DISCUSSED [P1] "das LDL habe ich besprochen"')
    answer = ask(owner, base, home,
                 "Bitte nimm die 152 wieder, und das LDL habe ich besprochen.")
    assert "152 mg/dl" in told(model).split("has left out")[1]
    assert answer["text"] == "Gern." and answer["sources"] == []
    again, talked = answer["suggestions"]
    assert (again["kind"], again["results"]) == ("use_again", [old])
    assert (talked["kind"], talked["risk"]) == ("discussed", "outside:ldl_cholesterol")


def test_who_gets_suggestions(owner, base, family, home, model):
    model.otherwise = changing('CHANGE NOT_USED [{ldl}] "ein Messfehler"')
    assert ask(family["editor"], base, home, SAID)["suggestions"]
    seen = ask(family["viewer"], base, home, SAID)
    assert "may only look" in told(model) and "CHANGE NOT_USED" not in told(model)
    assert seen["suggestions"] == [] and "CHANGE" not in seen["text"]
    # Somebody who may only look from now on does not see the old ones either.
    chat = ok(family["editor"].get(f"{base}/conversations"))[0]["id"]
    path = f"{base}/conversations/{chat}"
    message = ok(family["editor"].get(path))["messages"][1]
    with home.app.state.database.write() as db:
        person = db.get(Person, base.rsplit("/", 1)[1])
        for share in db.query(Share).filter(Share.person_id == person.id):
            share.role = "view"
        db.commit()
    assert ok(family["editor"].get(path))["messages"][1]["suggestions"] == []
    refused(family["editor"].put(f"{path}/messages/{message['id']}/suggestions/0",
                                 json={"state": "done"}), 403, "not_allowed")


def test_what_became_of_a_suggestion(owner, base, family, home, model):
    model.otherwise = changing('CHANGE NOT_USED [{ldl}] "ein Messfehler"')
    ask(owner, base, home, SAID)
    path = f"{base}/conversations/{ok(owner.get(f'{base}/conversations'))[0]['id']}"
    message = ok(owner.get(path))["messages"][1]
    place = f"{path}/messages/{message['id']}/suggestions"
    refused(owner.put(f"{place}/0", json={"state": "done", "results": ["x"]}), 422, "invalid")
    refused(owner.put(f"{place}/1", json={"state": "done"}), 404, "not_found")
    refused(family["editor"].put(f"{place}/0", json={"state": "done"}), 404, "not_found")
    ok(owner.put(f"{place}/0", json={"state": "declined"}))
    refused(owner.put(f"{place}/0", json={"state": "done"}), 404, "not_found")
    assert ok(owner.get(path))["messages"][1]["suggestions"][0]["state"] == "declined"
    # It does not come back by itself, but it does if the person says it again.
    for question, kinds in (("Und sonst?", []), ("Doch, ein Messfehler!", ["not_used"])):
        ok(owner.post(path, json={"language": "de", "text": question}))
        home.work()
        last = ok(owner.get(path))["messages"][-1]
        assert [one["kind"] for one in last["suggestions"]] == kinds


