from datetime import date, timedelta

from conftest import ok, refused


def table(rows: list[str]) -> bytes:
    return ("Date,Time,Context,Value,Unit,Note\n" + "\n".join(rows) + "\n").encode()


def add(owner, base: str, day: date, value: str = "5.5", unit: str = "mmol/l",
        context: str = "fasting", time: str = "07:00"):
    return ok(owner.post(f"{base}/glucose", json={
        "day": str(day), "time": time, "context": context, "value": value, "unit": unit}))


def test_manual_entry_and_average_are_separate_from_laboratory_results(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    add(owner, base, today - timedelta(days=10), "5")
    add(owner, base, today - timedelta(days=5), "7")
    add(owner, base, today, "100", "mg/dl", "random", "18:00")

    found = ok(owner.get(f"{base}/glucose"))
    assert found["count"] == 3
    averages = {one["marker_id"]: one for one in found["averages"]}
    assert averages["glucose_home_fasting"]["value"] == 6
    assert averages["glucose_home_fasting"]["period"] == "6 months"
    assert averages["glucose_home_fasting"]["readings"] == 2
    assert averages["glucose_home_random"]["value"] == 100

    results = ok(owner.get(f"{base}/results"))
    assert {one["marker_id"] for one in results["results"]} == {
        "glucose_home_fasting", "glucose_home_random"}
    assert results["glucose_readings"] == 3
    assert all(one["average"]["period"] == "6 months" for one in results["results"])


def test_only_the_last_six_calendar_months_count(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    add(owner, base, today - timedelta(days=400), "20")
    add(owner, base, today - timedelta(days=2), "5")
    found = ok(owner.get(f"{base}/glucose"))
    assert found["count"] == 2
    average = next(one for one in found["averages"] if one["marker_id"] == "glucose_home_fasting")
    assert average["value"] == 5 and average["readings"] == 1


def test_import_preview_duplicate_and_shared_file_removal(family):
    owner, base = family["owner"], f"{family['person']}"
    base = f"/api/people/{base}"
    today = date.today()
    first = table([f"{today - timedelta(days=2)},07:00,fasting,5.5,mmol/l,one",
                   f"{today - timedelta(days=1)},08:00,after_meal,120,mg/dl,two"])
    seen = ok(owner.post(f"{base}/glucose/preview", content=first))
    assert (seen["readings"], seen["new"], seen["certain"]) == (2, 2, True)
    assert ok(owner.get(f"{base}/glucose"))["count"] == 0
    file = ok(owner.post(f"{base}/glucose/import?name=first.csv", content=first))
    assert (file["added"], file["known"]) == (2, 0)
    refused(owner.post(f"{base}/glucose/import", content=first), 409, "readings_known")

    second = table([f"{today - timedelta(days=2)},07:00,fasting,5.5,mmol/l,duplicate",
                    f"{today},09:00,bedtime,6,mmol/l,new"])
    file2 = ok(owner.post(f"{base}/glucose/import?name=second.csv", content=second))
    assert (file2["added"], file2["known"]) == (1, 1)
    ok(owner.delete(f"{base}/glucose/files/{file['id']}"))
    found = ok(owner.get(f"{base}/glucose"))
    assert found["count"] == 2
    assert [one["name"] for one in found["files"]] == ["second.csv"]


def test_equal_values_at_different_times_are_not_duplicates(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    content = table([f"{today},07:00,fasting,5.5,mmol/l,",
                     f"{today},08:00,fasting,5.5,mmol/l,"])
    assert ok(owner.post(f"{base}/glucose/import", content=content))["added"] == 2
    refused(owner.post(f"{base}/glucose/import", content=content), 409, "readings_known")
    assert ok(owner.get(f"{base}/glucose"))["count"] == 2


def test_removed_reading_is_not_resurrected_by_import(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    content = table([f"{today},07:00,fasting,5.5,mmol/l,"])
    ok(owner.post(f"{base}/glucose/import", content=content))
    row = ok(owner.get(f"{base}/glucose/list"))["readings"][0]
    ok(owner.delete(f"{base}/glucose/{row['id']}"))
    assert ok(owner.get(f"{base}/glucose"))["count"] == 0
    refused(owner.post(f"{base}/glucose/import", content=content), 409, "readings_known")


def test_unknown_headings_can_be_mapped(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    content = b"A;B;C;D\n2026-03-05;;5.5;mmol/l\n"
    seen = ok(owner.post(f"{base}/glucose/preview?columns=date,,value,unit", content=content))
    assert seen["readings"] == 1
    assert seen["examples"][0]["value"] == 5.5
    assert seen["examples"][0]["unit"] == "mmol/l"
    assert seen["headings"] == ["A", "B", "C", "D"]


def test_manual_entry_validates_unit_and_day(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    refused(owner.post(f"{base}/glucose", json={
        "day": str(date.today()), "context": "fasting", "value": "5.5", "unit": "mmol/l",
        "time": "25:00"}), 422, "invalid")
    refused(owner.post(f"{base}/glucose", json={
        "day": str(date.today() + timedelta(days=1)), "context": "fasting",
        "value": "5.5", "unit": "mmol/l"}), 422, "invalid")
    refused(owner.post(f"{base}/glucose", json={
        "day": str(date.today()), "context": "fasting", "value": "5.5", "unit": "kg"}), 422,
        "unit_missing")
