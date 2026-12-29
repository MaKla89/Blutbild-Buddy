"""Conversations that begin at a risk or at the Holistic Analysis."""

import dataclasses

from conftest import ok, refused
from test_holistic import analysis, idea, run
from test_results import add
from test_texts import base, clarify, owner, told, write  # noqa: F401 - two are fixtures

from blutbild_buddy.settings import load_model, save_model

RISK = "WHAT THIS CONVERSATION IS ABOUT\nThe person began it at one point"
READ = "WHAT THE PERSON READ ABOUT THIS POINT"
ANALYSIS = "WHAT THIS CONVERSATION IS ABOUT\nThe person began it at the holistic analysis"


def begin(client, base, home, model, about, answer="Ja."):  # noqa: F811
    model.otherwise = answer
    chat = ok(client.post(f"{base}/conversations", json={
        "language": "de", "text": "Was bedeutet das?", "about": about}))["id"]
    home.work()
    return f"{base}/conversations/{chat}"


def again(client, chat, home, model, text="Und weiter?", language="de"):
    ok(client.post(chat, json={"language": language, "text": text}))
    home.work()
    return told(model)


def ldl(client, base):  # noqa: F811
    found = ok(client.get(f"{base}/results"))
    return next(one for one in found["risks"] if one["markers"] == ["ldl_cholesterol"])


def test_a_conversation_about_a_risk(owner, base, home, model):  # noqa: F811
    risk = ldl(owner, base)
    about = {"kind": "risk", "key": risk["key"]}
    chat = begin(owner, base, home, model, about, "Dein LDL ist zu hoch [R2].")
    known = told(model)
    part = known.split(RISK)[1]
    assert "The point: LDL-Cholesterin" in part and "Behind it: [R" in part and "[R2]" in part
    assert "Achillessehne" in part  # the background of the medical knowledge
    assert READ not in known  # there is no text yet
    assert "About the person:" in known and "Results, oldest first:" in known  # everything else
    shown = ok(owner.get(chat))
    assert shown["about"] == about and shown["areas"] == []
    assert shown["messages"][1]["sources"]
    assert ok(owner.get(f"{base}/conversations"))[0]["about"] == about

    # With the text that the person read, and what they said to a doctor.
    model.otherwise = {"meaning": "Zu viel Fett im Blut.", "consequences": "B", "symptoms": "S",
                       "next_step": "C"}
    ok(write(owner, base, "risk", key=risk["key"]))
    home.work()
    ok(owner.put(f"{base}/risks/{risk['key']}/discussed", json={
        "date": "2026-11-10", "note": "Erst mehr Sport"}))
    chat = begin(owner, base, home, model, about)
    known = told(model)
    assert "What it means: Zu viel Fett im Blut." in known.split(READ)[1]
    assert '10.11.2026: "Erst mehr Sport"' in known.split(RISK)[1]
    # It stays the topic, also in the next question.
    assert "Zu viel Fett im Blut." in again(owner, chat, home, model)


def test_a_risk_that_is_clarified_or_gone(owner, base, home, model):  # noqa: F811
    risk = ldl(owner, base)
    about = {"kind": "risk", "key": risk["key"]}
    chat = begin(owner, base, home, model, about)
    for one in risk["to_clarify"]:
        clarify(owner, base, one)
    assert "A doctor has clarified it" in again(owner, chat, home, model)
    begin(owner, base, home, model, about)  # also possible for a settled one
    for one in ok(owner.get(f"{base}/results"))["results"]:
        ok(owner.delete(f"{base}/results/{one['id']}"))
    add(owner, base, "potassium", "4.4", "mmol/l", "3.5-5.1", day="2026-11-20")
    known = again(owner, chat, home, model)
    assert "do not find this point any more" in known.split(RISK)[1]
    assert "The point, at that time: LDL-Cholesterin" in known.split(READ)[1]


def test_a_conversation_about_the_whole_analysis(owner, base, home, model):  # noqa: F811
    about = {"kind": "holistic"}
    refused(owner.post(f"{base}/conversations", json={
        "language": "de", "text": "Was?", "about": about}), 404, "not_found")
    model.otherwise = analysis(
        idea(explanation="Ab {5,7 %} zählt es als Vorstufe."),
        idea("Schilddrüse", certainty="rule_out"), summary="LDL steigt [R2].")
    assert run(owner, base, home)["content"]["behind"]
    chat = begin(owner, base, home, model, about)
    known = told(model).split(ANALYSIS)[1]
    # Its first result is the second one of the assistant.
    for part in ("The big picture: LDL steigt [R2].", "Idea 1: Metabolisches Syndrom (likely)",
                 "Ab {5,7 %} zählt", "What fits: LDL [R2] und BMI passen.",
                 "What speaks against it: HDL fehlt.", "What would clarify it: Nüchternglukose.",
                 "Idea 2: Schilddrüse (unlikely, but worth ruling out)", "Der Blutdruck."):
        assert part in known
    assert "IDEAS FROM THE HOLISTIC" not in told(model)  # not a second time in short

    # What was read stays the topic, also if it is written again or in another language.
    add(owner, base, "ldl_cholesterol", "150", "mg/dl", "<116", day="2026-11-20")
    model.otherwise = analysis(idea("Ganz anders"))
    assert run(owner, base, home)
    model.otherwise = "Yes."
    known = again(owner, chat, home, model, language="en")
    assert "Idea 2: Schilddrüse" in known and "Ganz anders" not in known

    # A number that only stands in it is no fact.
    model.otherwise = "Es sind 5,7 %."
    again(owner, chat, home, model)
    assert ok(owner.get("/api/tasks"))["tasks"][0]["error"] == "numbers_wrong"


def test_the_results_of_the_topic_stay_if_there_is_little_room(owner, base, home, model):  # noqa: F811
    for month in range(1, 10):
        for marker, unit in (("ldl_cholesterol", "mg/dl"), ("potassium", "mmol/l")):
            ok(owner.post(f"{base}/results", json={
                "marker_id": marker, "name": "", "value": f"{100 + month}" if unit == "mg/dl"
                else f"4.{month}", "unit": unit, "range": "", "date": f"2025-0{month}-01"}))
    with home.app.state.database.write() as db:
        save_model(db, home.app.state.database.folder, dataclasses.replace(
            load_model(db), context=2048))
        db.commit()
    begin(owner, base, home, model, {"kind": "risk", "key": ldl(owner, base)["key"]})
    known = told(model)
    assert "109 mg/dl" in known and "101 mg/dl" not in known
    assert "4,9 mmol/l" in known and "4,8 mmol/l" not in known


def test_what_cannot_be_a_topic(owner, base, family, home, model):  # noqa: F811
    def start(**more):
        return owner.post(f"{base}/conversations", json={
            "language": "de", "text": "Was?", **more})

    refused(start(about={"kind": "risk", "key": "outside:nothing"}), 404, "not_found")
    refused(start(about={"kind": "risk", "key": ldl(owner, base)["key"]}, areas=["lipids"]),
            422, "invalid")
    assert start(about={"kind": "area", "key": "lipids"}).status_code == 422
    assert ok(owner.get(f"{base}/conversations")) == []
