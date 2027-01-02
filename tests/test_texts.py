import dataclasses
import re

import pytest
from conftest import ok, refused
from test_results import add

from blutbild_buddy import assistant, llm, numbers, tasks
from blutbild_buddy.settings import decrypt, load_model, save_model
from blutbild_buddy.worker import Run, TaskWorker


@pytest.fixture
def base(family):
    return f"/api/people/{family['person']}"


@pytest.fixture
def owner(family, base):
    ok(family["owner"].patch(base, json={"sex": "female", "birth_date": "1980-03-15"}))
    for value, day in (("152", "2026-02-02"), ("168", "2026-11-02")):
        add(family["owner"], base, "ldl_cholesterol", value, "mg/dl", "<116", day=day)
    return family["owner"]


GIVEN = "02.11.2026: 168 mg/dl, range up to 116, 5,13 mmol/l, 1.250 /µl, Age: 46 years"


@pytest.mark.parametrize(("text", "wrong"), [
    ("LDL liegt bei 168 mg/dl und damit über 116.", []),
    ("LDL was 168 mg/dl on 2 November 2026.", []), ("Im November 2026 waren es 168.", []),
    ("Zwei von 3 Werten sind auffällig.", []), ("Am 02.11.2026 waren es 5.13 mmol/l.", []),
    ("Es sind 1250 Zellen.", []), ("Vitamin B12, T3 und HbA1c sind andere Marker.", []),
    ("CA 19-9 wurde nicht gemessen.", []),
    ("LDL liegt bei 186 mg/dl.", ["186"]), ("Mehr als 30 % darüber.", ["30"]),
    ("Nimm 5 mg am Tag.", ["5"]), ("Am 03.11.2026 gemessen.", ["03.11.2026"]),
    ("Seit 2019 erhöht.", ["2019"]), ("Der Wert ist 16,8.", ["16,8"]),
])
def test_numbers_must_be_in_the_facts(text, wrong):
    assert numbers.strange(text, GIVEN, ["CA 19-9", "T3", "Vitamin B12", "HbA1c"]) == wrong


@pytest.mark.parametrize(("text", "given", "wrong"), [
    # The sign belongs to the number, however it is written.
    ("Es sind -3 mmol/l.", "Base excess -3 mmol/l", []),
    ("Es sind −3 mmol/l.", "Base excess -3 mmol/l", []),
    ("Es sind minus 3 mmol/l.", "Base excess -3 mmol/l", []),
    ("Es sind 3 mmol/l.", "Base excess -3 mmol/l", ["3"]), ("Es sind 3.", "Base excess -3", ["3"]),
    ("Es sind -2,5 mmol/l.", "Kalium 2,5 mmol/l", ["-2,5"]),
    ("It is minus 2.", "Potassium 2", ["minus 2"]),
    ("From -3 to 3 is normal.", "range -3 to 3", []), ("4-5 mmol/l", "4 to 5 mmol/l", []),
    ("LDL-3", "3", []), ("The change is -12%.", "12% lower", []), ("3,5 -5,1", "3,5 5,1", []),
    ("3 markers are fine.", "Base excess -3", []),
    # A dose is never normal language, unless somebody wrote it before.
    ("Take 2 tablets a day.", "", ["2 tablets"]), ("Take two tablets.", "", ["two tablets"]),
    ("Nimm 1 Tablette.", "", ["1 Tablette"]), ("Nimm zwei Tabletten.", "", ["zwei Tabletten"]),
    ("Take 2 drops.", "The value is 2 mmol/l", ["2 drops"]),
    ("Take 2 small tablets.", "", ["2 small tablets"]),
    ("Of these, two drops are small.", "", []),
    ("You take 2 tablets.", "Notes: takes 2 tablets of iron", []),
    ("If one drops, two of 3 values stay.", "", []), ("Ask about your tablets in 2 weeks.", "", []),
])
def test_signs_and_doses(text, given, wrong):
    assert numbers.strange(text, given) == wrong


def write(client, base, *kinds, **more):
    return client.post(f"{base}/texts", json={"language": "de", "kinds": list(kinds), **more})


def texts(client, base, language="de"):
    return {(one["kind"], one["key"]): one for one in
            ok(client.get(f"{base}/texts?language={language}"))["texts"]}


def test_interpretation_and_when_it_is_outdated(owner, base, home, model):
    model.otherwise = "Dein LDL ist mit **168 mg/dl** höher als 116."
    ok(write(owner, base, "interpretation", key="ldl_cholesterol"))
    home.work()
    found = texts(owner, base)["interpretation", "ldl_cholesterol"]
    assert found["content"]["text"] == "Dein LDL ist mit 168 mg/dl höher als 116."
    assert (found["model"], found["outdated"]) == ("sample-model", False)
    question = model.requests[0]["messages"][1]["content"]
    assert "02.11.2026: 168 mg/dl, range up to 116, above its range, clearly" in question
    assert "Age: 46 years" in question and "Alex" not in str(model.requests)
    refused(write(owner, base, "interpretation"), 409, "nothing_to_write")
    add(owner, base, "ldl_cholesterol", "140", "mg/dl", "<116", day="2026-11-20")
    assert texts(owner, base)["interpretation", "ldl_cholesterol"]["outdated"]
    assert ok(write(owner, base, "interpretation"))["count"] == 1
    assert texts(owner, base, "en") == {}


def test_a_text_with_an_invented_number_is_never_shown(owner, base, home, model):
    model.answers = ["Dein LDL ist 999.", "Dein LDL ist zu hoch."]
    ok(write(owner, base, "overall"))
    home.work()
    assert texts(owner, base)["overall", ""]["content"]["text"] == "Dein LDL ist zu hoch."
    assert "999" in model.requests[1]["messages"][-1]["content"]
    model.otherwise = "Dein LDL ist 999."
    ok(write(owner, base, "area"))
    home.work()
    assert ("area", "lipids") not in texts(owner, base)
    task = ok(owner.get("/api/tasks"))["tasks"]
    assert ("failed", "numbers_wrong") in {(one["state"], one["error"]) for one in task}
    # The page says beside the text why it is missing.
    assert ["area", "lipids", "numbers_wrong"] in task[0]["outcome"]["failed"]


def test_a_batch_that_cannot_go_on_names_all_texts_that_are_missing(owner, base, home, model):
    model.answers = ["Erster Text."]
    model.otherwise = (404, "model not found")
    ok(write(owner, base, "interpretation", "area", "overall"))
    home.work()
    task = ok(owner.get("/api/tasks"))["tasks"][0]
    assert (task["state"], task["error"]) == ("failed", "model_unknown")
    assert task["outcome"]["failed"] == [["area", "lipids", "model_unknown"],
                                         ["overall", "", "model_unknown"]]


def test_risk_text(owner, base, home, model):
    risk = ok(owner.get(f"{base}/results"))["risks"][0]["key"]
    model.answers = ["no JSON", {"meaning": "A", "consequences": "B", "symptoms": "S",
                                "next_step": "C"}]
    ok(write(owner, base, "risk", key=risk))
    home.work()
    assert texts(owner, base)["risk", risk]["content"]["next_step"] == "C"


def asked(model):
    return model.requests[-1]["messages"][1]["content"]


def test_consequences_come_from_the_medical_knowledge(owner, base, home, model):
    model.otherwise = {"meaning": "A", "consequences": "B", "symptoms": "S", "next_step": "C"}
    risk = ok(owner.get(f"{base}/results"))["risks"][0]["key"]
    ok(write(owner, base, "risk", key=risk))
    home.work()
    assert "Background for LDL-Cholesterin, if this stays above the range:" in asked(model)
    assert "Achillessehne" in asked(model)
    assert "Dyslipidemia" in texts(owner, base)["risk", risk]["content"]["sources"][0]
    model.otherwise = "Dein LDL ist zu hoch."
    ok(write(owner, base, "interpretation", key="ldl_cholesterol"))
    home.work()
    assert "What a person may notice:" in asked(model)
    assert texts(owner, base)["interpretation", "ldl_cholesterol"]["content"]["sources"]


@pytest.mark.parametrize(("marker", "values", "unit", "printed", "expected"), [
    ("sodium", ["140"], "mmol/l", "135-145", "No reason for a warning"),
    # A low LDL means nothing bad.
    ("ldl_cholesterol", ["40"], "mg/dl", "50-116", "No reason for a warning"),
    ("sodium", ["128"], "mmol/l", "135-145", "if this stays below the range"),
    ("vitamin_d", ["45", "38", "31"], "ng/ml", "30-100", "still within the range, so only if"),
    # Nothing is known about it: the model must not fill the gap.
    ("ldh", ["400"], "U/l", "<250", "There is no background about consequences"),
])
def test_background_fits_the_result(family, base, home, model, marker, values, unit, printed,
                                    expected):
    for month, value in enumerate(values, 9):
        add(family["owner"], base, marker, value, unit, printed, day=f"2026-{month:02}-02")
    model.otherwise = "Ein Text."
    ok(write(family["owner"], base, "interpretation", key=marker))
    home.work()
    assert expected in asked(model)
    found = texts(family["owner"], base)["interpretation", marker]["content"]
    assert ("sources" in found) == ("Background for" in asked(model))


def test_blood_in_the_urine_is_too_much_and_not_too_little(family, base, home, model):
    add(family["owner"], base, "urine_blood", "positiv", "", "negativ")
    model.otherwise = "Ein Text."
    ok(write(family["owner"], base, "interpretation", key="urine_blood"))
    home.work()
    assert "if this stays above the range" in asked(model)


def clarify(client, base, result_id):
    ok(client.put(f"{base}/results/{result_id}/clarified",
                  json={"date": "2026-11-20", "note": "Bekannt"}))


def test_no_warning_about_what_a_doctor_clarified(owner, base, home, model):
    found = ok(owner.get(f"{base}/results"))
    risk = found["risks"][0]["key"]
    model.otherwise = lambda body: (
        {"meaning": "A", "consequences": "B", "symptoms": "S", "next_step": "C"}
        if "response_format" in body else "Ein Text.")
    ok(write(owner, base, "risk", key=risk))
    home.work()
    clarify(owner, base, max(found["results"], key=lambda one: one["date"])["id"])
    assert ("risk", risk) not in texts(owner, base)  # the old warning
    for kind, key in (("risk", risk), ("interpretation", "ldl_cholesterol")):
        ok(write(owner, base, kind, key=key))
        home.work()
        assert "A doctor clarified LDL-Cholesterin." in asked(model)
        assert "No reason for a warning: nothing else is open here." in asked(model)
        assert "What can follow" not in asked(model)
        assert "sources" not in texts(owner, base)[kind, key]["content"]
    # The next result outside the range is a new matter.
    add(owner, base, "ldl_cholesterol", "171", "mg/dl", "<116", day="2026-11-21")
    ok(write(owner, base, "interpretation", key="ldl_cholesterol"))
    home.work()
    assert "What can follow" in asked(model) and "A doctor clarified" not in asked(model)


def test_the_rest_of_a_pattern_keeps_its_background(owner, base, home, model):
    add(owner, base, "ferritin", "9", "µg/l", "15-150")
    add(owner, base, "hemoglobin", "11,5", "g/dl", "12-16")
    found = ok(owner.get(f"{base}/results"))
    clarify(owner, base, next(one["id"] for one in found["results"]
                              if one["marker_id"] == "ferritin"))
    risk = next(one["key"] for one in ok(owner.get(f"{base}/results"))["risks"]
                if one["kind"] == "pattern")
    model.otherwise = {"meaning": "A", "consequences": "B", "symptoms": "S", "next_step": "C"}
    ok(write(owner, base, "risk", key=risk))
    home.work()
    assert "A doctor clarified Ferritin." in asked(model)
    assert "Background for Hämoglobin, if this stays below" in asked(model)
    assert "No reason for a warning" not in asked(model)


def test_all_at_once_keeps_what_is_finished(owner, base, home, model):
    model.answers = ["Erster Text.", (503, "Loading model")]
    model.otherwise = lambda body: (
        {"meaning": "A", "consequences": "B", "symptoms": "S", "next_step": "C"}
        if "response_format" in body
        else "Weiterer Text.")
    started = ok(write(owner, base, "interpretation", "area", "risk", "overall"))
    assert started["count"] == 4  # LDL, its area, the risk, overall
    home.work()
    assert len(texts(owner, base)) == 1
    refused(write(owner, base, "overall"), 409, "nothing_to_write")  # it is in the queue
    ok(owner.post("/api/tasks/try"))
    home.work()
    assert len(texts(owner, base)) == 4
    assert ok(owner.get("/api/tasks"))["tasks"][0]["outcome"] == {"written": 4, "failed": []}


def test_a_question_comes_before_the_rest_of_a_batch(owner, base, home, model):
    asked = []

    def answer(body):
        asked.append(body)
        if len(asked) == 1:
            ok(owner.post(f"{base}/conversations", json={"language": "de", "text": "Frage?"}))
        return "Ein Text."

    model.otherwise = answer
    ok(write(owner, base, "interpretation", "area"))
    home.work()
    assert "Frage?" in str(asked[1]) and len(asked) == 3


def test_who_may_write(owner, base, family, home, model):
    refused(write(family["viewer"], base, "overall"), 403, "not_allowed")
    model.otherwise = "LDL transportiert Cholesterin."
    body = {"language": "de", "markers": ["ldl_cholesterol"]}
    ok(family["viewer"].post("/api/explanations", json=body))
    home.work()
    found = ok(family["stranger"].get("/api/explanations?language=de"))
    assert found[0]["content"]["text"] == "LDL transportiert Cholesterin."
    assert "mg/dl" not in str(model.requests) and "168" not in str(model.requests)
    again = body | {"only_needed": False}
    refused(owner.post("/api/explanations", json=again), 409, "nothing_to_write")
    ok(family["admin"].post("/api/explanations", json=again))


def test_explanations_have_no_numbers(owner, base, home, model):
    model.otherwise = "LDL sollte unter 116 mg/dl liegen."
    ok(owner.post("/api/explanations", json={"language": "de", "markers": ["ldl_cholesterol"]}))
    home.work()
    assert ok(owner.get("/api/explanations?language=de")) == []


def test_assistant(owner, base, family, home, model):
    model.answers = ["Dein LDL ist mit 168 mg/dl erhöht [R2], vorher waren es 152 [R1, R2].",
                     "Ja [R9].", "Ja [R2]."]
    chat = ok(owner.post(f"{base}/conversations", json={
        "language": "de", "text": "Wie ist mein LDL?", "areas": ["lipids"]}))["id"]
    path = f"{base}/conversations/{chat}"
    assert ok(owner.get(path))["messages"][1]["state"] == "waiting"
    refused(owner.post(path, json={"language": "de", "text": "Und?"}), 409, "still_writing")
    home.work()
    answer = ok(owner.get(path))["messages"][1]
    assert answer["text"] == ("Dein LDL ist mit 168 mg/dl erhöht [1], "
                              "vorher waren es 152 [2, 1].")
    values = {one["id"]: one["value"] for one in ok(owner.get(f"{base}/results"))["results"]}
    assert [values[one] for one in answer["sources"]] == [168, 152]
    ok(owner.post(path, json={"language": "de", "text": "Sicher?"}))
    home.work()
    assert ok(owner.get(path))["messages"][3]["text"] == "Ja [1]."  # [R9] does not exist
    # Nobody else can read it.
    for who in ("viewer", "editor"):
        assert ok(family[who].get(f"{base}/conversations")) == []
        refused(family[who].get(path), 404, "not_found")
    ok(owner.delete(path))
    assert ok(owner.get(f"{base}/conversations")) == []


def test_a_stopped_question_does_not_save_its_answer(owner, base, home, model):
    chat = ok(owner.post(f"{base}/conversations", json={"language": "de", "text": "LDL?"}))["id"]
    path = f"{base}/conversations/{chat}"
    task_id = ok(owner.get(path))["messages"][1]["task_id"]

    def stop_and_answer(_body):
        ok(owner.post(f"/api/tasks/{task_id}/stop"))
        return "Diese Antwort darf nicht gespeichert werden."

    model.otherwise = stop_and_answer
    home.work()
    answer = ok(owner.get(path))["messages"][1]
    assert answer["text"] == ""
    assert (answer["state"], answer["error"]) == ("stopped", "stopped")
    assert len(model.requests) == 1


def test_a_stopped_question_does_not_make_another_model_turn(owner, base, home, model):
    chat = ok(owner.post(f"{base}/conversations", json={"language": "de", "text": "LDL?"}))["id"]
    path = f"{base}/conversations/{chat}"
    task_id = ok(owner.get(path))["messages"][1]["task_id"]

    def stop_and_calculate(_body):
        ok(owner.post(f"/api/tasks/{task_id}/stop"))
        return "CALC x = [R1] / [R2]"

    model.otherwise = stop_and_calculate
    home.work()
    assert len(model.requests) == 1
    answer = ok(owner.get(path))["messages"][1]
    assert answer["text"] == "" and answer["state"] == "stopped"


def test_a_stopped_text_does_not_make_a_rewrite_turn(owner, base, home, model):
    calls = 0

    def stop_and_bad(_body):
        nonlocal calls
        calls += 1
        if calls == 1:
            task = ok(owner.get("/api/tasks"))["tasks"][0]
            ok(owner.post(f"/api/tasks/{task['id']}/stop"))
            return "Dein LDL ist 999."
        return "Dein LDL ist zu hoch."

    model.otherwise = stop_and_bad
    ok(write(owner, base, "interpretation", key="ldl_cholesterol"))
    home.work()
    assert len(model.requests) == 1
    task = ok(owner.get("/api/tasks"))["tasks"][0]
    assert (task["state"], task["error"]) == ("stopped", "stopped")
    assert ("interpretation", "ldl_cholesterol") not in texts(owner, base)


def test_deleting_conversation_stops_its_question(owner, base, model):
    chat = ok(owner.post(f"{base}/conversations", json={"language": "de", "text": "LDL?"}))["id"]
    path = f"{base}/conversations/{chat}"
    task_id = ok(owner.get(path))["messages"][1]["task_id"]
    ok(owner.delete(path))
    task = ok(owner.get("/api/tasks"))["tasks"][0]
    assert (task["id"], task["state"]) == (task_id, "stopped")


def test_an_orphaned_question_cannot_use_a_reused_message_id(owner, base, family, home, model):
    chat_a = ok(owner.post(f"{base}/conversations", json={"language": "de", "text": "A"}))["id"]
    path_a = f"{base}/conversations/{chat_a}"
    before = ok(owner.get(path_a))["messages"]
    task_a = before[1]["task_id"]
    ok(owner.delete(path_a))

    stranger = family["stranger"]
    person_b = ok(stranger.post("/api/people", json={"name": "Robin Sample"}))["id"]
    base_b = f"/api/people/{person_b}"
    chat_b = ok(stranger.post(f"{base_b}/conversations",
                              json={"language": "de", "text": "B"}))["id"]
    path_b = f"{base_b}/conversations/{chat_b}"
    after = ok(stranger.get(path_b))["messages"]
    assert [one["id"] for one in after] == [one["id"] for one in before]
    task_b = after[1]["task_id"]
    ok(stranger.post(f"/api/tasks/{task_b}/stop"))

    # Simulate an orphan left by an older version, with its original payload.
    with home.app.state.database.write() as db:
        task = db.get(tasks.Task, task_a)
        task.state, task.stop = "waiting", False
        task.payload = {"message": before[1]["id"], "language": "de"}
        task.error, task.outcome, task.finished_at = None, None, None
        db.commit()

    model.otherwise = "Diese Antwort gehoert nicht zu B."
    home.work()
    found = ok(stranger.get(path_b))["messages"][1]
    assert found["text"] == "" and found["task_id"] == task_b
    assert model.requests == []


def test_a_stopped_task_is_not_finished_as_done(home, owner, family):
    account_id = ok(owner.get("/api/me"))["id"]
    with home.app.state.database.write() as db:
        task = tasks.add(db, "question", account_id, family["person"])
        task.state, task.stop = "running", True
        db.commit()
        task_id = task.id
    worker = TaskWorker(home.app.state.database)
    run = Run(worker, task_id)
    run.kind = "question"
    worker._finish(run, "done", outcome={"written": 1})
    with home.app.state.database.read() as db:
        found = db.get(tasks.Task, task_id)
        assert (found.state, found.error, found.outcome) == ("stopped", "stopped", None)
        assert found.finished_at is not None


def test_start_does_not_restart_a_stopped_task(home, owner, family):
    account_id = ok(owner.get("/api/me"))["id"]
    with home.app.state.database.write() as db:
        stopped = tasks.add(db, "question", account_id, family["person"])
        interrupted = tasks.add(db, "question", account_id, family["person"])
        stopped.state, stopped.stop = "running", True
        interrupted.state = "running"
        db.commit()
        stopped_id, interrupted_id = stopped.id, interrupted.id
    tasks.Worker(home.app.state.database, enabled=False).start()
    with home.app.state.database.read() as db:
        assert db.get(tasks.Task, stopped_id).state == "stopped"
        assert db.get(tasks.Task, interrupted_id).state == "waiting"


def ask(client, base, home, text, **more):
    chat = ok(client.post(f"{base}/conversations", json={
        "language": "de", "text": text, **more}))["id"]
    home.work()
    return ok(client.get(f"{base}/conversations/{chat}"))["messages"][1]


def told(model):
    """Everything that the model knew when it answered."""
    return model.requests[-1]["messages"][0]["content"]


def test_the_app_calculates_the_bmi(owner, base, home, model):
    ok(owner.patch(base, json={"height_cm": 186}))
    ok(owner.post(f"{base}/weight", json={"day": "2026-12-01", "value": "105", "unit": "kg"}))
    model.otherwise = "Dein BMI ist 30,4. Das zählt als starkes Übergewicht."
    answer = ask(owner, base, home, "Wie ist mein BMI?")
    assert answer["text"] == model.otherwise
    assert "BMI: 30,4 kg/m², calculated by the app" in told(model)
    assert "For adults this counts as obesity." in told(model)
    # The other texts know it as well.
    ok(write(owner, base, "overall"))
    home.work()
    assert "BMI: 30,4 kg/m²" in asked(model)


def test_the_model_names_a_formula_and_the_app_does_the_maths(owner, base, home, model):
    add(owner, base, "hdl_cholesterol", "42", "mg/dl", ">40", day="2026-11-02")
    model.answers = ["CALC LDL/HDL = [R2] / [R3] = 7", "Das Verhältnis ist 4,00 [R2, R3]."]
    answer = ask(owner, base, home, "Wie ist das Verhältnis von LDL zu HDL?")
    assert "LDL/HDL = 168 mg/dl [R2] / 42 mg/dl [R3] = 4,00" in (
        model.requests[1]["messages"][-1]["content"])
    assert answer["text"] == ("Das Verhältnis ist 4,00 [1, 2].\nVon der App berechnet: "
                              "LDL/HDL = 168 mg/dl [1] / 42 mg/dl [2] = 4,00")
    assert len(answer["sources"]) == 2
    # A number that it worked out itself is sent back, and then calculated by the app.
    model.answers = ["Das Verhältnis ist 3,9.", "CALC LDL/HDL = [R2] / [R3]",
                     "Das Verhältnis ist 4 zu 1."]
    assert "= 4,00" in ask(owner, base, home, "Und?")["text"]
    # A formula cannot bring in a value that nobody measured.
    model.answers = ["CALC HOMA-IR = 98 * 12 / 405"]
    model.otherwise = "Dein HOMA-IR ist 2,90."
    failed = ask(owner, base, home, "Wie ist mein HOMA-IR?")
    assert failed["error"] == "numbers_wrong"
    assert "it uses no value of this person" in str(model.requests[-1]["messages"])


def test_general_knowledge_is_marked_and_no_fact(owner, base, home, model):
    model.answers = ["LDL ist hoch [R2]. Ein übliches Ziel ist niedriger {unter 100 mg/dl}."]
    chat = ok(owner.post(f"{base}/conversations", json={"language": "de", "text": "LDL?"}))["id"]
    home.work()
    path = f"{base}/conversations/{chat}"
    assert ok(owner.get(path))["messages"][1]["text"] == (
        "LDL ist hoch [1]. Ein übliches Ziel ist niedriger {unter 100 mg/dl}.")
    assert model.requests[-1]["temperature"] > 0.1
    # It said so itself, but nobody measured it.
    model.otherwise = "Dein LDL war 100 mg/dl."
    ok(owner.post(path, json={"language": "de", "text": "Und?"}))
    home.work()
    assert ok(owner.get(path))["messages"][3]["error"] == "numbers_wrong"


@pytest.mark.parametrize("text", [
    "Nimm {20 mg} am Tag.", "Nimm {5} mg.", "Nimm {2 Tabletten}.", "Nimm {1 mg/kg}.",
    "Vitamin D {1000 IE} hilft.", "Dein LDL {168 mg/dl [R2]} ist hoch.",
])
def test_braces_are_no_way_around_the_rules(owner, base, home, model, text):
    model.otherwise = text
    assert ask(owner, base, home, "Was tun?")["error"] == "numbers_wrong"


def test_formulas_without_end_are_no_answer(owner, base, home, model):
    count = len(model.requests)
    replies = iter(range(1, 100))
    model.otherwise = lambda _body: f"CALC x = [R1] * {next(replies)}"
    assert ask(owner, base, home, "LDL?")["error"] == "numbers_wrong"
    assert len(model.requests) - count == 4


def test_common_values_come_from_one_sample(owner, base, home, model):
    model.otherwise = "Ja."
    add(owner, base, "total_cholesterol", "240", "mg/dl", "<200", day="2026-11-02")
    add(owner, base, "hdl_cholesterol", "50", "mg/dl", ">40", day="2026-10-01")
    ask(owner, base, home, "Frage?")
    assert "- Non-HDL" not in told(model)
    add(owner, base, "hdl_cholesterol", "42", "mg/dl", ">40", day="2026-11-02")
    for marker, value, unit in (("ast", "40", "U/l"), ("alt", "25", "U/l"),
                                ("platelets", "184", "10³/µl")):
        add(owner, base, marker, value, unit, day="2026-11-02")
    ask(owner, base, home, "Frage?")
    assert re.search(r"- Non-HDL, 02\.11\.2026: 198 mg/dl \(from \[R\d+\], \[R\d+\]\)", told(model))
    assert "- FIB-4, 02.11.2026: 2,00 (from" in told(model)
    # The laboratory did it itself.
    add(owner, base, "non_hdl_cholesterol", "198", "mg/dl", day="2026-11-02")
    ask(owner, base, home, "Frage?")
    assert "- Non-HDL," not in told(model)


def test_the_assistant_knows_findings_and_the_whole_profile(owner, base, home, model):
    ok(owner.patch(base, json={"height_cm": 170,
                               "context": "Hashimoto, nimmt L-Thyroxin. Vater mit Diabetes."}))
    ok(owner.post(f"{base}/weight", json={"day": "2026-12-01", "value": "60", "unit": "kg"}))
    for title, area, follow in (("Leichte Fettleber", "liver", "none"),
                                ("Zyste in der Niere", "kidneys", "needed")):
        ok(owner.post(f"{base}/findings", json={
            "title": title, "quote": f"Sono: {title}.", "date": "2026-10-05", "area": area,
            "follow_up": follow, "note": "Seit Jahren bekannt"}))
    model.otherwise = "Die Fettleber [F1] passt zum LDL [R2]."
    answer = ask(owner, base, home, "Hängt etwas zusammen?")
    for part in ("Age: 46 years", "Sex: female", "Height: 170 cm", "Weight: 60 kg",
                 "BMI: 20,8", "Hashimoto, nimmt L-Thyroxin. Vater mit Diabetes.",
                 '05.10.2026: Leichte Fettleber ("Sono: Leichte Fettleber."), no follow-up open',
                 "Zyste in der Niere", "Seit Jahren bekannt"):
        assert part in told(model)
    finding = re.search(r"\[(F\d)\] 05\.10\.2026: Leichte", told(model))[1]
    ids = {f"finding:{one['id']}" for one in ok(owner.get(f"{base}/results"))["findings"]}
    assert finding and answer["text"] == "Die Fettleber [1] passt zum LDL [2]."
    assert answer["sources"][0] in ids and answer["sources"][1] not in ids
    # With one area, the profile stays, and only its findings are used.
    model.otherwise = "Ja."
    ask(owner, base, home, "Leber?", areas=["liver"])
    assert "Leichte Fettleber" in told(model) and "Hashimoto" in told(model)
    assert "Zyste" not in told(model)


def test_assistant_with_little_room(owner, base, home, model):
    for month in range(1, 10):
        ok(owner.post(f"{base}/results", json={
            "marker_id": "ldl_cholesterol", "name": "LDL", "value": str(100 + month),
            "unit": "mg/dl", "range": "", "date": f"2025-0{month}-01"}))
    model.otherwise = "Ja."
    seen = []
    for context in (0, 2048):
        with home.app.state.database.write() as db:
            save_model(db, home.app.state.database.folder, dataclasses.replace(
                load_model(db), context=context))
            db.commit()
        ok(owner.post(f"{base}/conversations", json={
            "language": "de", "text": "Wie ist mein LDL? " * 50}))
        home.work()
        seen.append(model.requests[-1]["messages"][0]["content"])
    assert "101 mg/dl" in seen[0] and "older results are not shown" not in seen[0]
    assert "101 mg/dl" not in seen[1] and "older results are not shown" in seen[1]
    assert "168" in seen[1]  # the newest one always stays


def test_the_history_alternates(owner, base, home, model):
    """Some models refuse two questions in a row, or a history that begins with an answer."""
    def ask(text: str) -> list[tuple[str, str]]:
        path = f"{base}/conversations" + (f"/{chat[0]}" if chat else "")
        found = ok(owner.post(path, json={"language": "de", "text": text}))
        chat.append(chat[0] if chat else found["id"])
        home.work()
        return [(one["role"], one["content"]) for one in model.requests[-1]["messages"][1:]]

    chat: list[str] = []
    model.otherwise = "Dein LDL ist 999."
    ask("Erste Frage?")  # its answer has a mistake and is not shown
    model.otherwise = "Ja."
    assert ask("Zweite Frage?") == [("user", "Erste Frage?\n\nZweite Frage?")]
    assert ask("Dritte Frage?") == [
        ("user", "Erste Frage?\n\nZweite Frage?"), ("assistant", "Ja."), ("user", "Dritte Frage?")]
    for number in range(4):
        sent = ask(f"Frage {number}?")
        assert [role for role, _text in sent] == ["user", "assistant"] * (len(sent) // 2) + ["user"]


def talk(client, base, home, questions: list[str]) -> list[dict]:
    """One conversation. All of its messages at the end."""
    path = f"{base}/conversations"
    for number, text in enumerate(questions):
        found = ok(client.post(path, json={"language": "de", "text": text}))
        home.work()
        if number == 0:
            path += f"/{found['id']}"
    return ok(client.get(path))["messages"]


def set_context(home, context: int) -> None:
    with home.app.state.database.write() as db:
        save_model(db, home.app.state.database.folder, dataclasses.replace(
            load_model(db), context=context))
        db.commit()


def test_a_whole_conversation_is_remembered(owner, base, home, model):
    set_context(home, 32768)
    model.otherwise = "Ja, das kann sein."
    messages = talk(owner, base, home, ["Ich habe oft Kopfschmerzen.",
                                        *(f"Frage {number}?" for number in range(12))])
    sent = model.requests[-1]["messages"]
    assert sent[1]["content"] == "Ich habe oft Kopfschmerzen." and len(sent) == 26
    assert "EARLIER IN THIS CONVERSATION" not in sent[0]["content"]
    assert all(one["forgotten"] is None for one in messages)


def test_own_words_stay_longer_than_answers(owner, base, home, model):
    set_context(home, 16384)
    model.otherwise = "Das kann viele Gründe haben. " * 100
    messages = talk(owner, base, home, ["Ich habe oft Kopfschmerzen.",
                                        *(f"Frage {number}?" for number in range(12))])
    system, *sent = model.requests[-1]["messages"]
    assert "- Ich habe oft Kopfschmerzen.\n- Frage 0?" in system["content"]
    assert "Kopfschmerzen" not in str(sent)
    assert sent[0]["role"] == "user" and sent[-1]["content"] == "Frage 11?"
    answers = 12 - (len(sent) - 1) // 2
    assert 0 < answers < 12
    assert messages[-1]["forgotten"] == {"questions": 0, "answers": answers}
    assert messages[1]["forgotten"] is None
    # The facts are still there.
    assert "168 mg/dl" in system["content"]


def test_what_is_left_out_of_a_conversation():
    history = [(role, f"{role} {letter} " + "word " * 60) for letter in "abcdef"
               for role in ("user", "assistant")]
    seen = [assistant.remembered(history, room) for room in range(0, 2000, 10)]
    assert seen[0].recent == history[-2:] and not seen[0].own
    assert seen[0].forgotten == {"questions": 5, "answers": 5}
    assert "(left out)" in seen[0].text()
    assert seen[-1] == assistant.Memory([], history, None) and seen[-1].text() == ""
    for one in seen:
        # Nothing is missing in the middle, and only the oldest is.
        assert one.recent == history[-len(one.recent):] and one.recent[0][0] == "user"
        questions = [text for role, text in history if role == "user"]
        assert one.said() == questions[::-1][:len(one.said())]
        if one.forgotten:
            assert len(one.said()) == 6 - one.forgotten["questions"]
            assert len(one.recent) // 2 == 6 - one.forgotten["answers"]
    known = [len(one.said()) + len(one.recent) for one in seen]
    assert known == sorted(known)  # more room is never worse
    assert assistant.remembered([], 0) == assistant.Memory([], [], None)
    # However long the last exchange is, nothing before it was forgotten.
    assert assistant.remembered(history[:2], -500).forgotten is None


def test_without_a_known_context_a_conversation_stays_small(owner, base, home, model):
    model.otherwise = "Das kann viele Gründe haben. " * 100
    talk(owner, base, home, [f"Frage {number}?" for number in range(12)])
    sent = model.requests[-1]["messages"]
    assert llm.tokens(sent) < assistant.CAREFUL_CONTEXT // 2
    assert "- Frage 0?" in sent[0]["content"]


def test_assistant_tries_again(owner, base, home, model):
    model.otherwise = "Dein LDL ist 999."
    chat = ok(owner.post(f"{base}/conversations", json={"language": "de", "text": "LDL?"}))["id"]
    home.work()
    path = f"{base}/conversations/{chat}"
    failed = ok(owner.get(path))["messages"][1]
    assert (failed["state"], failed["error"], failed["text"]) == ("failed", "numbers_wrong", "")
    model.otherwise = "Dein LDL ist zu hoch."
    ok(owner.post(f"{path}/again", json={"language": "de"}))
    home.work()
    assert [one["text"] for one in ok(owner.get(path))["messages"]] == [
        "LDL?", "Dein LDL ist zu hoch."]


def test_nothing_starts_without_a_model(owner, base):
    refused(write(owner, base, "overall"), 409, "not_configured")
    refused(owner.post(f"{base}/conversations", json={"language": "de", "text": "Hallo"}),
            409, "not_configured")


# Settings


def settings_of(admin, **more):
    return admin.put("/api/admin/model", json={"url": "", "model": "sample-model", **more})


def test_settings_and_key(family, home, model):
    admin = family["admin"]
    model.key = "invented-key"
    refused(admin.get("/api/admin/model/list"), 502, "model_list")
    ok(settings_of(admin, url=model.url.removesuffix("/v1"), key="invented-key"))
    assert [one["id"] for one in ok(admin.get("/api/admin/model/list"))] == [
        "sample-model", "second-model"]
    found = ok(admin.get("/api/admin/model"))
    assert found["has_key"] and "invented-key" not in str(found) and not found["cloud"]
    ok(settings_of(admin, url=model.url, read_twice=True))
    with home.app.state.database.read() as db:
        assert load_model(db).key  # kept for the same address
    ok(settings_of(admin, url="http://192.168.1.99:8080"))
    assert not ok(admin.get("/api/admin/model"))["has_key"]


def test_cloud_needs_a_confirmation(family):
    address = "https://api.example.com/v1"
    refused(settings_of(family["admin"], url=address), 409, "cloud_unconfirmed")
    ok(settings_of(family["admin"], url=address, cloud_confirmed=True))
    assert ok(family["admin"].get("/api/admin/model"))["cloud"]


def test_connection_test(family, home, model):
    from fake_model import copied

    from blutbild_buddy import samples

    admin = family["admin"]
    model.refuse = ("json_schema", "chat_template_kwargs")
    model.answers = [(400, "x"), "Heart."]
    pages = {"4,3": copied(samples.SHORT)}
    replies = iter(["Heart.", "4,3 mmol/l", pages["4,3"], copied(samples.BLOOD)])
    model.answers, model.otherwise = [], lambda _body: next(replies)
    ok(admin.post("/api/admin/model/test"))
    home.work()
    found = ok(admin.get("/api/admin/model"))
    assert [(one["step"], one["state"]) for one in found["test"]["outcome"]["steps"]] == [
        (step, "ok") for step in ("reach", "sign_in", "model", "answer", "image", "structure",
                                  "page")]
    assert (found["tested"], found["answers"]) == (True, "json")
    model.otherwise = lambda body: ("Heart." if isinstance(body["messages"][1]["content"], str)
                                    else (400, "image input is not supported"))
    ok(admin.post("/api/admin/model/test"))
    home.work()
    steps = ok(admin.get("/api/admin/model"))["test"]["outcome"]["steps"]
    assert (steps[-1]["step"], steps[-1]["error"]) == ("image", "no_images")
    model.close()
    ok(admin.post("/api/admin/model/test"))
    home.work()
    steps = ok(admin.get("/api/admin/model"))["test"]["outcome"]["steps"]
    assert (steps[-1]["step"], steps[-1]["error"]) == ("reach", "unreachable")


def test_the_test_finds_the_context_length(family, home, model):
    admin = family["admin"]

    def tested() -> dict:
        ok(admin.post("/api/admin/model/test"))
        home.work()
        return ok(admin.get("/api/admin/model"))

    def used() -> int:
        with home.app.state.database.read() as db:
            return load_model(db).room

    model.models = [{"id": "sample-model", "max_model_len": 40960}, "second-model"]
    found = tested()
    assert (found["context"], found["context_found"], used()) == (0, 40960, 40960)
    same = {name: found[name] for name in ("url", "model")}
    ok(admin.put("/api/admin/model", json={**same, "context": 20480}))
    assert used() == 20480  # what an admin entered counts
    # The other model does not say it, so it is not known for both.
    ok(admin.put("/api/admin/model", json={**same, "text_model": "second-model"}))
    assert used() == 0
    assert tested()["context_found"] == 0
    ok(admin.put("/api/admin/model", json=same))
    assert tested()["context_found"] == 40960
    model.close()  # a computer that is off says nothing about it
    assert tested()["context_found"] == 40960


def test_the_levels_of_the_model_and_the_chosen_one(family, home, model):
    admin = family["admin"]
    model.models = [
        {"id": "sample-model", "reasoning": {
            "supported_efforts": ["xhigh", "low", "none"], "default_effort": "xhigh"}},
        "second-model"]
    ok(settings_of(admin, url=model.url, effort="low"))
    assert ok(admin.get("/api/admin/model/list")) == [
        {"id": "sample-model", "efforts": ["xhigh", "low", "none"], "default_effort": "xhigh"},
        {"id": "second-model", "efforts": None, "default_effort": ""}]
    assert ok(admin.get("/api/admin/model"))["effort"] == "low"
    refused(settings_of(admin, url=model.url, effort="a lot"), 422, "invalid")
    with home.app.state.database.read() as db:
        assert load_model(db).effort == "low"
    run = Run(TaskWorker(home.app.state.database), "")
    # Only for texts. A page is copied, not thought about.
    assert (run.client(writing=True).effort, run.client().effort) == ("low", "")


def test_the_test_says_if_the_level_is_refused(family, home, model):
    from fake_model import Cut, copied

    from blutbild_buddy import samples

    admin = family["admin"]

    def tested(text_model="", last="Heart.", **settings) -> tuple:
        ok(settings_of(admin, url=model.url, text_model=text_model, **settings))
        model.answers = ["Heart.", "4,3 mmol/l", copied(samples.SHORT), copied(samples.BLOOD), last]
        ok(admin.post("/api/admin/model/test"))
        home.work()
        found = ok(admin.get("/api/admin/model"))
        step = found["test"]["outcome"]["steps"][-1]
        return step["step"], step.get("error"), found["tested"]

    assert tested() == ("page", None, True)  # nothing was chosen
    assert tested(effort="high") == ("level", None, True)
    assert tested(effort="high", last=Cut("")) == ("level", None, True)
    model.refuse = ("reasoning_effort",)
    assert tested(effort="high") == ("level", "level_refused", True)
    assert tested("missing", effort="high") == ("level", "model_unknown", False)


def test_comparison(family, home, model):
    from fake_model import copied

    from blutbild_buddy import samples

    admin = family["admin"]
    good = [copied(one) for one in samples.ALL]
    worse = [copied(one) for one in samples.ALL]
    worse[0]["rows"][0]["values"][0]["text"] = "64,2"
    model.answers = good + worse
    ok(admin.post("/api/admin/model/compare", json={"models": ["sample-model", "second-model"]}))
    home.work()
    found = ok(admin.get("/api/admin/model"))["comparison"]["outcome"]["models"]
    assert [one["values"] for one in found] == [found[0]["total"], found[0]["total"] - 1]
    assert found[0]["ranges"] == found[0]["units"] == found[0]["total"] == 31


def test_admins_see_tasks_but_not_for_whom(owner, base, family, home, model):
    ok(write(owner, base, "overall"))
    task = ok(family["admin"].get("/api/admin/tasks"))[0]
    assert (task["account"], task["kind"], task["person_id"], task["person"]) == (
        "Olga", "texts", None, None)
    refused(family["stranger"].post(f"/api/tasks/{task['id']}/stop"), 404, "not_found")
    ok(family["admin"].post(f"/api/tasks/{task['id']}/stop"))
    assert ok(owner.get("/api/tasks"))["tasks"][0]["state"] == "stopped"


def test_a_crash_is_tried_again_but_not_forever(owner, base, home, model):
    ok(write(owner, base, "overall"))
    worker = home.app.state.worker
    for attempt in range(tasks.CRASHES):
        with home.app.state.database.write() as db:
            task = db.query(tasks.Task).one()
            assert task.state == "waiting" and task.attempts == attempt
            task.state = "running"
            db.commit()
        worker._clean_up()
    found = ok(owner.get("/api/tasks"))["tasks"][0]
    assert (found["state"], found["error"]) == ("failed", "crashed")


def test_settings_from_the_environment(home, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "http://gaming-pc:8080/")
    monkeypatch.setenv("LLM_MODEL", "sample")
    with home.app.state.database.read() as db:
        found = load_model(db)
    assert found.ready and dataclasses.asdict(found)["url"] == "http://gaming-pc:8080/v1"


def test_the_key_from_the_environment_stays_with_its_address(home, admin, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "http://gaming-pc:8080")
    monkeypatch.setenv("LLM_MODEL", "sample")
    monkeypatch.setenv("LLM_API_KEY", "invented-key")

    def key():
        with home.app.state.database.read() as db:
            return decrypt(home.folder, load_model(db).key)

    assert key() == "invented-key" and ok(admin.get("/api/admin/model"))["has_key"]
    body = {"url": "http://gaming-pc:8080", "model": "another"}
    ok(admin.put("/api/admin/model", json=body))
    assert key() == "invented-key"
    ok(admin.put("/api/admin/model", json=body | {"url": "http://other-pc:8080"}))
    assert key() == "" and not ok(admin.get("/api/admin/model"))["has_key"]
    ok(admin.put("/api/admin/model", json=body))
    assert key() == ""  # it does not come back by itself


def test_a_key_without_an_address_is_for_the_first_one(home, admin, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "invented-key")
    ok(admin.put("/api/admin/model", json={"url": "http://gaming-pc:8080"}))
    monkeypatch.delenv("LLM_API_KEY")  # only needed for the first launch
    with home.app.state.database.read() as db:
        saved = load_model(db).key
    assert saved != "invented-key" and decrypt(home.folder, saved) == "invented-key"


def test_an_emptied_key_stays_empty(home, admin, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "http://gaming-pc:8080")
    monkeypatch.setenv("LLM_API_KEY", "invented-key")
    ok(admin.put("/api/admin/model", json={"url": "http://gaming-pc:8080", "key": ""}))
    with home.app.state.database.read() as db:
        assert decrypt(home.folder, load_model(db).key) == ""


def test_units_that_cannot_be_converted_are_compared_on_their_own(owner, base, home, model):
    for day, percent, cells in (("2025-11-02", "50", "4"), ("2026-11-02", "60", "4")):
        add(owner, base, "neutrophils", percent, "%", "42-77", day=day)
        add(owner, base, "neutrophils", cells, "10³/µl", "1,5-7,7", day=day)
    model.otherwise = "Alles ist im Bereich."
    ok(write(owner, base, "interpretation", key="neutrophils"))
    home.work()
    facts = str(model.requests[-1]["messages"])
    assert "The newest result in % is 20% higher than the one before." in facts
    assert "The newest result in 10³/µl is the same as the one before." in facts
