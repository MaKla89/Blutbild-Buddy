import pytest
from conftest import ok, refused
from test_results import add, one


@pytest.fixture
def base(family):
    return f"/api/people/{family['person']}"


@pytest.fixture
def owner(family):
    ok(family["owner"].patch(f"/api/people/{family['person']}", json={"sex": "female"}))
    return family["owner"]


def everything(client, base):
    return ok(client.get(f"{base}/results"))


def check(client, base):
    return {entry["kind"]: entry for entry in ok(client.get(f"{base}/check"))}


def test_overview_and_a_risk_that_was_discussed(owner, base, family):
    add(owner, base, "potassium", "6,5", "mmol/l", "3,5-5,1", day="2026-11-20")
    found = everything(owner, base)
    area = next(entry for entry in found["areas"] if entry["id"] == "kidneys")
    assert (area["status"], area["markers"]) == ("notable", ["potassium"])
    risk = found["risks"][0]
    assert (risk["key"], risk["urgency"], risk["discussed"]) == ("outside:potassium", "act", None)
    path = f"{base}/risks/outside:potassium/discussed"
    ok(owner.put(path, json={"date": "2026-11-21", "note": "Invented note"}))
    risk = everything(owner, base)["risks"][0]  # it stays, because the rule still applies
    assert risk["discussed"] == {"date": "2026-11-21", "note": "Invented note", "by": "Olga"}
    ok(owner.delete(path))
    assert everything(owner, base)["risks"][0]["discussed"] is None
    refused(owner.put(f"{base}/risks/outside:tsh/discussed", json={"date": "2026-11-21"}),
            404, "not_found")


def test_decimal_point(owner, base):
    add(owner, base, "creatinine", "0,81", "mg/dl", day="2026-01-02")
    wrong = add(owner, base, "creatinine", "84", "mg/dl", day="2026-05-02")
    add(owner, base, "creatinine", "0,86", "mg/dl")
    found = check(owner, base)["jump"]
    assert (found["results"], found["change"]) == ([wrong], {"value": "0,84"})
    ok(owner.post(f"{base}/check/accept", json={"key": found["key"]}))
    assert one(owner, base, wrong)["value"] == 0.84 and "jump" not in check(owner, base)
    ok(owner.post(f"{base}/changes/{ok(owner.get(f'{base}/changes'))[0]['id']}/undo"))
    assert one(owner, base, wrong)["value"] == 84


def test_dismissed_suggestions_stay_away_until_the_value_changes(owner, base):
    for value, day in (("0,81", "2026-01-02"), ("84", "2026-05-02"), ("0,86", "2026-11-02")):
        add(owner, base, "creatinine", value, "mg/dl", day=day)
    key = {"key": check(owner, base)["jump"]["key"]}
    ok(owner.post(f"{base}/check/dismiss", json=key))
    assert check(owner, base)["jump"]["dismissed"]
    ok(owner.post(f"{base}/check/show_again", json=key))
    assert not check(owner, base)["jump"]["dismissed"]


def test_duplicates(owner, base):
    first = add(owner, base, "glucose_fasting", "95", "mg/dl")
    second = add(owner, base, "glucose_fasting", "5,27", "mmol/l")
    found = check(owner, base)["duplicate"]
    assert found["results"] == [second, first] and found["change"] == {"used": False}
    ok(owner.post(f"{base}/check/accept", json={"key": found["key"]}))
    assert not one(owner, base, second)["used"] and "duplicate" not in check(owner, base)
    add(owner, base, "tsh", "2", "mU/l")
    add(owner, base, "tsh", "3", "mU/l")
    found = check(owner, base)["duplicate"]
    assert found["change"] == {}  # nobody but the person knows which one is right
    refused(owner.post(f"{base}/check/accept", json={"key": found["key"]}), 409,
            "nothing_to_change")


def test_units_that_do_not_fit_together(owner, base):
    add(owner, base, "ck_mb", "3", "µg/l", day="2026-01-02")
    add(owner, base, "ck_mb", "20", "U/l")
    assert "units" in check(owner, base)
    # Absolute numbers and percent in every report are normal.
    for day in ("2026-01-02", "2026-11-02"):
        add(owner, base, "neutrophils", "55", "%", day=day)
        add(owner, base, "neutrophils", "4", "10³/µl", day=day)
    assert "neutrophils" not in {entry["marker"] for entry in ok(owner.get(f"{base}/check"))}


def test_missing_ranges_and_profile(owner, base, family):
    result = ok(owner.post(f"{base}/results", json={
        "name": "Ferritin", "value": "45", "unit": "µg/l", "date": "2026-11-02"}))["id"]
    found = check(owner, base)["marker_known"]
    assert (found["marker"], found["results"]) == ("ferritin", [result])
    ok(owner.post(f"{base}/check/accept", json={"key": found["key"]}))
    assert one(owner, base, result)["marker_id"] == "ferritin"
    add(owner, base, "ana", "1:320")
    add(owner, base, "hemoglobin", "13", "g/dl")
    ok(owner.patch(base, json={"sex": None}))
    assert {"range_missing", "profile"} <= set(check(owner, base))  # no date of birth yet
