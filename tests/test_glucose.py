from datetime import date, timedelta

import pytest
from conftest import ok, refused

from blutbild_buddy import texts
from blutbild_buddy.models import Person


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


def test_averages_and_their_texts_do_not_change_with_the_date_alone(family, home):
    """The six months count back from the newest reading, not from today."""
    owner, base = family["owner"], f"/api/people/{family['person']}"
    newest = date(2026, 11, 20)
    for day, value in ((date(2026, 5, 19), "20"), (date(2026, 5, 20), "5"), (newest, "7")):
        add(owner, base, day, value)
    app = home.app.state
    with app.database.read() as session:
        person, knowledge = session.get(Person, family["person"]), app.knowledge.knowledge(session)

        def on(day: date) -> dict:
            about = texts.facts_of(session, person, knowledge, "en", day)
            assert [(one.value, one.first) for one in about.results] == [(6, date(2026, 5, 20))]
            return {key: texts.basis(about.about(*key)) for key in about.everything(texts.KINDS)}

        first = on(newest)
        assert {("interpretation", "glucose_home_fasting"), ("area", "sugar"), ("overall", ""),
                ("holistic", "")} <= first.keys()
        assert on(newest + timedelta(days=1)) == first
        assert on(date(2027, 5, 5)) == first  # the day before the birthday
        # After six months without a reading, the average stays, but is too old.
        about = texts.facts_of(session, person, knowledge, "en", date(2027, 5, 21))
        assert not about.assessment.current
        assert [one.key for one in about.assessment.risks] == ["missing:sugar"]


@pytest.mark.parametrize("value", ["5.5", "5.555"])
def test_an_equal_same_day_reading_does_not_outdate_texts(family, home, value):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    day = date.today()

    def bases():
        with home.app.state.database.read() as session:
            person = session.get(Person, family["person"])
            knowledge = home.app.state.knowledge.knowledge(session)
            about = texts.facts_of(session, person, knowledge, "en", day)
            return {key: texts.basis(about.about(*key))
                    for key in about.everything(texts.KINDS)}

    add(owner, base, day, value, time="07:00")
    before = bases()
    add(owner, base, day, value, time="08:00")
    assert bases() == before
    found = ok(owner.get(f"{base}/glucose"))
    assert found["count"] == 2
    assert found["averages"][0]["readings"] == 2
    assert found["averages"][0]["value"] == float(value)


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


def test_a_row_that_stands_twice_in_the_file_is_one_reading(family):
    csv = ("Date;Time;Glucose mg/dl\n" + "01.12.2026;08:00;98\n" * 2 + "01.12.2026;08:00;99\n"
           + "02.12.2026;;98\n" * 2).encode()
    base = f"/api/people/{family['person']}/glucose"
    seen = ok(family["owner"].post(f"{base}/preview", content=csv))
    # Without a time, two equal readings can both be real.
    assert (seen["readings"], seen["new"]) == (4, 4)
    assert ok(family["owner"].post(f"{base}/import", content=csv))["added"] == 4
    refused(family["owner"].post(f"{base}/import", content=csv), 409, "readings_known")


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


def sugar(owner, base: str) -> tuple:
    found = ok(owner.get(f"{base}/results"))
    area = next(one for one in found["areas"] if one["id"] == "sugar")
    return (area["status"], area["reason"]), {
        one["key"]: (one["urgency"], one["reason"]) for one in found["risks"]}


def test_a_low_reading_is_not_hidden_by_the_average(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    for ago in range(1, 20):
        add(owner, base, today - timedelta(days=ago), "110", "mg/dl")
    assert sugar(owner, base)[1] == {}
    add(owner, base, today, "40", "mg/dl")
    assert sugar(owner, base) == (("notable", "glucose_low"), {
        "glucose:low": ("act", "glucose_low")})
    risk = ok(owner.get(f"{base}/results"))["risks"][0]
    assert risk["markers"] == ["glucose_home_fasting"]
    assert risk["detail"] == {"value": 40, "unit": "mg/dl", "day": str(today), "count": 1}
    # A later one that is fine, also with another context
    add(owner, base, today, "6", context="after_meal", time="09:00")
    assert sugar(owner, base) == (("watch", "glucose_low_once"), {
        "glucose:low": ("discuss", "glucose_low_once")})


def test_very_high_and_limits_of_single_readings(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    # Exactly at the limits, in both units
    add(owner, base, today, "70", "mg/dl")
    add(owner, base, today, "3.9", context="bedtime")
    add(owner, base, today, "20", context="random")
    assert sugar(owner, base)[1] == {}
    # The average is beyond the limit as well, but that is one risk.
    add(owner, base, today, "550", "mg/dl", "after_meal", "10:00")
    assert sugar(owner, base)[1] == {"glucose:high": ("act", "glucose_high")}


def test_old_single_readings_do_not_alarm(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    add(owner, base, today - timedelta(days=30), "40", "mg/dl")
    add(owner, base, today, "150", "mg/dl")
    assert sugar(owner, base)[1] == {}


def test_the_course_keeps_contexts_units_and_extremes_apart(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    assert ok(owner.get(f"{base}/glucose"))["courses"] == []
    add(owner, base, today - timedelta(days=400), "5")
    add(owner, base, today - timedelta(days=1), "45", "mg/dl", time="06:00")
    add(owner, base, today - timedelta(days=1), "105", "mg/dl", time="07:00")
    add(owner, base, today, "8", context="after_meal")

    fasting, meal = ok(owner.get(f"{base}/glucose"))["courses"]
    assert (fasting["context"], fasting["unit"], fasting["count"]) == ("fasting", "mg/dl", 3)
    # The low reading stays visible beside the average of the day.
    assert fasting["charts"]["quarter"] == {"step": "day", "lab": [], "points": [
        {"day": str(today - timedelta(days=1)), "readings": 2, "average": 75, "most": 105,
         "least": 45}]}
    # The older one was in mmol/l.
    assert fasting["charts"]["all"]["step"] == "week"
    assert 90 <= fasting["charts"]["all"]["points"][0]["average"] <= 90.2
    assert (meal["unit"], [*meal["charts"]]) == ("mmol/l", ["quarter"])
    assert fasting["limits"]["low"] == 70 and 360 <= fasting["limits"]["high"] <= 361
    assert meal["limits"]["high"] == 20 and 3.8 < meal["limits"]["low"] < 3.9
    assert fasting["target"] is None
    # One point is no course. The older reading is out of the twelve months.
    assert (fasting["simple"], meal["simple"]) == (None, None)

    ok(owner.put(f"{base}/ranges/glucose_home_fasting", json={"range": "70-130", "unit": "mg/dl"}))
    fasting, meal = ok(owner.get(f"{base}/glucose"))["courses"]
    assert (fasting["target"], meal["target"]) == ({"low": 70, "high": 130}, None)
    # The limits are for adults.
    ok(owner.patch(base, json={"birth_date": str(today - timedelta(days=3000))}))
    assert ok(owner.get(f"{base}/glucose"))["courses"][0]["limits"] == {"low": None, "high": None}


def seen_of(owner, base: str, text: str, query: str = "") -> dict:
    return ok(owner.post(f"{base}/glucose/preview{query}", content=text.encode()))


def test_files_of_common_meters(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    for text in (
            "Date,Time,Glucose (mg/dL)\n2026-03-05,07:30,110\n",
            "Device Timestamp,Record Type,Historic Glucose mg/dL,Scan Glucose mg/dL\n"
            "2026-03-05 07:30,1,,110\n",
            "Timestamp,Glucose Value (mg/dL),Insulin Value (u),Carb Value (grams),Low Glucose Alert"
            "\n2026-03-05T07:30:00,110,4,20,70\n",
            "Timestamp,Insulin Value (u),Glucose Value (mg/dL)\n2026-03-05T07:30:00,4,110\n",
            "Zeitstempel;Glukose;Einheit\n05.03.2026 07:30;110;mg/dl\n",
            "Datum/Uhrzeit;Blutzucker mg/dl\n05.03.2026 07:30;110\n",
            "Timestamp,Glucose Unit,Glucose\n2026-03-05 07:30,mg/dl,110\n"):
        seen = seen_of(owner, base, text)
        assert [(one["day"], one["time"], one["value"], one["unit"]) for one in seen["examples"]
                ] == [("2026-03-05", "07:30", 110, "mg/dl")], text


def test_contexts_in_words(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    words = ["Before breakfast", "Vor dem Frühstück", "post-meal", "Nach dem Abendessen",
             "Nüchtern", "Before bed", "45 g"]
    text = "Date,Time,Meal,Value,Unit\n" + "".join(
        f"2026-03-05,{hour + 10}:00,{one},110,mg/dl\n" for hour, one in enumerate(words))
    seen = ok(owner.post(f"{base}/glucose/import", content=text.encode()))
    assert seen["added"] == 6
    rows = ok(owner.get(f"{base}/glucose/list"))["readings"]
    assert [one["context"] for one in reversed(rows)] == [
        "before_meal", "before_meal", "after_meal", "after_meal", "fasting", "bedtime"]


def test_one_clear_date_decides_the_order(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    head = "Date,Value,Unit\n"
    for mark in "/-":
        unclear = f"03{mark}04{mark}2026,110,mg/dl\n"
        seen = seen_of(owner, base, head + unclear)
        assert (seen["order"], seen["first"]) == ("either", "2026-04-03")
        assert seen_of(owner, base, head + unclear, "?first=month")["first"] == "2026-03-04"
        seen = seen_of(owner, base, head + unclear + f"03{mark}15{mark}2026,111,mg/dl\n")
        assert (seen["order"], seen["first"]) == ("month", "2026-03-04")
    assert seen_of(owner, base, head + "03-04-26,110,mg/dl\n")["order"] == "either"


def test_a_deleted_reading_can_be_brought_back(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    content = table([f"{date.today()},07:00,fasting,5.5,mmol/l,back"])
    first = ok(owner.post(f"{base}/glucose/import", content=content))["id"]
    row = ok(owner.get(f"{base}/glucose/list"))["readings"][0]
    ok(owner.delete(f"{base}/glucose/{row['id']}"))
    path = f"{base}/glucose/preview"
    seen = ok(owner.post(path, content=content))
    assert (seen["new"], seen["removed"]) == (0, 1)
    assert ok(owner.post(f"{path}?removed=keep", content=content))["new"] == 1
    done = ok(owner.post(f"{base}/glucose/import?removed=keep", content=content))
    assert (done["added"], done["known"]) == (1, 0)
    ok(owner.delete(f"{base}/glucose/files/{first}"))
    rows = ok(owner.get(f"{base}/glucose/list"))["readings"]
    assert [(one["note"], one["file_id"]) for one in rows] == [("back", done["id"])]


@pytest.mark.parametrize(("text", "kind"), [
    ("Date,Time,Glucose (mg/dl)\n2026-03-05,07:00,98\n", "glucose"),
    ("Datum;Uhrzeit;Blutzucker;Einheit\n05.03.2026;07:00;5,5;mmol/l\n", "glucose"),
    ("Date;Heure;Glycémie (mg/dl)\n05/03/2026;07:00;98\n", "glucose"),
    ("Data;Ora;Glicemia\n05/03/2026;07:00;98\n", "glucose"),
    # LibreView: a line about the file first, and many rows without a reading
    ("Glucose Data,Created on,01-03-2026\n"
     "Device,Device Timestamp,Record Type,Historic Glucose mg/dL,Scan Glucose mg/dL,Notes\n"
     "Libre,05-03-2026 07:00,0,98,,\nLibre,05-03-2026 07:10,6,,,Walk\n", "glucose"),
    # Nothing says what was measured, but it can be read as glucose. The unit is missing.
    ("Date,Value\n2026-03-05,110\n", "glucose"),
    ("Date,Time,Systolic,Diastolic,Pulse\n2026-03-05,07:00,121,81,64\n", "pressure"),
    ("Datum;Blutdruck;Puls\n05.03.2026;121/81;64\n", "pressure"),
    # Two values that only fit to blood pressure
    ("Datum;Wert;Wert\n05.03.2026;121;81\n06.03.2026;124;79\n", "pressure"),
    ("Date,Value\n2026-03-05,121/81\n", "pressure"),
    # Both. It opens where such tables opened before.
    ("Date,Systolic,Diastolic,Glucose (mg/dl)\n2026-03-05,121,81,98\n", "pressure"),
    # A scale table opens the import of weight.
    ("Date,Weight\n2026-03-05,80\n", "weight"),
])
def test_upload_report_finds_the_import_of_a_table(family, text, kind):
    base = f"/api/people/{family['person']}"
    assert ok(family["owner"].post(f"{base}/tables", content=text.encode())) == {"kind": kind}


def test_a_table_that_cannot_be_read_is_refused(family):
    base = f"/api/people/{family['person']}"
    refused(family["owner"].post(f"{base}/tables", content=b"\x89PNG123"), 422, "sheet_picture")


def lab(owner, base: str, marker: str, value: str, unit: str, day: date) -> str:
    return ok(owner.post(f"{base}/results", json={
        "marker_id": marker, "name": "", "value": value, "unit": unit, "range": "",
        "date": str(day), "confirmed": True}))["id"]


def test_laboratory_values_stand_beside_the_readings_and_in_no_average(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()
    add(owner, base, today - timedelta(days=200), "100", "mg/dl")
    for context in ("fasting", "after_meal"):
        add(owner, base, today - timedelta(days=10), "100", "mg/dl", context)
    before = ok(owner.get(f"{base}/glucose"))
    fasting = lab(owner, base, "glucose_fasting", "6", "mmol/l", today - timedelta(days=5))
    # The same sample in the other unit is no second point, and "<" has no place on a scale.
    lab(owner, base, "glucose_fasting", "108", "mg/dl", today - timedelta(days=5))
    lab(owner, base, "glucose_fasting", "<40", "mg/dl", today - timedelta(days=4))
    older = lab(owner, base, "glucose_fasting", "90", "mg/dl", today - timedelta(days=150))
    lab(owner, base, "glucose_fasting", "90", "mg/dl", today - timedelta(days=2000))
    other = lab(owner, base, "glucose", "130", "mg/dl", today - timedelta(days=5))

    after = ok(owner.get(f"{base}/glucose"))
    assert after["averages"] == before["averages"]
    one, meal = after["courses"]
    shown = {name: [item["id"] for item in chart["lab"]] for name, chart in one["charts"].items()}
    assert shown == {"quarter": [fasting], "year": [older, fasting]}
    assert 107.9 < one["charts"]["quarter"]["lab"][0]["value"] < 108.2
    assert [item["id"] for item in meal["charts"]["quarter"]["lab"]] == [other]
    assert [chart["points"] for chart in one["charts"].values()] == [
        chart["points"] for chart in before["courses"][0]["charts"].values()]


def test_the_average_from_home_is_compared_with_the_hba1c(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    day = date.today() - timedelta(days=20)

    def compared():
        return ok(owner.get(f"{base}/glucose"))["hba1c"]

    def days(numbers, value: str, context: str):
        for ago in numbers:
            add(owner, base, day - timedelta(days=ago), value, "mg/dl", context)

    days(range(9), "150", "fasting")
    assert compared() is None
    result = lab(owner, base, "hba1c", "7", "%", day)
    # Neither newer readings nor much older ones belong to this HbA1c.
    add(owner, base, day + timedelta(days=1), "300", "mg/dl", "after_meal")
    add(owner, base, day - timedelta(days=100), "300", "mg/dl", "after_meal")
    few = compared()
    assert (few["state"], few["days"], few["readings"], few["average"]) == ("few", 9, 9, None)
    days(range(9, 12), "150", "fasting")
    assert compared()["state"] == "one_sided"
    days(range(12), "170", "after_meal")
    found = compared()
    assert (found["state"], found["average"], found["readings"]) == ("fits", 160, 24)
    assert found["expected"] == {"average": 154, "low": 123, "high": 185}
    assert found["result_id"] == result

    before = ok(owner.get(f"{base}/results"))["risks"]
    newer = lab(owner, base, "hba1c", "86", "mmol/mol", day)  # about 10 %
    found = compared()
    assert (found["result_id"], found["state"]) == (newer, "lower")
    assert 192 < found["expected"]["low"] < 194
    assert not [one for one in ok(owner.get(f"{base}/results"))["risks"]
                if one["key"].startswith("glucose") and one not in before]
    ok(owner.delete(f"{base}/results/{newer}"))
    newer = lab(owner, base, "hba1c", "5.2", "%", day)
    assert compared()["state"] == "higher"
    ok(owner.delete(f"{base}/results/{newer}"))
    lab(owner, base, "hba1c", "4.7", "%", day)
    assert compared()["state"] == "no_table"
    # The source is about adults.
    ok(owner.patch(base, json={"birth_date": str(day - timedelta(days=3000))}))
    assert compared() is None


def choose(client, marker: str, unit: str | None):
    return client.put("/api/me/units", json={"marker_id": marker, "unit": unit})


def test_everybody_sees_the_values_in_the_unit_they_chose(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    today = date.today()

    def result(client, one):
        return next(each for each in ok(client.get(f"{base}/results"))["results"]
                    if each["id"] == one)

    sugar = ok(owner.post(f"{base}/results", json={
        "marker_id": "hba1c", "name": "", "value": "6.5", "unit": "%", "range": "4-5.6",
        "date": str(today - timedelta(days=9)), "confirmed": True}))["id"]
    fasting = lab(owner, base, "glucose_fasting", "126", "mg/dl", today)
    add(owner, base, today, "7", "mmol/l", "fasting")
    plain = result(owner, sugar)
    assert "original" not in plain

    # One choice for everything that is compared with blood glucose, and only for this account.
    ok(choose(owner, "glucose_fasting", "mg/dl"))
    ok(choose(owner, "hba1c", "mmol/mol"))
    mine = ok(owner.get("/api/me"))["units"]
    assert mine["glucose"] == mine["glucose_home_fasting"] == "mg/dl"
    shown = result(owner, sugar)
    assert (shown["value"], shown["unit"]) == (48, "mmol/mol")
    assert (shown["range"]["low"], shown["range"]["high"], shown["range"]["unit"]) == (
        20, 38, "mmol/mol")
    assert (shown["original"]["value"], shown["original"]["unit"]) == (6.5, "%")
    assert shown["status"] == plain["status"] == "above"
    assert shown["estimate"] == {"average": 140, "low": 111.5, "high": 168.5, "unit": "mg/dl"}
    assert "original" not in result(owner, fasting)
    assert result(family["viewer"], sugar) == plain | {
        "estimate": result(family["viewer"], sugar)["estimate"]}

    summary = ok(owner.get(f"{base}/glucose"))
    course = summary["courses"][0]
    assert course["unit"] == summary["averages"][0]["unit"] == summary["hba1c"]["unit"] == "mg/dl"
    assert summary["averages"][0]["value"] == 126
    assert ok(owner.get(f"{base}/glucose/list"))["readings"][0]["value"] == 126
    # What is corrected or exported is what was printed.
    assert ok(owner.get(f"{base}/results/{sugar}"))["value"] == 6.5

    ok(choose(owner, "hba1c", None))
    assert result(owner, sugar) == plain | {"estimate": shown["estimate"]}
    refused(choose(owner, "hba1c", "mg/dl"), 422, "invalid")
    refused(choose(owner, "tsh", "mU/l"), 422, "invalid")  # every unit gives the same number
    refused(choose(owner, "nothing", "mg/dl"), 422, "invalid")


def test_a_chosen_unit_draws_one_line_and_leaves_apart_what_cannot_be_converted(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    day = date.today() - timedelta(days=20)
    first = lab(owner, base, "hba1c", "5.9", "%", day)
    second = lab(owner, base, "hba1c", "41", "mmol/mol", day)
    cells = lab(owner, base, "neutrophils", "4.2", "10³/µl", day)
    share = lab(owner, base, "neutrophils", "60", "%", day)
    below = lab(owner, base, "creatinine", "<0.5", "mg/dl", day)
    for marker, unit in (("hba1c", "%"), ("neutrophils", "/µl"), ("creatinine", "µmol/l")):
        ok(choose(owner, marker, unit))
    rows = ok(owner.get(f"{base}/results"))["results"]
    found = {one["id"]: one for one in rows}
    assert "same" not in found[first]
    assert found[second]["same"] == {"value": 5.9, "unit": "%"}
    # The value that was printed in the chosen unit is the newest one.
    assert [one["id"] for one in rows if one["marker_id"] == "hba1c"] == [second, first]
    assert (found[cells]["value"], found[cells]["unit"]) == (4200, "/µl")
    assert (found[share]["value"], found[share]["unit"]) == (60, "%")
    assert (found[below]["sign"], found[below]["value"]) == ("<", 44.2)


def test_no_estimate_for_children_or_outside_of_the_source(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    day = date.today() - timedelta(days=20)
    lab(owner, base, "hba1c", "4.7", "%", day)
    lab(owner, base, "hba1c", "<5", "%", day)

    def estimates():
        return [one["estimate"] for one in ok(owner.get(f"{base}/results"))["results"]
                if "estimate" in one]

    assert estimates() == []
    lab(owner, base, "hba1c", "7", "%", day)
    assert estimates() == [{"average": 154, "low": 123, "high": 185, "unit": "mg/dl"}]
    ok(owner.patch(base, json={"birth_date": str(day - timedelta(days=3000))}))
    assert estimates() == []
