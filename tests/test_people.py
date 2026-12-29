import pytest
from conftest import my_id, ok, refused

from blutbild_buddy import tasks
from blutbild_buddy.models import Person, Report, Task


def test_profile(family):
    path = f"/api/people/{family['person']}"
    changed = ok(family["editor"].patch(path, json={
        "sex": "female", "height_cm": 170.5, "context": " Invented condition "}))
    assert (changed["sex"], changed["height_cm"], changed["context"]) == (
        "female", 170.5, "Invented condition")
    # Only what was sent changes, and a value can be cleared again.
    ok(family["owner"].patch(path, json={"birth_date": None}))
    person = ok(family["owner"].get(path))
    assert (person["birth_date"], person["sex"], person["name"]) == (None, "female", "Alex Sample")


@pytest.mark.parametrize("body, field", [
    ({"name": " "}, "name"), ({"name": None}, "name"), ({"sex": "x"}, "sex"),
    ({"birth_date": "2999-01-01"}, "birth_date"), ({"birth_date": "1700-01-01"}, "birth_date"),
    ({"height_cm": 5}, "height_cm"),
    ({"name": "A\nB"}, "name")])
def test_impossible_values(family, body, field):
    answer = family["owner"].patch(f"/api/people/{family['person']}", json=body)
    assert refused(answer, 422, "invalid")["fields"] == [field]


def test_weight_is_kept_in_its_own_series(home, family):
    path = f"/api/people/{family['person']}"
    # The profile no longer accepts a weight. An older value stays as it is.
    ok(family["owner"].patch(path, json={"weight_kg": 99}))
    assert ok(family["owner"].get(path))["weight_kg"] is None
    with home.app.state.database.write() as db:
        person = db.get(Person, family["person"])
        person.weight_kg = 82.5  # an older value, without a date
        db.commit()
    # It is still shown as a fallback, but cannot be changed here.
    assert ok(family["owner"].get(path))["weight_kg"] == 82.5
    ok(family["owner"].patch(path, json={"weight_kg": 99}))
    assert ok(family["owner"].get(path))["weight_kg"] == 82.5


def test_two_people_may_have_the_same_name(family):
    first = ok(family["owner"].post("/api/people", json={"name": "Alex Sample"}))["id"]
    ok(family["owner"].post(f"/api/people/{first}/delete", json={"name": "alex  sample"}))
    assert [one["id"] for one in ok(family["owner"].get("/api/people"))] == [family["person"]]


def test_deleting_needs_the_name(family):
    path = f"/api/people/{family['person']}"
    refused(family["owner"].post(f"{path}/delete", json={"name": "Alex"}), 400, "name_differs")
    ok(family["owner"].post(f"{path}/delete", json={"name": "Alex Sample"}))
    for who in ("owner", "editor", "viewer"):
        assert ok(family[who].get("/api/people")) == []


def test_sharing(family):
    path = f"/api/people/{family['person']}"
    owner = family["owner"]
    refused(owner.post(f"{path}/shares", json={"name": "Nobody", "role": "view"}),
            400, "account_unknown")
    refused(owner.post(f"{path}/shares", json={"name": "olga", "role": "view"}),
            400, "account_own")
    refused(owner.post(f"{path}/shares", json={"name": "Emil", "role": "view"}),
            409, "already_shared")
    emil = next(one for one in ok(owner.get(path))["shares"] if one["name"] == "Emil")
    ok(owner.patch(f"{path}/shares/{emil['account_id']}", json={"role": "view"}))
    refused(family["editor"].patch(path, json={"context": "x"}), 403, "not_allowed")


def test_leave(family):
    path = f"/api/people/{family['person']}"
    refused(family["owner"].post(f"{path}/leave"), 400, "owner_cannot_leave")
    ok(family["viewer"].post(f"{path}/leave"))
    refused(family["viewer"].get(path), 404, "not_found")
    assert len(ok(family["owner"].get(path))["shares"]) == 1


@pytest.mark.parametrize("keep, expected", [(None, None), ("view", "view"), ("edit", "edit")])
def test_transfer(family, keep, expected):
    path = f"/api/people/{family['person']}"
    ok(family["owner"].post(f"{path}/transfer", json={"name": "Vera", "keep": keep}))
    seen = ok(family["viewer"].get(path))
    assert seen["role"] == "owner"
    assert "Vera" not in [one["name"] for one in seen["shares"]]
    if expected:
        assert ok(family["owner"].get(path))["role"] == expected
    else:
        refused(family["owner"].get(path), 404, "not_found")


def reading(home, family, who, state):
    """A report that this account is having read right now."""
    with home.app.state.database.write() as db:
        report = Report(person_id=family["person"], file_name="a.pdf", kind="pdf", size=1,
                        sha256=state, created_by="Emil",
                        state="reading" if state == "running" else "waiting")
        db.add(report)
        db.flush()
        task = Task(kind="report", account_id=my_id(family[who]), person_id=family["person"],
                    report_id=report.id, payload={}, state=state)
        db.add(task)
        db.commit()
        return report.id, task.id


def task_of(home, task_id):
    with home.app.state.database.read() as db:
        task = db.get(Task, task_id)
        return task.state, task.stop


@pytest.mark.parametrize("end", ["owner", "leave", "transfer"])
def test_tasks_stop_when_access_ends(home, family, end):
    path = f"/api/people/{family['person']}"
    gone, stays = ("owner", "editor") if end == "transfer" else ("editor", "owner")
    waiting, running, kept = (reading(home, family, *one)[1] for one in (
        (gone, "waiting"), (gone, "running"), (stays, "no_model")))
    if end == "owner":
        ok(family["owner"].delete(f"{path}/shares/{my_id(family['editor'])}"))
    elif end == "leave":
        ok(family["editor"].post(f"{path}/leave"))
    else:
        ok(family["owner"].post(f"{path}/transfer", json={"name": "Vera"}))
    assert task_of(home, waiting) == ("stopped", False)
    assert task_of(home, running) == ("running", True)  # the worker sees this
    assert task_of(home, kept) == ("no_model", False)


def test_tasks_go_on_for_an_owner_who_keeps_access(home, family):
    task = reading(home, family, "owner", "waiting")[1]
    ok(family["owner"].post(f"/api/people/{family['person']}/transfer",
                            json={"name": "Vera", "keep": "edit"}))
    assert task_of(home, task) == ("waiting", False)


@pytest.mark.parametrize("end", ["share", "transfer"])
def test_who_may_only_look_has_no_work_that_changes_something(home, family, end):
    path = f"/api/people/{family['person']}"
    who = "owner" if end == "transfer" else "editor"
    task = reading(home, family, who, "waiting")[1]
    with home.app.state.database.write() as db:
        question = tasks.add(db, "question", my_id(family[who]), family["person"]).id
        db.commit()
    if end == "transfer":
        ok(family["owner"].post(f"{path}/transfer", json={"name": "Vera", "keep": "view"}))
    else:
        ok(family["owner"].patch(f"{path}/shares/{my_id(family['editor'])}",
                                 json={"role": "view"}))
    assert task_of(home, task) == ("stopped", False)
    assert task_of(home, question) == ("waiting", False)  # everybody may ask


def test_nothing_goes_on_for_a_blocked_account(home, family):
    waiting, running = (reading(home, family, "editor", one)[1] for one in ("waiting", "running"))
    other = reading(home, family, "owner", "no_model")[1]
    ok(family["admin"].put(f"/api/admin/accounts/{my_id(family['editor'])}/blocked",
                           json={"blocked": True}))
    assert task_of(home, waiting) == ("stopped", False)
    assert task_of(home, running) == ("running", True)
    assert task_of(home, other) == ("no_model", False)


def test_who_is_no_admin_any_more_tests_no_model(home, admin):
    second = home.join(admin, "Second", is_admin=True)
    person = ok(second.post("/api/people", json={"name": "Robin Sample"}))["id"]
    with home.app.state.database.write() as db:
        server, own, explain = (
            tasks.add(db, kind, my_id(second), one).id
            for kind, one in (("compare", None), ("texts", person), ("texts", None)))
        db.commit()
    ok(admin.put(f"/api/admin/accounts/{my_id(second)}/role", json={"role": "user"}))
    assert task_of(home, server) == ("stopped", False)
    assert task_of(home, own) == task_of(home, explain) == ("waiting", False)


def test_tasks_about_a_person_are_only_seen_with_access(home, family):
    path = f"/api/people/{family['person']}"
    with home.app.state.database.write() as db:
        task = tasks.add(db, "names", my_id(family["editor"]), family["person"])
        tasks.finish(db, task, "done", outcome={"all": True, "names": [{"name": "Invented"}]})
        tasks.add(db, "texts", my_id(family["editor"]))  # explanations are about nobody
        db.commit()
    assert "Invented" in str(ok(family["editor"].get("/api/tasks")))
    ok(family["editor"].post(f"{path}/leave"))
    left = ok(family["editor"].get("/api/tasks"))["tasks"]
    assert [one["kind"] for one in left] == ["texts"]


@pytest.mark.parametrize("state", ["waiting", "running", "no_model"])
def test_a_deleted_account_leaves_no_report_half_read(home, family, state):
    report = reading(home, family, "editor", state)[0]
    ok(family["admin"].delete(f"/api/admin/accounts/{my_id(family['editor'])}"))
    path = f"/api/people/{family['person']}/reports/{report}"
    seen = ok(family["owner"].get(path))
    assert (seen["state"], seen["error"]) == ("failed", "stopped")
    ok(family["owner"].post(f"{path}/read"))
