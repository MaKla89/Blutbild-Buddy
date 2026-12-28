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


def test_which_duplicate_stays(owner, base):
    """The one with a range and a real time. "00:00" is no time."""
    def value(name="", marker="tsh", **more):
        return ok(owner.post(f"{base}/results", json={
            "marker_id": marker, "name": name, "value": "2", "unit": "mU/l", "range": "",
            "date": "2026-11-02", "confirmed": True} | more))["id"]

    first, second = value(time="00:00"), value()
    third, last = value(time="08:10", range="0,4-4,0"), value(time="14:30")
    found = [one for one in ok(owner.get(f"{base}/check")) if one["kind"] == "duplicate"]
    assert {tuple(one["results"]) for one in found} == {(first, third), (second, third)}
    assert ok(owner.post(f"{base}/check/leave_out_copies")) == {"count": 2}
    assert not one(owner, base, first)["used"] and one(owner, base, last)["used"]
    # A name that the app does not know can stand for several tests: only if they are the same.
    value("Invented enzyme", None)
    value("Invented enzyme", None, value="7")
    assert "duplicate" not in check(owner, base)
    value("Invented enzyme", None)
    assert check(owner, base)["duplicate"]["change"] == {"used": False}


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


def test_a_result_that_a_doctor_explained(owner, base, family):
    high = add(owner, base, "ck", "640", "U/l", "< 145", day="2026-11-20")
    path, body = f"{base}/results/{high}/clarified", {"date": "2026-11-21", "note": "After sport"}
    refused(owner.put(path, json=body | {"date": "2026-11-19"}), 422, "clarified_too_early")
    refused(owner.put(path, json=body | {"note": " "}), 422, "invalid")
    refused(family["viewer"].put(path, json=body), 403, "not_allowed")
    ok(owner.put(path, json=body))
    found = everything(owner, base)
    assert found["risks"] == [] and found["settled"][0]["to_clarify"] == [high]
    saved = one(owner, base, high)
    assert (saved["status"], saved["clarified"]) == ("above", body | {"by": "Olga"})
    # Changing only a detail keeps it. Another value was not what the doctor saw.
    text = {"marker_id": "ck", "date": "2026-11-20", "unit": "U/l", "range": "< 145"}
    ok(owner.put(f"{base}/results/{high}", json=text | {"value": "640", "note": "New"}))
    assert one(owner, base, high)["clarified"]
    ok(owner.put(f"{base}/results/{high}", json=text | {"value": "940", "confirmed": True}))
    assert one(owner, base, high)["clarified"] is None and everything(owner, base)["risks"]
    ok(owner.post(f"{base}/changes/{ok(owner.get(f'{base}/changes'))[0]['id']}/undo"))
    assert one(owner, base, high)["clarified"]["note"] == "After sport"
    ok(owner.delete(path))
    assert [each["key"] for each in everything(owner, base)["risks"]] == ["outside:ck"]
    refused(owner.delete(path), 404, "not_found")


def test_what_can_be_clarified(owner, base):
    fine = add(owner, base, "potassium", "4,1", "mmol/l", "3,5-5,1", day="2026-11-20")
    urgent = add(owner, base, "ck", "1500", "U/l", "< 145", day="2026-11-20")
    body = {"date": "2026-11-21", "note": "After sport"}
    refused(owner.put(f"{base}/results/{fine}/clarified", json=body), 409, "nothing_to_clarify")
    refused(owner.put(f"{base}/results/{urgent}/clarified", json=body), 409, "doctor_must_know")
    ok(owner.put(f"{base}/results/{urgent}/clarified", json=body | {"confirmed": True}))
    assert everything(owner, base)["risks"] == []


def test_a_note_about_an_older_result_is_not_shown_for_a_new_one(owner, base):
    old = add(owner, base, "ck", "640", "U/l", "< 145", day="2026-11-20")
    body = {"date": "2026-11-25", "note": "After sport"}
    ok(owner.put(f"{base}/risks/outside:ck/discussed", json=body))
    ok(owner.put(f"{base}/results/{old}/clarified", json=body))
    add(owner, base, "ck", "500", "U/l", "< 145", day="2026-11-24")
    risk = everything(owner, base)["risks"][0]
    assert (risk["key"], risk["discussed"]) == ("outside:ck", None)
