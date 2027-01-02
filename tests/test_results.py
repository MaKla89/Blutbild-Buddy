import io

import pytest
from conftest import ok, refused
from openpyxl import load_workbook
from sqlalchemy import select

from blutbild_buddy.models import Change


@pytest.fixture
def base(family):
    return f"/api/people/{family['person']}"


@pytest.fixture
def owner(family):
    ok(family["owner"].patch(f"/api/people/{family['person']}", json={"sex": "female"}))
    return family["owner"]


def add(client, base, marker, value, unit="", range_="", day="2026-11-02", **more):
    """As with "Save anyway": these tests type in what the app would ask about first."""
    return ok(client.post(f"{base}/results", json={
        "marker_id": marker, "value": value, "unit": unit, "range": range_, "date": day,
        "confirmed": True, **more}))["id"]


def one(client, base, result_id):
    return ok(client.get(f"{base}/results/{result_id}"))


@pytest.mark.parametrize(("marker", "value", "unit", "range_", "kind", "stored", "status"), [
    ("ldl_cholesterol", "168 mg/dl", "", "<130", "number", {"value": 168, "unit": "mg/dl"},
     "above"),
    ("crp", "<0,5", "mg/l", "<5", "number", {"value": 0.5, "sign": "<"}, "within"),
    ("egfr_ckd_epi", ">90", "ml/min/1.73m²", ">60", "number", {"sign": ">"}, "within"),
    ("urine_protein", "negativ", "", "negativ", "words", {"word": "negative"}, "expected"),
    ("urine_protein", "Spur", "", "negativ", "words", {"word": "trace"}, "unexpected"),
    ("urine_protein", "(+)", "", "negativ", "words", {"word": "trace"}, "unexpected"),
    ("urine_protein", "++", "", "negativ", "words", {"word": "plus_2"}, "unexpected"),
    ("ana", "1:320", "", "<1:80", "titer", {"titer": 320}, "unexpected"),
])
def test_every_type_of_result(owner, base, marker, value, unit, range_, kind, stored, status):
    found = one(owner, base, add(owner, base, marker, value, unit, range_))
    assert found["kind"] == kind and found["status"] == status
    assert {name: found[name] for name in stored} == stored
    assert found["printed"]["value"] == value


def test_what_cannot_be_read_is_refused(owner, base):
    def send(**fields):
        return owner.post(f"{base}/results", json={
            "marker_id": "potassium", "date": "2026-01-02", "value": "4", "unit": "mmol/l",
            **fields})

    refused(send(value="s. Kommentar"), 422, "value_unreadable")
    refused(send(range="6-4"), 422, "range_unreadable")
    refused(send(unit=""), 422, "unit_missing")
    refused(send(marker_id="nothing"), 422, "invalid")
    refused(send(marker_id=None), 422, "invalid")
    refused(send(date="2999-01-01"), 422, "invalid")


def test_unknown_marker_and_unit_are_kept(owner, base):
    result = ok(owner.post(f"{base}/results", json={
        "name": "Invented factor", "value": "7", "unit": "Bananen", "range": "5-6",
        "date": "2026-01-02"}))["id"]
    found = one(owner, base, result)
    assert (found["name"], found["unit"]) == ("Invented factor", "Bananen")
    assert found["status"] == "above"


def test_correct_look_at_it_and_undo(owner, base):
    result = add(owner, base, "potassium", "49", "mmol/l", "3,5-5,1")
    path = f"{base}/results/{result}"
    before = one(owner, base, result)
    body = {"marker_id": "potassium", "date": "2026-11-02", "value": "4,9", "unit": "mmol/l",
            "range": "3,5-5,1", "seen": before}
    ok(owner.put(path, json=body))
    after = one(owner, base, result)
    assert (after["value"], after["status"], after["corrected"]) == (4.9, "within", True)
    assert after["first"]["value"] == "49"
    refused(owner.put(path, json=body), 409, "changed_meanwhile")
    change = ok(owner.get(f"{base}/changes"))[0]
    assert (change["by"], change["before"]["value"], change["after"]["value"]) == ("Olga", 49, 4.9)
    ok(owner.post(f"{base}/changes/{change['id']}/undo"))
    assert one(owner, base, result)["value"] == 49 and not one(owner, base, result)["corrected"]
    refused(owner.post(f"{base}/changes/{change['id']}/undo"), 409, "undo_too_late")
    # The undone change and its undoing are gone, adding the value is still there.
    assert [entry["before"] for entry in ok(owner.get(f"{base}/changes"))] == [None]


RESULT = {"marker_id": "potassium", "date": "2026-11-02", "value": "4", "unit": "mmol/l",
          "range": "3,5-5,1"}


@pytest.mark.parametrize("change", [
    {"date": "2026-10-02"}, {"time": "08:10"}, {"note": "Invented note"}, {"value": "5"},
    {"marker_id": "sodium", "confirmed": True}, {"date_source": "report"}])
def test_nobody_overwrites_the_change_of_somebody_else(family, base, owner, change):
    path = f"{base}/results/{add(owner, base, 'potassium', '4', 'mmol/l', '3,5-5,1')}"
    seen = ok(family["editor"].get(path))
    ok(owner.put(path, json=RESULT | change | {"seen": seen}))
    after = ok(owner.get(path))
    late = RESULT | {"value": "4,1", "confirmed": True}
    refused(family["editor"].put(path, json=late | {"seen": seen}), 409, "changed_meanwhile")
    assert ok(owner.get(path)) == after
    ok(family["editor"].put(path, json=late | {"seen": after}))


def test_only_the_newest_change_can_be_undone(owner, base):
    result = add(owner, base, "potassium", "4", "mmol/l")
    ok(owner.put(f"{base}/results/{result}/used", json={"used": False}))
    first = ok(owner.get(f"{base}/changes"))[0]["id"]
    ok(owner.put(f"{base}/results/{result}/used", json={"used": True}))
    refused(owner.post(f"{base}/changes/{first}/undo"), 409, "undo_too_late")


def test_delete_and_bring_back(owner, base):
    result = add(owner, base, "potassium", "4", "mmol/l")
    ok(owner.delete(f"{base}/results/{result}"))
    assert ok(owner.get(f"{base}/results"))["results"] == []
    ok(owner.post(f"{base}/changes/{ok(owner.get(f'{base}/changes'))[0]['id']}/undo"))
    assert one(owner, base, result)["value"] == 4


def test_personal_range(owner, base):
    result = add(owner, base, "tsh", "3", "mU/l", "0,27-4,2")
    assert one(owner, base, result)["status"] == "within"
    ok(owner.put(f"{base}/ranges/tsh", json={"range": "0,5-2,5", "unit": "mU/l",
                                            "note": "Invented reason"}))
    found = one(owner, base, result)
    assert (found["status"], found["range"]["source"]) == ("above", "personal")
    assert found["personal"]["printed"] == "0,5-2,5"
    refused(owner.put(f"{base}/ranges/tsh", json={"range": "2-1"}), 422, "range_unreadable")
    refused(owner.put(f"{base}/ranges/tsh", json={"range": "1-2"}), 422, "unit_missing")
    ok(owner.delete(f"{base}/ranges/tsh"))
    assert one(owner, base, result)["range"]["source"] == "printed"


def test_a_personal_range_that_somebody_else_changed(family, base, owner):
    result = f"{base}/results/{add(owner, base, 'tsh', '3', 'mU/l', '0,27-4,2')}"
    path, body = f"{base}/ranges/tsh", {"range": "0,5-2,5", "unit": "mU/l"}

    def personal():
        return ok(owner.get(result))["personal"]

    ok(owner.put(path, json=body | {"seen": None}))
    refused(family["editor"].put(path, json=body | {"seen": None}), 409, "changed_meanwhile")
    seen = personal()
    ok(owner.put(path, json=body | {"note": "Invented reason", "seen": seen}))
    refused(family["editor"].put(path, json=body | {"seen": seen}), 409, "changed_meanwhile")
    assert personal()["note"] == "Invented reason"
    seen = personal()
    ok(owner.delete(path))
    refused(family["editor"].put(path, json=body | {"seen": seen}), 409, "changed_meanwhile")
    assert personal() is None


def test_units_are_only_joined_with_a_checked_conversion(owner, base):
    add(owner, base, "glucose_fasting", "5", "mmol/l", day="2026-01-02")
    add(owner, base, "glucose_fasting", "95", "mg/dl")
    add(owner, base, "ck_mb", "3", "µg/l", day="2026-01-02")
    add(owner, base, "ck_mb", "20", "U/l")
    results = {entry["marker_id"] + entry["unit"]: entry
               for entry in ok(owner.get(f"{base}/results"))["results"]}
    assert results["glucose_fastingmmol/l"]["same"]["value"] == pytest.approx(90, abs=0.2)
    assert "same" not in results["ck_mbµg/l"]


def test_a_unit_that_cannot_be_converted_has_its_own_chart(owner, base):
    for value, unit, day in (("400", "mg/l", "2024-01-02"), ("41", "mg/dl", "2025-01-02"),
                             ("88", "nmol/l", "2026-01-02")):
        add(owner, base, "lipoprotein_a", value, unit, day=day)
    # The app does not know this name, but it knows the units.
    add(owner, base, None, "2", "g/l", day="2025-01-02", name="Invented protein")
    add(owner, base, None, "150", "mg/dl", day="2026-01-02", name="Invented protein")
    found = {(entry["marker_id"], entry["unit"]): entry.get("same")
             for entry in ok(owner.get(f"{base}/results"))["results"]}
    assert found["lipoprotein_a", "mg/l"] == {"value": 40, "unit": "mg/dl"}  # not the newest unit
    assert found["lipoprotein_a", "mg/dl"] is found["lipoprotein_a", "nmol/l"] is None
    assert found[None, "g/l"] == {"value": 200, "unit": "mg/dl"}


def test_findings(owner, base):
    body = {"date": "2026-10-01", "title": "Invented spot", "quote": "“Spot, 9 mm.”",
            "area": "liver", "follow_up": "needed", "due": "2027-02-01"}
    finding = ok(owner.post(f"{base}/findings", json=body))["id"]
    ok(owner.put(f"{base}/findings/{finding}", json=body | {"follow_up": "none"}))
    found = ok(owner.get(f"{base}/results"))["findings"][0]
    assert (found["follow_up"], found["due"]) == ("none", None)
    refused(owner.post(f"{base}/findings", json=body | {"area": "x"}), 422, "invalid")
    refused(owner.post(f"{base}/findings", json=body | {"due": "2020-01-01"}), 422, "due_wrong")
    # Somebody else still has the page from before.
    refused(owner.put(f"{base}/findings/{finding}", json=body | {
        "seen": found | {"note": "Older note"}}), 409, "changed_meanwhile")
    # What the answer says is what the next change starts with.
    for note in ("  Invented note ", ""):
        found = ok(owner.put(f"{base}/findings/{finding}", json=body | {
            "note": note, "seen": found}))
        assert found["note"] == note.strip()
    ok(owner.delete(f"{base}/findings/{finding}"))
    assert ok(owner.get(f"{base}/results"))["findings"] == []


def test_excel(owner, base):
    add(owner, base, "ldl_cholesterol", "168", "mg/dl", "<130")
    add(owner, base, "crp", "<0,5", "mg/l", note="=1+1")
    ok(owner.post(f"{base}/findings", json={
        "date": "2026-10-01", "title": "Invented spot", "area": "liver"}))
    answer = owner.get(f"{base}/results.xlsx?language=de")
    book = load_workbook(io.BytesIO(answer.content))
    rows = list(book["Ergebnisse"].iter_rows(values_only=True))
    assert len(rows) == 3 and book["Befunde"]["B2"].value == "Invented spot"
    ldl = next(row for row in rows if row[5] == 168)
    assert (ldl[2], ldl[7], ldl[9]) == ("LDL-Cholesterin", "≤ 130", "über dem Normbereich")
    crp = next(row for row in rows if row[5] == "< 0,5")
    assert crp[12] == "'=1+1"


def test_excel_keeps_high_precision_signed_values_and_ranges(owner, base):
    add(owner, base, "crp", "<0.123456789", "mg/l", "1.23456789-9.87654321")
    answer = owner.get(f"{base}/results.xlsx?language=en")
    book = load_workbook(io.BytesIO(answer.content))
    row = list(book["Results"].iter_rows(values_only=True))[1]
    assert row[5] == "< 0.123456789"
    assert row[7] == "1.23456789 – 9.87654321"


def test_excel_keeps_printed_range_when_assessment_uses_none(owner, base):
    add(owner, base, "glucose", "100", "mg/dl", "70-140")
    answer = owner.get(f"{base}/results.xlsx?language=en")
    book = load_workbook(io.BytesIO(answer.content))
    row = list(book["Results"].iter_rows(values_only=True))[1]
    assert row[7] is None  # no range counts for non-fasting glucose
    assert row[-1] == "70-140"  # the original report range is still exported


def test_other_people_cannot_be_reached_through_an_id(family, owner, base):
    result = add(owner, base, "potassium", "4", "mmol/l")
    other = ok(owner.post("/api/people", json={"name": "Robin Sample"}))["id"]
    for method, path in (("GET", f"results/{result}"), ("DELETE", f"results/{result}"),
                         ("POST", f"changes/{ok(owner.get(f'{base}/changes'))[0]['id']}/undo")):
        refused(owner.request(method, f"/api/people/{other}/{path}"), 404, "not_found")


def test_changes_from_before_the_app_knew_times_can_be_undone(owner, base, home):
    result = add(owner, base, "potassium", "4", "mmol/l")
    ok(owner.put(f"{base}/results/{result}/used", json={"used": False}))
    with home.app.state.database.write() as db:
        for change in db.scalars(select(Change)):
            for side in ("before", "after"):
                if getattr(change, side):
                    old = {name: value for name, value in getattr(change, side).items()
                           if name != "time"}
                    setattr(change, side, old)
        db.commit()
    newest = ok(owner.get(f"{base}/changes"))[0]["id"]
    ok(owner.post(f"{base}/changes/{newest}/undo"))
    assert one(owner, base, result)["used"]
