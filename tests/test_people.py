import pytest
from conftest import ok, refused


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
    ({"height_cm": 5}, "height_cm"), ({"weight_kg": 9999}, "weight_kg"),
    ({"name": "A\nB"}, "name")])
def test_impossible_values(family, body, field):
    answer = family["owner"].patch(f"/api/people/{family['person']}", json=body)
    assert refused(answer, 422, "invalid")["fields"] == [field]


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
