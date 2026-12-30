"""The language model copies readings from home out of files that the rules cannot read."""

import io
import json

import pytest
from conftest import my_id, ok, refused
from fake_model import Cut
from PIL import Image
from test_pressure import pdf

from blutbild_buddy import home_files, llm_readings
from blutbild_buddy.models import Task
from blutbild_buddy.worker import QUICK_TRIES

WIDE = "Gewicht im März;01.03.2026;02.03.2026;03.03.2026\nmorgens;82,4;82,1;81,9\n".encode()
KINDS = {"pressure": "readings", "glucose": "glucose", "weight": "weight"}


def picture(size=(800, 1000)) -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", size, "white").save(stream, "JPEG")
    return stream.getvalue()


def one(day="", line=0, **cells):
    return {"line": line, "day": day, "time": "", "note": "", "unsure": False} | cells


def answer(*rows):
    return json.dumps({"readings": list(rows)})


def ask(home, owner, base, table, content, name="list.txt"):
    task = ok(owner.post(f"{base}/tables/copy?table={table}&name={name}", content=content))["task"]
    home.work()
    return task, next(each for each in ok(owner.get("/api/tasks"))["tasks"] if each["id"] == task)


def folders(home):
    folder = home.folder.readings
    return [each.name for each in folder.iterdir()] if folder.exists() else []


@pytest.fixture
def place(family):
    return family["owner"], f"/api/people/{family['person']}"


def checked(kind, text, *rows):
    lines = text.splitlines()
    found, used = llm_readings.check(kind, lines, 1, len(lines), [
        llm_readings._Reading(**each) for each in rows])
    return [(row["line"], row["doubts"]) for row in found], used


def test_one_column_per_day(home, place, model):
    owner, base = place
    model.answers = [answer(one("01.03.2026", 2, value="82,4", unit="kg"),
                            one("02.03.2026", 2, value="82,1", unit="kg"),
                            one("03.03.2026", 2, value="81,9", unit="kg"))]
    task, found = ask(home, owner, base, "weight", WIDE, "waage.csv")
    assert (found["state"], found["outcome"]) == ("done", {"table": "weight", "count": 3})
    asked = model.requests[0]["messages"]
    assert "body weight readings" in asked[0]["content"]
    assert "2: morgens;82,4;82,1;81,9" in asked[1]["content"]
    seen = ok(owner.get(f"{base}/tables/copy/{task}"))
    assert seen["name"] == "waage.csv" and seen["left_count"] == 0
    assert [(row["cells"]["value"], row["doubts"]) for row in seen["rows"]] == [
        ("82,4", []), ("82,1", []), ("81,9", [])]
    # Nothing is saved yet. The checked rows go through the same rules as every other table.
    assert ok(owner.get(f"{base}/weight"))["count"] == 0
    rows = [["Date", "Time", "Weight", "Unit", "Note"]] + [
        list(row["cells"].values()) for row in seen["rows"]]
    address = "columns=date,time,value,unit,note&name=waage.csv"
    preview = ok(owner.post(f"{base}/weight/preview?{address}", json={"rows": rows}))
    assert (preview["kind"], preview["new"], preview["problem_count"]) == ("copied", 3, 0)
    ok(owner.post(f"{base}/weight/import?{address}", json={"rows": rows}))
    assert ok(owner.get(f"{base}/weight"))["files"][0]["name"] == "waage.csv"
    refused(owner.post(f"{base}/weight/import?{address}", json={"rows": rows}), 409,
            "readings_known")
    # The copy is gone afterwards.
    assert folders(home) == [task]
    ok(owner.delete(f"{base}/tables/copy/{task}"))
    assert folders(home) == []
    refused(owner.get(f"{base}/tables/copy/{task}"), 404, "not_found")


@pytest.mark.parametrize(("kind", "head", "row", "count"), [
    ("pressure", ["Date", "Time", "Systolic", "Diastolic", "Pulse", "Irregular", "Note"],
     ["5.3.2026", "morning", "128", "82", "64", "yes", "Puls, Zeit; Datum"], 1),
    ("glucose", ["Date", "Time", "Glucose", "Unit", "Context", "Note"],
     ["5.3.2026", "07:30", "110", "mg/dl", "fasting", "a,b,c,d,e,f,g"], 1),
    ("glucose", ["Date", "Time", "Glucose", "Unit", "Context", "Note"],
     ["5.3.2026", "07:30", "110", "", "", ""], 0)])
def test_checked_rows_follow_the_rules_of_each_table(place, kind, head, row, count):
    owner, base = place
    columns = {"pressure": "date,time,systolic,diastolic,pulse,irregular,note",
               "glucose": "date,time,value,unit,context,note"}[kind]
    seen = ok(owner.post(f"{base}/{KINDS[kind]}/preview?columns={columns}",
                         json={"rows": [head, row]}))
    assert (seen["new"], seen["problem_count"]) == (count, 1 - count)
    if count:
        example = seen["examples"][0]
        assert example["day"] == "2026-03-05" and example["note"] == row[-1]
        if kind == "pressure":
            assert (example["part"], example["irregular"], example["time"]) == (
                "morning", True, None)
    else:
        assert (seen["problems"][0]["row"], seen["problems"][0]["code"]) == (2, "unit")


def test_broken_rows_are_refused(place):
    owner, base = place
    for body in ({"rows": [["a"] * 11]}, {"rows": [["a" * 201]]}, {"rows": "x"}, {}):
        for page in KINDS.values():
            refused(owner.post(f"{base}/{page}/preview", json=body), 422, "invalid")


def test_a_photo_is_read_twice(home, place, model):
    owner, base = place
    same = one("5.3.", systolic="128", diastolic="82", pulse="64", time="7:30")
    model.answers = [
        answer(same, one("6.3.", systolic="131", diastolic="85", pulse="", time="abends")),
        answer(same, one("6.3.", systolic="137", diastolic="85", pulse=""),
               one("7.3.", systolic="125", diastolic="80", pulse="60", unsure=True))]
    task, found = ask(home, owner, base, "pressure", picture(), "zettel.jpg")
    assert found["outcome"] == {"table": "pressure", "count": 3}
    for request in model.requests:
        text, image = request["messages"][1]["content"]
        assert text["type"] == "text" and image["type"] == "image_url"
    assert len(model.requests) == 2
    seen = ok(owner.get(f"{base}/tables/copy/{task}"))
    assert seen["pages"] == 1 and seen["left"] == []
    first, second, third = seen["rows"]
    assert first["doubts"] == [] and first["cells"]["time"] == "07:30" and first["page"] == 1
    assert "differs" in second["doubts"] and second["other"]["systolic"] == "137"
    assert third["doubts"] == ["unsure", "once"]
    page = owner.get(f"{base}/tables/copy/{task}/pages/1")
    assert page.headers["content-type"] == "image/jpeg" and page.content[:2] == b"\xff\xd8"
    refused(owner.get(f"{base}/tables/copy/{task}/pages/2"), 404, "not_found")
    # The original with the place of the photo in it is not kept.
    assert not home_files.original(home_files.folder_of(home.folder, task))


def test_a_scanned_pdf_is_read_like_a_photo(home, place, model):
    owner, base = place
    row = one("05.03.2026", value="110", unit="mg/dl", context="fasting")
    model.answers = [answer(row), answer(row)]
    _task, found = ask(home, owner, base, "glucose", pdf((40, 800, "x")), "scan.pdf")
    assert found["outcome"] == {"table": "glucose", "count": 1}
    assert model.requests[0]["messages"][1]["content"][1]["type"] == "image_url"


def test_values_and_dates_have_to_stand_in_the_text():
    text = "Meine Werte\n05.03.2026 82,4\n06.03.2026 82,1\n07.03.2026 81,9"
    found, used = checked(
        "weight", text, one("05.03.2026", 2, value="82,4"), one("2026-03-06", 3, value="82,1"),
        one("07.03.2026", 4, value="88,8"), one("08.03.2026", 4, value="81,9"))
    assert found == [(2, []), (3, []), (0, ["value"]), (4, ["day"])]
    assert used == {2, 3, 4}
    # Counted wrong by one line, the same reading twice, and one value for two days.
    found, _used = checked(
        "weight", text, one("05.03.2026", 1, value="82,4"), one("05.03.2026", 2, value="82,4"),
        one("06.03.2026", 2, value="82,4"))
    assert found == [(2, []), (2, ["value", "day"])]


def test_dates_that_stand_above_or_apart():
    text = ("März 2026\nMo 2.\n7:30 128/82 64\n19:10 131/85 70\nDi 3.\n8:00 125/80 61")
    found, _used = checked(
        "pressure", text,
        one("2. März 2026", 3, time="7:30", systolic="128", diastolic="82", pulse="64"),
        one("3. März 2026", 6, time="9:00", systolic="125", diastolic="80", pulse="61"))
    assert found[1][1][-1] == "time"
    text = "02.03.2026\n7:30 128/82\n19:10 131/85\n03.03.2026\n8:00 125/80"
    found, _used = checked(
        "pressure", text,
        one("02.03.2026", 3, time="7:10 pm", systolic="131", diastolic="85"),
        one("02.03.2026", 5, time="8:00", systolic="125", diastolic="80"))
    assert found == [(3, ["time"]), (5, ["day"])]
    found, _used = checked("weight", "März 2026\n2. 82,4\n3. 82,1",
                           one("2. März 2026", 2, value="82,4"), one("4. März 2026", 3,
                                                                     value="82,1"))
    assert found == [(2, []), (3, ["day"])]


def test_an_order_that_only_the_app_may_decide():
    """03/04/2026 written as another date would hide the question which one is the month."""
    found, _used = checked("weight", "03/04/2026 82,4", one("2026-04-03", 1, value="82,4"))
    assert found == [(1, ["day"])]
    found, _used = checked("weight", "03/04/2026 82,4", one("03/04/2026", 1, value="82,4"))
    assert found == [(1, [])]


def test_long_files_are_read_in_parts(home, place, model):
    owner, base = place
    lines = ["Gewicht 2026", "05.03.2026"] + [
        f"um {7 + number // 60:02}:{number % 60:02} Uhr {80 + number / 10:.1f} kg"
        for number in range(100)]

    def reply(body):
        text = body["messages"][1]["content"].split("LINES TO COPY:\n")[1]
        rows = [line.split(": ", 1) for line in text.splitlines()]
        return answer(*(one("05.03.2026", int(number), time=line[3:8], value=line.split()[3],
                            unit="kg")
                        for number, line in rows if line.startswith("um ") and "81.5" not in line))

    model.otherwise = reply
    task, found = ask(home, owner, base, "weight", "\n".join(lines).encode())
    assert found["outcome"]["count"] == 99 and len(model.requests) > 1
    assert "2: 05.03.2026" in model.requests[1]["messages"][1]["content"].split("LINES TO")[0]
    seen = ok(owner.get(f"{base}/tables/copy/{task}"))
    assert all(row["doubts"] == [] for row in seen["rows"])
    # What has no reading is named, so that nothing gets lost quietly.
    assert [line["line"] for line in seen["left"] if "81.5" in line["text"]] == [18]


def test_an_answer_that_was_cut_is_asked_for_in_halves(home, place, model):
    owner, base = place
    model.answers = [Cut('{"readings": ['), answer(one("01.03.2026", 1, value="82,4", unit="kg")),
                     answer(one("02.03.2026", 2, value="82,1", unit="kg"))]
    _task, found = ask(home, owner, base, "weight", b"01.03.2026 82,4\n02.03.2026 82,1")
    assert found["outcome"]["count"] == 2


def test_nothing_found_and_useless_answers(home, place, model):
    owner, base = place
    model.answers = [answer()]
    _task, found = ask(home, owner, base, "weight", b"Hallo Welt")
    assert (found["state"], found["error"]) == ("failed", "readings_none")
    model.answers = ["Sorry.", "Sorry.", answer(one("01.03.2026", 1, value="82,4"))]
    _task, found = ask(home, owner, base, "weight", b"01.03.2026 82,4")
    assert found["state"] == "done"
    model.answers = ["Sorry."] * 3
    _task, found = ask(home, owner, base, "weight", b"01.03.2026 82,4")
    assert (found["state"], found["error"]) == ("failed", "answer_invalid")
    assert len(folders(home)) == 1


def test_what_cannot_be_read_is_refused_at_once(home, place, model):
    owner, base = place
    for content, code in ((b"", "sheet_unknown"), (b"\xd0\xcf\x11\xe0 old", "sheet_old"),
                          (b"a\0b", "sheet_unknown"), (b"%PDF-1.4 broken", "sheet_broken"),
                          (b"12 34 56\n" * 20000, "text_too_long"), (b"1" * 9000, "text_too_long")):
        refused(owner.post(f"{base}/tables/copy?table=weight", content=content), 422, code)
    refused(owner.post(f"{base}/tables/copy?table=other", content=b"x"), 422, "invalid")
    assert folders(home) == []


def test_without_a_language_model(place):
    owner, base = place
    refused(owner.post(f"{base}/tables/copy?table=weight", content=WIDE), 409, "not_configured")


def test_a_damaged_picture(home, place, model):
    owner, base = place
    _task, found = ask(home, owner, base, "weight", b"\xff\xd8\xff broken")
    assert (found["state"], found["error"]) == ("failed", "file_damaged")
    assert folders(home) == []


def test_files_go_if_the_model_fails_each_time(home, place, model):
    owner, base = place
    model.answers = [(503, "Loading model")] * 3
    task = ok(owner.post(f"{base}/tables/copy?table=weight", content=WIDE))["task"]
    with home.app.state.database.write() as db:
        saved = db.get(Task, task)
        saved.payload = saved.payload | {"tried": QUICK_TRIES}
        db.commit()
    home.work()
    found = next(each for each in ok(owner.get("/api/tasks"))["tasks"] if each["id"] == task)
    assert (found["state"], found["error"]) == ("failed", "model_trouble")
    assert folders(home) == []


@pytest.mark.parametrize("change", ["view", "end", "leave", "block"])
def test_files_go_with_the_access_of_who_asked(home, family, place, model, change):
    owner, base = place
    editor = family["editor"]
    ok(editor.post(f"{base}/tables/copy?table=weight", content=WIDE))
    assert len(folders(home)) == 1
    share = f"{base}/shares/{my_id(editor)}"
    if change == "view":
        ok(owner.patch(share, json={"role": "view"}))
    elif change == "end":
        ok(owner.delete(share))
    elif change == "leave":
        ok(editor.post(f"{base}/leave"))
    else:
        ok(family["admin"].put(f"/api/admin/accounts/{my_id(editor)}/blocked",
                               json={"blocked": True}))
    assert folders(home) == []


def test_files_go_with_the_task_and_the_person(home, family, place, model):
    owner, base = place
    task = ok(owner.post(f"{base}/tables/copy?table=weight", content=WIDE))["task"]
    assert folders(home) == [task]
    # Others who may edit do not see what somebody else asked for.
    refused(family["editor"].get(f"{base}/tables/copy/{task}"), 404, "not_found")
    refused(owner.get(f"{base}/tables/copy/{task}"), 404, "not_found")  # not finished
    ok(owner.post(f"/api/tasks/{task}/stop"))
    assert folders(home) == []
    ok(owner.post(f"{base}/tables/copy?table=weight", content=WIDE))
    ok(owner.post(f"{base}/delete", json={"name": "Alex Sample"}))
    assert folders(home) == []
