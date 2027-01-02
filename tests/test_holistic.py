import dataclasses

import pytest
from conftest import ok, refused
from test_results import add
from test_texts import base, owner, told, write  # noqa: F401 - the first two are fixtures

from blutbild_buddy import assistant
from blutbild_buddy.settings import load_model, save_model


def idea(title="Metabolisches Syndrom", fits="LDL [R2] und BMI passen.", **more):
    return {"title": title, "certainty": "likely", "explanation": "Beides hängt zusammen.",
            "fits": fits, "against": "HDL fehlt.", "clarify": "Nüchternglukose.", **more}


def analysis(*connections, summary="LDL steigt [R1, R2].", missing="Der Blutdruck."):
    return {"summary": summary, "connections": list(connections), "missing": missing}


def saved(client, base):  # noqa: F811
    found = ok(client.get(f"{base}/texts?language=de"))
    return next((one for one in found["texts"] if one["kind"] == "holistic"), None)


def run(client, base, home):  # noqa: F811
    ok(write(client, base, "holistic", key=""))
    home.work()
    return saved(client, base)


def test_the_analysis_knows_everything_and_names_its_sources(owner, base, home, model):  # noqa: F811
    ok(owner.patch(base, json={"height_cm": 170, "context": "Hashimoto"}))
    ok(owner.post(f"{base}/weight", json={"day": "2026-12-01", "value": "80", "unit": "kg"}))
    ok(owner.post(f"{base}/findings", json={
        "title": "Leichte Fettleber", "quote": "", "date": "2026-10-05", "area": "liver",
        "follow_up": "none", "note": ""}))
    model.otherwise = analysis(
        idea("Syndrom [R2]", "LDL [R2] und Fettleber [F1], Ziel {unter 100 mg/dl}."),
        idea("Schilddrüse", "LDL [R2].", certainty="sure"))
    found = run(owner, base, home)
    content = found["content"]
    for part in ("Age: 46 years", "Sex: female", "Height: 170 cm", "Weight: 80 kg", "BMI: 27,7",
                 "Hashimoto", "Leichte Fettleber", "[R2] 02.11.2026: 168 mg/dl"):
        assert part in told(model)
    assert model.requests[-1]["temperature"] == assistant.TEMPERATURE
    first, second = content["connections"]
    assert (first["title"], first["fits"]) == (
        "Syndrom", "LDL [2] und Fettleber [3], Ziel {unter 100 mg/dl}.")
    assert second["certainty"] == "possible"  # what it does not know is not taken for sure
    ids = [one["id"] for one in sorted(
        ok(owner.get(f"{base}/results"))["results"], key=lambda one: one["date"])]
    assert content["behind"][:2] == ids and content["behind"][2].startswith("finding:")
    assert not found["outdated"]
    ok(owner.patch(base, json={"context": "Hashimoto, raucht"}))
    assert saved(owner, base)["outdated"]


def test_only_ideas_without_mistakes_are_shown(owner, base, home, model):  # noqa: F811
    good, wrong = idea(), idea("Erfunden", "Kalium ist 9,8 mmol/l [R2].")
    model.answers = [analysis(good, wrong), analysis(good, idea("Ohne Beleg", "Das passt."))]
    content = run(owner, base, home)["content"]
    assert [one["title"] for one in content["connections"]] == ["Metabolisches Syndrom"]
    again = model.requests[1]["messages"][-1]["content"]
    assert "9,8" in again and "R2" not in again


def test_a_stopped_analysis_does_not_make_a_rewrite_turn(owner, base, home, model):  # noqa: F811
    calls = 0

    def stop_and_bad(_body):
        nonlocal calls
        calls += 1
        if calls == 1:
            task = ok(owner.get("/api/tasks"))["tasks"][0]
            ok(owner.post(f"/api/tasks/{task['id']}/stop"))
            return analysis(idea(), summary="LDL ist 999.")
        return analysis()

    model.otherwise = stop_and_bad
    ok(write(owner, base, "holistic", key=""))
    home.work()
    assert len(model.requests) == 1
    task = ok(owner.get("/api/tasks"))["tasks"][0]
    assert (task["state"], task["error"]) == ("stopped", "stopped")
    assert saved(owner, base) is None


def test_a_worse_second_attempt_keeps_the_first(owner, base, home, model):  # noqa: F811
    first = analysis(idea(), idea("Erfunden", "Kalium ist 9,8 mmol/l [R2]."))
    for second in ("no JSON", (400, "context too long"), analysis(idea(), summary="Es ist 999.")):
        model.answers = [first] + [second] * 9
        content = run(owner, base, home)["content"]
        assert [one["title"] for one in content["connections"]] == ["Metabolisches Syndrom"]
        model.answers = []
        ok(owner.patch(base, json={"context": f"Notiz {len(model.requests)}"}))  # write it again


@pytest.mark.parametrize("answer", [
    analysis(idea(), summary="Dein LDL ist 999."), analysis(idea(), missing="Nimm {20 mg}."),
    analysis(idea(fits="Siehe [R9].")), analysis(idea(clarify="Nimm 2 Tabletten.")),
])
def test_an_analysis_with_mistakes_is_never_shown(owner, base, home, model, answer):  # noqa: F811
    model.otherwise = answer
    assert run(owner, base, home) is None
    assert ok(owner.get("/api/tasks"))["tasks"][0]["error"] == "numbers_wrong"


def test_no_connection_is_an_answer_too(owner, base, home, model):  # noqa: F811
    model.answers = ["no JSON", {"summary": "Alles ruhig."}]
    model.otherwise = analysis()
    assert run(owner, base, home) is None  # twice not what was asked for
    assert run(owner, base, home)["content"]["connections"] == []


def test_who_may_start_it_and_when(owner, base, family, home, model):  # noqa: F811
    refused(write(family["viewer"], base, "holistic"), 403, "not_allowed")
    model.otherwise = analysis(idea())
    assert run(owner, base, home)
    assert saved(family["viewer"], base)["content"]["connections"]
    refused(write(owner, base, "holistic"), 409, "nothing_to_write")  # nothing changed
    empty = ok(owner.post("/api/people", json={"name": "Robin Sample"}))["id"]
    refused(write(owner, f"/api/people/{empty}", "holistic"), 409, "nothing_to_write")


def test_little_room_drops_old_values(owner, base, home, model):  # noqa: F811
    for month in range(1, 10):
        add(owner, base, "ldl_cholesterol", str(100 + month), "mg/dl", day=f"2025-0{month}-01")
    model.otherwise = analysis(idea(fits="LDL [R1]."), summary="LDL steigt.")
    with home.app.state.database.write() as db:
        save_model(db, home.app.state.database.folder, dataclasses.replace(
            load_model(db), context=2048))
        db.commit()
    found = run(owner, base, home)
    assert "older results are not shown" in told(model) and "168 mg/dl" in told(model)
    # It was written from fewer values, but that does not make it outdated.
    assert found["content"]["behind"] and not found["outdated"]


def test_it_changes_no_status(owner, base, home, model):  # noqa: F811
    before = ok(owner.get(f"{base}/results"))
    model.otherwise = analysis(idea())
    run(owner, base, home)
    assert ok(owner.get(f"{base}/results")) == before
    add(owner, base, "ldl_cholesterol", "150", "mg/dl", "<116", day="2026-11-20")
    assert saved(owner, base)["outdated"]


def test_the_assistant_knows_the_ideas_but_not_as_facts(owner, base, home, model):  # noqa: F811
    def asked(**more) -> str:
        model.otherwise = "Das ist nur eine Idee."
        ok(owner.post(f"{base}/conversations", json={
            "language": "de", "text": "Was ist mit deiner Idee?", **more}))
        home.work()
        return model.requests[-1]["messages"][0]["content"]

    title = "Metabolisches Syndrom"
    assert "HOLISTIC" not in asked()
    model.otherwise = analysis(idea(
        explanation="Beides passt [R2], ab {5,7 %} gilt es als Vorstufe.", certainty="rule_out"))
    assert run(owner, base, home)
    ideas = asked().split("IDEAS FROM THE HOLISTIC ANALYSIS")[1]
    assert f"{title} (unlikely, but worth ruling out): Beides passt, ab gilt es" in ideas
    assert "Nüchternglukose" in ideas and "guesses and no facts" in ideas
    assert not any(one in ideas for one in ("5,7", "[1]", "[R"))
    # Not in a conversation about one area, and not in another language.
    assert title not in asked(areas=["lipids"]) and title not in asked(language="en")
    # A number that only stands there is no fact.
    model.otherwise = "Es sind 5,7 %."
    ok(owner.post(f"{base}/conversations", json={"language": "de", "text": "Wie viel?"}))
    home.work()
    assert ok(owner.get("/api/tasks"))["tasks"][0]["error"] == "numbers_wrong"
    add(owner, base, "ldl_cholesterol", "150", "mg/dl", "<116", day="2026-11-20")
    assert title not in asked()  # outdated


def test_without_an_idea_the_assistant_gets_nothing(owner, base, home, model):  # noqa: F811
    model.otherwise = analysis()
    assert run(owner, base, home)["content"]["connections"] == []
    model.otherwise = "Ja."
    ok(owner.post(f"{base}/conversations", json={"language": "de", "text": "LDL?"}))
    home.work()
    assert "HOLISTIC" not in model.requests[-1]["messages"][0]["content"]
