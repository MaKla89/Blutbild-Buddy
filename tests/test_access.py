"""Goes through every address of the server with every kind of account.

A new address fails here until it has a rule from access.py. If the rule is new to
an address with a person, EXAMPLES needs a valid request for it.
"""

import re

import pytest
from conftest import ok, refused
from fastapi.routing import APIRoute

from blutbild_buddy import access, samples, tasks

PUBLIC = {
    ("GET", "/api/health"), ("GET", "/api/start"), ("POST", "/api/setup"),
    ("POST", "/api/sign-in"), ("POST", "/api/links/check"), ("POST", "/api/links/use"),
    ("GET", "/{path:path}"),
}

FINDING = {"date": "2026-01-02", "title": "Invented finding", "area": "liver"}

TABLE = b"Date,Time,Systolic,Diastolic\n2026-01-02,07:00,120,80\n"
GLUCOSE_TABLE = (b"Date,Time,Context,Value,Unit\n"
                 b"2026-01-03,08:00,fasting,6.0,mmol/l\n")
CONTENT = {"marker_id": "potassium", "value": "4", "unit": "mmol/l"}
GLUCOSE_READING = {"day": "2026-01-02", "time": "07:00", "context": "fasting",
                   "value": "5.5", "unit": "mmol/l"}
WEIGHT_TABLE = b"Date,Weight (kg)\n2026-01-03,80\n"
WEIGHT_READING = {"day": "2026-01-02", "time": "07:00", "value": "80", "unit": "kg"}

MEDICATION = {"day": "2026-01-02", "amount": 5, "unit": "mg", "frequency": "daily"}

# Valid bodies, so that a refusal is never just a wrong input.
EXAMPLES = {
    ("PATCH", "/api/people/{person_id}"): {"context": "changed"},
    ("POST", "/api/people/{person_id}/delete"): {"name": "Alex Sample"},
    ("POST", "/api/people/{person_id}/shares"): {"name": "Stan", "role": "view"},
    ("PATCH", "/api/people/{person_id}/shares/{account_id}"): {"role": "view"},
    ("POST", "/api/people/{person_id}/transfer"): {"name": "Stan", "keep": None},
    ("POST", "/api/admin/invitations"): {"name": "New"},
    ("PUT", "/api/admin/accounts/{account_id}/role"): {"role": "admin"},
    ("PUT", "/api/admin/accounts/{account_id}/blocked"): {"blocked": True},
    ("POST", "/api/admin/backups/{name}/restore"): {"password": "invented-password-1"},
    ("POST", "/api/admin/backups/{name}/download"): {"password": "invented-password-1"},
    ("POST", "/api/people/{person_id}/results"): {
        "marker_id": "potassium", "date": "2026-01-02", "value": "4", "unit": "mmol/l"},
    ("PUT", "/api/people/{person_id}/results/{result_id}"): {
        "marker_id": "potassium", "date": "2026-01-02", "value": "5", "unit": "mmol/l"},
    ("PUT", "/api/people/{person_id}/results/{result_id}/used"): {"used": False},
    ("PUT", "/api/people/{person_id}/results/{result_id}/clarified"): {
        "date": "2026-01-02", "note": "Invented reason"},
    ("PUT", "/api/people/{person_id}/ranges/{marker_id}"): {"range": "3-4", "unit": "mmol/l"},
    ("POST", "/api/people/{person_id}/findings"): FINDING,
    ("POST", "/api/people/{person_id}/reports/{report_id}/meanings"): {"entries": ["none"]},
    ("POST", "/api/people/{person_id}/reports/{report_id}/findings"): {"use": ["none"]},
    ("POST", "/api/people/{person_id}/reports/{report_id}/home"): {"table": "weight"},
    ("PUT", "/api/people/{person_id}/risks/{key}/discussed"): {"date": "2026-01-02"},
    ("PUT", "/api/people/{person_id}/risks/{key}/clarified"): {
        "date": "2026-01-02", "note": "Invented reason"},
    ("POST", "/api/people/{person_id}/check/accept"): {"key": "profile"},
    ("POST", "/api/people/{person_id}/recheck"): {"all": False},
    ("POST", "/api/people/{person_id}/recheck/answer"): {
        "report_id": "none", "key": "none", "action": "keep"},
    ("POST", "/api/people/{person_id}/names/look"): {"name": "Invented"},
    ("POST", "/api/people/{person_id}/names/look/ask"): {"name": "Invented"},
    ("POST", "/api/people/{person_id}/names/assign"): {"key": "none", "marker_id": "tsh"},
    ("POST", "/api/people/{person_id}/check/dismiss"): {"key": "profile"},
    ("POST", "/api/people/{person_id}/check/show_again"): {"key": "profile"},
    ("POST", "/api/people/{person_id}/texts"): {"language": "de", "kinds": ["overall"]},
    ("POST", "/api/people/{person_id}/conversations"): {"language": "de", "text": "Question"},
    ("POST", "/api/people/{person_id}/conversations/{conversation_id}"): {
        "language": "de", "text": "Question"},
    ("POST", "/api/people/{person_id}/conversations/{conversation_id}/again"): {
        "language": "de"},
    ("PUT", "/api/people/{person_id}/conversations/{conversation_id}/messages/{message_id}"
            "/suggestions/{number}"): {"state": "declined"},
    ("PUT", "/api/people/{person_id}/reports/{report_id}"): {"date": "2026-01-02"},
    ("PUT", "/api/people/{person_id}/reports/{report_id}/same_sample"): {
        "report": "none", "day": "2026-01-02", "other_day": "2026-01-03", "same": True},
    ("POST", "/api/people/{person_id}/reports/{report_id}/entries"): {"value": CONTENT},
    ("PUT", "/api/people/{person_id}/reports/{report_id}/entries/{entry_id}"): {
        "decision": "use"},
    ("PUT", "/api/people/{person_id}/findings/{finding_id}"): FINDING,
    ("POST", "/api/people/{person_id}/glucose"): GLUCOSE_READING,
    ("POST", "/api/people/{person_id}/readings/one"): {
        "day": "2026-01-02", "systolic": 128, "diastolic": 82},
    ("POST", "/api/people/{person_id}/weight"): WEIGHT_READING,
    ("POST", "/api/people/{person_id}/medications"): {"name": "Invented", "first": MEDICATION},
    ("PUT", "/api/people/{person_id}/medications/{medication_id}"): {"name": "Changed"},
    ("POST", "/api/people/{person_id}/medications/{medication_id}/steps"):
        MEDICATION | {"day": "2026-01-03"},
    ("PUT", "/api/people/{person_id}/medications/{medication_id}/steps/{step_id}"):
        MEDICATION | {"amount": 10},
}


def all_routes(app):
    """(method, path, rules) of every address, also of included routers."""
    def walk(routes, prefix=""):
        for route in routes:
            if isinstance(route, APIRoute):
                for method in route.methods:
                    yield method, prefix + route.path, rules_of(route.dependant)
            elif hasattr(route, "original_router"):
                yield from walk(route.original_router.routes, prefix)
            else:
                raise AssertionError(f"an address without rules: {route}")

    return list(walk(app.routes))


def rules_of(dependant):
    found = []
    for one in dependant.dependencies:
        if one.call in access.RULES:
            found.append(one.call)
        else:
            found += rules_of(one)
    return found


@pytest.fixture
def routes(home):
    return all_routes(home.app)


def test_every_address_has_exactly_one_rule(routes):
    assert len(routes) > 25
    for method, path, rules in routes:
        # A stricter rule includes "signed in"; only the outer one is listed then.
        strictest = [rule for rule in rules if rule is not access.signed_in] or rules[:1]
        assert len(strictest) == 1, (method, path, rules)
        assert ((method, path) in PUBLIC) == (strictest[0] is access.public), (method, path)
        assert ("{person_id}" in path) == (
            strictest[0] in (access.can_view, access.can_edit, access.owner)), (method, path)
        assert path.startswith("/api/admin") == (strictest[0] is access.admin), (method, path)


# What the owner has. Without it, "not found" could mean anything.
IDS = {"link_id": "0" * 16, "device_id": "0" * 16, "kind": "markers", "entry_id": "potassium",
       "marker_id": "potassium", "page": 1, "key": "outside:potassium",
       "conversation_id": "0" * 16, "task_id": "0" * 16, "name": "some.zip",
       "message_id": 0, "number": 0,
       "glucose_file_id": "0" * 16, "glucose_reading_id": 0,
       "weight_file_id": "0" * 16, "weight_reading_id": 0}


def ask(client, method, path, person, account="0" * 16, ids=None):
    known = IDS | {"person_id": person, "account_id": account} | (ids or {})
    if "/glucose" in path:  # its files and readings have IDs of their own
        known |= {"file_id": known["glucose_file_id"], "reading_id": known["glucose_reading_id"]}
    if "/weight" in path:
        known |= {"file_id": known["weight_file_id"], "reading_id": known["weight_reading_id"]}
    address = re.sub(r"{(\w+)(:path)?}", lambda one: str(known[one[1]]), path)
    if (method, path) == ("POST", "/api/people/{person_id}/reports"):
        return client.post(address, content=samples.pdf(samples.URINE))
    if method == "POST" and "/readings" in path and not path.endswith("/one"):
        return client.post(address, content=TABLE.replace(b"120", b"121"))
    if method == "POST" and "/weight/" in path:
        return client.post(address, content=WEIGHT_TABLE)
    if (method, path) == ("POST", "/api/people/{person_id}/tables/copy"):
        return client.post(address + "?table=weight", content=WEIGHT_TABLE)
    if method == "POST" and ("/glucose/" in path or path.endswith("/tables")):
        return client.post(address, content=GLUCOSE_TABLE)
    return client.request(method, address, json=EXAMPLES.get((method, path)))


@pytest.fixture
def things(family):
    """One of everything that belongs to the person."""
    owner, base = family["owner"], f"/api/people/{family['person']}"
    example = EXAMPLES[("POST", "/api/people/{person_id}/results")]
    result = ok(owner.post(f"{base}/results", json=example))
    finding = ok(owner.post(f"{base}/findings", json=FINDING))
    ok(owner.put(f"{base}/ranges/potassium", json={"range": "3-4", "unit": "mmol/l"}))
    change = ok(owner.get(f"{base}/changes"))[0]["id"]
    report = ok(owner.post(f"{base}/reports", content=samples.pdf(samples.SHORT)))["id"]
    ok(owner.post(f"{base}/reports/{report}/by_hand"))
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2026-01-02"}))
    readings = ok(owner.post(f"{base}/readings", content=TABLE))["id"]
    reading = ok(owner.get(f"{base}/readings/list"))["readings"][0]["id"]
    glucose_file = ok(owner.post(f"{base}/glucose/import", content=GLUCOSE_TABLE))["id"]
    ok(owner.post(f"{base}/glucose", json=GLUCOSE_READING))
    glucose_rows = ok(owner.get(f"{base}/glucose/list"))["readings"]
    glucose_reading = next(one["id"] for one in glucose_rows if one["file_id"] is None)
    weight_file = ok(owner.post(f"{base}/weight/import", content=WEIGHT_TABLE))["id"]
    ok(owner.post(f"{base}/weight", json=WEIGHT_READING))
    weight_rows = ok(owner.get(f"{base}/weight/list"))["readings"]
    weight_reading = next(one["id"] for one in weight_rows if one["file_id"] is None)
    medication = ok(owner.post(f"{base}/medications", json={
        "name": "Invented", "first": MEDICATION}))["id"]
    step = ok(owner.get(f"{base}/results"))["medications"][0]["steps"][0]["id"]
    return {"medication_id": medication, "step_id": step,
            "result_id": result["id"], "finding_id": finding["id"], "change_id": change,
            "report_id": report, "file_id": readings, "reading_id": str(reading),
            "glucose_file_id": glucose_file, "glucose_reading_id": glucose_reading,
            "weight_file_id": weight_file, "weight_reading_id": weight_reading}


def test_without_signing_in_nothing_is_open(family, routes, things):
    for method, path, _rules in routes:
        if (method, path) not in PUBLIC:
            answer = ask(family["nobody"], method, path, family["person"], ids=things)
            refused(answer, 401, "signed_out")


@pytest.mark.parametrize("who", ["stranger", "admin"])
def test_no_access_looks_like_not_existing(family, routes, things, who):
    checked = 0
    for method, path, _rules in routes:
        if "{person_id}" not in path:
            continue
        real = ask(family[who], method, path, family["person"], ids=things)
        invented = ask(family[who], method, path, "f" * 16, ids=things)
        assert (real.status_code, real.content) == (invented.status_code, invented.content)
        refused(real, 404, "not_found")
        checked += 1
    assert checked >= 8
    # And nothing changed.
    person = ok(family["owner"].get(f"/api/people/{family['person']}"))
    assert person["context"] == "" and len(person["shares"]) == 2


def test_viewer_and_editor_can_only_do_what_their_role_allows(family, routes, things):
    allowed = {"viewer": {access.can_view}, "editor": {access.can_view, access.can_edit}}
    for who, rules_allowed in allowed.items():
        for method, path, rules in routes:
            rule = next((one for one in rules if one is not access.signed_in), None)
            if "{person_id}" not in path or path.endswith("/leave"):
                continue
            answer = ask(family[who], method, path, family["person"], ids=things)
            if rule in rules_allowed:
                # Asking for the same thing twice may find it gone, but is allowed.
                assert answer.status_code in (200, 404, 409), (method, path, answer.text)
            else:
                refused(answer, 403, "not_allowed")


def test_admin_addresses_look_like_unknown_ones_to_everybody_else(family, routes):
    unknown = family["owner"].get("/api/no-such-address")
    for method, path, _rules in routes:
        if path.startswith("/api/admin"):
            answer = ask(family["owner"], method, path, "")
            assert (answer.status_code, answer.content) == (404, unknown.content), path


def test_lists_hold_only_what_the_account_may_see(family):
    assert [one["role"] for one in ok(family["owner"].get("/api/people"))] == ["owner"]
    assert [one["role"] for one in ok(family["editor"].get("/api/people"))] == ["edit"]
    seen = ok(family["viewer"].get("/api/people"))
    assert [(one["role"], one["owner"]) for one in seen] == [("view", "Olga")]
    assert "shares" not in seen[0]
    assert ok(family["stranger"].get("/api/people")) == []
    assert ok(family["admin"].get("/api/people")) == []


def test_admins_never_get_names_of_people(family):
    everything = "".join(family["admin"].get(path).text for path in (
        "/api/admin/accounts", "/api/admin/activity", "/api/people"))
    assert "Alex Sample" not in everything and family["person"] not in everything
    assert "Olga" in everything


def test_access_ends_at_once(family):
    path = f"/api/people/{family['person']}"
    viewer = next(one for one in ok(family["owner"].get(path))["shares"] if one["name"] == "Vera")
    ok(family["viewer"].get(path))
    ok(family["owner"].delete(f"{path}/shares/{viewer['account_id']}"))
    refused(family["viewer"].get(path), 404, "not_found")


def test_blocked_account_is_out_at_once(family):
    accounts = ok(family["admin"].get("/api/admin/accounts"))["accounts"]
    olga = next(one["id"] for one in accounts if one["name"] == "Olga")
    ok(family["admin"].put(f"/api/admin/accounts/{olga}/blocked", json={"blocked": True}))
    refused(family["owner"].get("/api/people"), 401, "signed_out")
    # The others keep the access that Olga gave them.
    ok(family["editor"].get(f"/api/people/{family['person']}"))


@pytest.mark.parametrize("headers", [
    {"x-blutbild-buddy": ""}, {"sec-fetch-site": "cross-site"}, {"sec-fetch-site": "same-site"}])
def test_other_websites_cannot_trigger_changes(family, headers):
    answer = family["owner"].post(
        f"/api/people/{family['person']}/delete", json={"name": "Alex Sample"}, headers=headers)
    refused(answer, 403, "wrong_origin")
    ok(family["owner"].get(f"/api/people/{family['person']}"))


def test_retry_is_limited_to_the_callers_own_accessible_tasks(family, home):
    owner, stranger = family["owner"], family["stranger"]
    owner_id, stranger_id = (ok(one.get("/api/me"))["id"] for one in (owner, stranger))
    with home.app.state.database.write() as db:
        own = tasks.add(db, "texts", owner_id, family["person"])
        other_global = tasks.add(db, "texts", stranger_id)
        other_person = tasks.add(db, "texts", stranger_id, family["person"])
        for one in (own, other_global, other_person):
            one.state = "no_model"
        db.commit()
        ids = own.id, other_global.id, other_person.id

    ok(stranger.post("/api/tasks/try"))
    with home.app.state.database.read() as db:
        assert [db.get(tasks.Task, one).state for one in ids] == ["no_model", "waiting", "no_model"]

    with home.app.state.database.write() as db:
        db.get(tasks.Task, ids[1]).state = "no_model"
        db.commit()
    ok(owner.post("/api/tasks/try"))
    with home.app.state.database.read() as db:
        assert [db.get(tasks.Task, one).state for one in ids] == ["waiting", "no_model", "no_model"]
