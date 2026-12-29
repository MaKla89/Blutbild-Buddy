from datetime import date, timedelta

from conftest import ok, refused


def table(rows: list[str], head: str = "Date,Time,Weight (kg),Note") -> bytes:
    return (head + "\n" + "\n".join(rows) + "\n").encode()


def add(owner, base: str, day: date, value: str = "80", unit: str = "kg", time: str = "07:00"):
    return ok(owner.post(f"{base}/weight", json={
        "day": str(day), "time": time, "value": value, "unit": unit}))


def test_manual_entry_summary_and_bmi(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 170}))
    today = date.today()
    add(owner, base, today - timedelta(days=10), "82")
    add(owner, base, today, "80")

    found = ok(owner.get(f"{base}/weight"))
    assert found["count"] == 2 and found["unit"] == "kg"
    assert found["newest"]["value"] == 80 and found["newest"]["day"] == str(today)
    assert found["fallback_kg"] is None
    # The BMI comes from the newest weight and the height of the profile.
    assert found["bmi"]["value"] == 27.7
    assert found["bmi"]["category"] == "overweight"
    assert found["bmi"]["day"] == str(today) and not found["bmi"]["fallback"]
    assert found["charts"] and found["simple"]

    results = ok(owner.get(f"{base}/results"))
    assert results["weight_readings"] == 2
    # Home weights are no laboratory results and change no area status.
    assert not [one for one in results["results"]
                if one["marker_id"] in ("weight", "bmi")]
    assert all(one["status"] == "no_data" for one in results["areas"])


def test_the_newest_unit_decides_and_old_values_convert(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 170}))
    today = date.today()
    add(owner, base, today - timedelta(days=1), "220", "lb")
    add(owner, base, today, "100", "kg")
    found = ok(owner.get(f"{base}/weight"))
    assert found["unit"] == "kg"
    points = found["charts"]["quarter"]["points"]
    assert points[-1]["average"] == 100
    assert points[0]["average"] == round(220 * 0.45359237, 2)
    assert found["bmi"]["value"] == round(100 / 1.7 ** 2, 1)


def test_manual_entry_validates_unit_value_and_day(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    refused(owner.post(f"{base}/weight", json={
        "day": str(date.today()), "value": "80", "unit": "kg", "time": "25:00"}), 422, "invalid")
    refused(owner.post(f"{base}/weight", json={
        "day": str(date.today() + timedelta(days=1)), "value": "80", "unit": "kg"}), 422,
        "invalid")
    refused(owner.post(f"{base}/weight", json={
        "day": str(date.today()), "value": "80", "unit": "mg/dl"}), 422, "unit_missing")
    refused(owner.post(f"{base}/weight", json={
        "day": str(date.today()), "value": "abc", "unit": "kg"}), 422, "value_unreadable")
    # A broad data-check limit, not a medical range.
    refused(owner.post(f"{base}/weight", json={
        "day": str(date.today()), "value": "5000", "unit": "kg"}), 422, "odd")


def test_import_preview_duplicate_and_shared_file_removal(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    first = table([f"{today - timedelta(days=2)},07:00,82,one",
                   f"{today - timedelta(days=1)},08:00,81,two"])
    seen = ok(owner.post(f"{base}/weight/preview", content=first))
    assert (seen["readings"], seen["new"], seen["certain"]) == (2, 2, True)
    assert ok(owner.get(f"{base}/weight"))["count"] == 0
    file = ok(owner.post(f"{base}/weight/import?name=first.csv", content=first))
    assert (file["added"], file["known"]) == (2, 0)
    refused(owner.post(f"{base}/weight/import", content=first), 409, "readings_known")

    second = table([f"{today - timedelta(days=2)},07:00,82,duplicate",
                    f"{today},09:00,80,new"])
    file2 = ok(owner.post(f"{base}/weight/import?name=second.csv", content=second))
    assert (file2["added"], file2["known"]) == (1, 1)
    ok(owner.delete(f"{base}/weight/files/{file['id']}"))
    found = ok(owner.get(f"{base}/weight"))
    assert found["count"] == 2
    assert [one["name"] for one in found["files"]] == ["second.csv"]


def test_equal_values_without_a_time_can_both_be_real(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    content = table(["2026-03-05,,80,", "2026-03-05,,80,"])
    seen = ok(owner.post(f"{base}/weight/preview", content=content))
    assert (seen["readings"], seen["new"]) == (2, 2)
    assert ok(owner.post(f"{base}/weight/import", content=content))["added"] == 2
    refused(owner.post(f"{base}/weight/import", content=content), 409, "readings_known")


def test_removed_reading_is_not_resurrected_by_import(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    content = table(["2026-03-05,07:00,80,"])
    ok(owner.post(f"{base}/weight/import", content=content))
    row = ok(owner.get(f"{base}/weight/list"))["readings"][0]
    ok(owner.delete(f"{base}/weight/{row['id']}"))
    assert ok(owner.get(f"{base}/weight"))["count"] == 0
    refused(owner.post(f"{base}/weight/import", content=content), 409, "readings_known")


def test_unknown_headings_can_be_mapped(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    content = b"A;B;C;D\n2026-03-05;;80;kg\n"
    seen = ok(owner.post(f"{base}/weight/preview?columns=date,,value,unit", content=content))
    assert seen["readings"] == 1
    assert seen["examples"][0]["value"] == 80
    assert seen["examples"][0]["unit"] == "kg"
    assert seen["headings"] == ["A", "B", "C", "D"]


def test_upload_report_finds_a_scale_table(family):
    base = f"/api/people/{family['person']}"
    text = b"Date,Weight (kg)\n2026-03-05,80\n"
    assert ok(family["owner"].post(f"{base}/tables", content=text)) == {"kind": "weight"}
    text = b"Date;Gewicht;Einheit\n05.03.2026;80;kg\n"
    assert ok(family["owner"].post(f"{base}/tables", content=text)) == {"kind": "weight"}


def test_the_columns_task_needs_a_configured_model(family):
    base = f"/api/people/{family['person']}"
    refused(family["owner"].post(f"{base}/weight/columns",
                                 content=table(["2026-03-05,07:00,80,"])), 409, "not_configured")
    refused(family["owner"].post(f"{base}/glucose/columns",
                                 content=b"Date,Value\n2026-03-05,110\n"), 409, "not_configured")


def test_obesity_is_a_risk_but_no_area_status(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 170}))
    add(owner, base, date.today(), "100")
    found = ok(owner.get(f"{base}/results"))
    risk = next(one for one in found["risks"] if one["key"] == "weight:obesity")
    assert (risk["urgency"], risk["reason"], risk["kind"]) == ("discuss", "obesity", "readings")
    assert risk["area"] == "weight"  # no body-map area
    assert risk["detail"]["value"] == round(100 / 1.7 ** 2, 1)
    assert risk["detail"]["unit"] == "kg/m²"
    # No area becomes notable because of the weight.
    assert all(one["status"] == "no_data" for one in found["areas"])
    # There is no urgency for acting soon.
    assert not [one for one in found["risks"] if one["urgency"] == "act"]


def test_no_obesity_risk_for_a_child(family):
    owner = family["owner"]
    child = ok(owner.post("/api/people", json={
        "name": "Robin Sample", "birth_date": "2018-05-06", "height_cm": 130}))["id"]
    base = f"/api/people/{child}"
    add(owner, base, date.today(), "45")
    found = ok(owner.get(f"{base}/results"))
    assert not [one for one in found["risks"] if one["key"].startswith("weight:")]
    assert ok(owner.get(f"{base}/weight"))["bmi"]["category"] is None


def test_a_significant_loss_is_discussed(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    add(owner, base, today - timedelta(days=240), "100")  # 8 months before
    add(owner, base, today, "94")  # 6% less
    found = ok(owner.get(f"{base}/results"))
    risk = next(one for one in found["risks"] if one["key"] == "weight:loss")
    assert (risk["urgency"], risk["reason"]) == ("discuss", "loss")
    assert risk["area"] == "weight"
    assert risk["detail"]["percent"] == 6.0
    assert risk["detail"]["before_value"] == 100


def test_a_small_change_is_no_risk(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    add(owner, base, today - timedelta(days=240), "100")
    add(owner, base, today, "97")  # 3% less: below the checked limit
    assert not [one for one in ok(owner.get(f"{base}/results"))["risks"]
                if one["key"] == "weight:loss"]


def test_a_change_older_than_twelve_months_is_no_risk(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    # More than 12 months before is outside the window of the source.
    add(owner, base, today - timedelta(days=400), "150")
    add(owner, base, today, "94")
    assert not [one for one in ok(owner.get(f"{base}/results"))["risks"]
                if one["key"] == "weight:loss"]


def test_the_profile_weight_is_only_an_undated_fallback(home, family):
    from blutbild_buddy.models import Person

    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 170}))
    with home.app.state.database.write() as db:
        person = db.get(Person, family["person"])
        person.weight_kg = 82.5
        db.commit()
    found = ok(owner.get(f"{base}/weight"))
    assert found["count"] == 0 and found["fallback_kg"] == 82.5
    assert found["bmi"]["fallback"] and found["bmi"]["day"] is None
    assert found["bmi"]["value"] == round(82.5 / 1.7 ** 2, 1)
    # The first entry of the series replaces the fallback.
    add(owner, base, date.today(), "80")
    found = ok(owner.get(f"{base}/weight"))
    assert found["fallback_kg"] is None and not found["bmi"]["fallback"]


def test_the_excel_export_has_a_weight_sheet(family):
    import io

    from openpyxl import load_workbook

    owner, base = family["owner"], f"/api/people/{family['person']}"
    add(owner, base, date.today(), "80")
    answer = owner.get(f"{base}/results.xlsx")
    assert answer.status_code == 200
    book = load_workbook(io.BytesIO(answer.content))
    assert "Weight" in book.sheetnames
    page = book["Weight"]
    assert [cell.value for cell in page[1]] == ["Date", "Time", "Value", "Unit", "Note"]
    assert page[2][2].value == 80 and page[2][3].value == "kg"
