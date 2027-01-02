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


def facts(home, person, areas=()):
    from blutbild_buddy import assistant, texts
    from blutbild_buddy.models import Person

    with home.app.state.database.read() as db:
        about = texts.facts_of(db, db.get(Person, person),
                               home.app.state.knowledge.knowledge(db), "en")
        return about, assistant.facts(about, list(areas))[0]


def test_the_language_model_knows_the_course_and_the_risks(home, family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 170}))
    add(owner, base, date.today() - timedelta(days=240), "100")
    add(owner, base, date.today(), "92")
    # Weight belongs to no area, so it is there whatever area was chosen.
    for areas in ((), ("lipids",)):
        about, known = facts(home, family["person"], areas)
        assert "obesity range" in known and "8% less than on" in known
        assert "100 kg (readings: 1)" in known and "92 kg (readings: 1)" in known
    for key in ("weight:obesity", "weight:loss"):
        text = about.risk(key)
        assert "No reason for a warning" not in text and "0 results" not in text
        assert "Name none for it" in text
    assert "Weight at home" in about.overall()


def test_a_new_weight_alone_does_not_make_texts_outdated(home, family):
    from blutbild_buddy import texts

    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 170}))

    def now():
        return texts.basis(facts(home, family["person"])[0].overall())

    add(owner, base, date.today() - timedelta(days=3), "80")
    before = now()
    add(owner, base, date.today() - timedelta(days=2), "80.4")
    assert now() == before
    add(owner, base, date.today() - timedelta(days=1), "87")  # obesity now
    obese = now()
    assert obese != before
    add(owner, base, date.today(), "87.3")
    assert now() == obese


def test_weight_loss_details_alone_do_not_make_texts_outdated(home, family):
    from blutbild_buddy import texts

    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 170}))
    add(owner, base, date.today() - timedelta(days=240), "100")
    add(owner, base, date.today(), "94")
    before_about = facts(home, family["person"])[0]
    assert "weight:loss" in {one.key for one in before_about.assessment.risks}
    before = texts.basis(before_about.overall())
    add(owner, base, date.today(), "93", time="08:00")
    after_about = facts(home, family["person"])[0]
    assert "weight:loss" in {one.key for one in after_about.assessment.risks}
    assert texts.basis(after_about.overall()) == before


def test_the_preferred_unit_is_only_for_showing(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    add(owner, base, date.today() - timedelta(days=1), "82.4")
    add(owner, base, date.today(), "80")
    ok(owner.put("/api/me/units", json={"marker_id": "weight", "unit": "lb"}))
    found = ok(owner.get(f"{base}/weight"))
    assert found["unit"] == "lb"
    assert (found["newest"]["value"], found["newest"]["unit"]) == (176.4, "lb")
    assert found["newest"]["original"] == {"value": 80, "unit": "kg"}
    assert found["charts"]["quarter"]["points"][-1]["average"] == round(80 / 0.45359237, 2)
    rows = ok(owner.get(f"{base}/weight/list"))["readings"]
    assert [one["value"] for one in rows] == [176.4, 181.7]
    # Others see their own unit.
    assert ok(family["viewer"].get(f"{base}/weight"))["newest"]["unit"] == "kg"


def test_an_old_weight_says_nothing_about_today(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 170}))
    add(owner, base, date.today() - timedelta(days=400), "100")
    assert ok(owner.get(f"{base}/results"))["risks"] == []


def test_only_the_column_with_the_weight_is_used(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    for head, row in (
            ("Date,Value,Weight (kg)", "2026-03-05,12,80"),
            ("Date,Weight Change (kg),Weight (kg)", "2026-03-05,0.5,80"),
            ("Date,Fat-free Body Weight(kg),Weight(kg)", "2026-03-05,60,80"),
            ("Datum;Gewicht Fett (kg);Gewicht (kg)", "05.03.2026;20,5;80"),
            ("Datum;Messwert;Einheit", "05.03.2026;80;kg")):
        content = table([row], head)
        assert ok(owner.post(f"{base}/tables", content=content)) == {"kind": "weight"}
        seen = ok(owner.post(f"{base}/weight/preview", content=content))
        assert [one["value"] for one in seen["examples"]] == [80], head
    # The others are unknown, but the language model is asked about the right kind of table.
    for head, row in (("Data;Peso (kg)", "05/03/2026;80"),
                      ("Time of Measurement,Weight(kg)", "2026-03-05 07:01:00,80")):
        assert ok(owner.post(f"{base}/tables", content=table([row], head))) == {"kind": "weight"}


def ask_model(home, owner, model, base, kind, content, holds):
    import json

    asked = []

    def reply(body):
        asked.append(body["messages"][-1]["content"])
        return json.dumps({"columns": [
            {"number": number, "holds": one} for number, one in enumerate(holds, 1)]})

    model.otherwise = reply
    task = ok(owner.post(f"{base}/{kind}/columns", content=content))["task"]
    home.work()
    found = next(one for one in ok(owner.get("/api/tasks"))["tasks"] if one["id"] == task)
    return found, asked[0]


def test_the_language_model_finds_unknown_columns(home, family, model):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    for kind, content, holds, value in (
            ("weight", b"Quando;Peso (kg)\n05/03/2026;80,5\n14/03/2026;81\n",
             ["date", "value"], 80.5),
            ("glucose", b"Quando;Prima;Unita\n05/03/2026;110;mg/dl\n14/03/2026;99;mg/dl\n",
             ["date", "value", "unit"], 110)):
        assert not ok(owner.post(f"{base}/{kind}/preview", content=content))["certain"]
        found, asked = ask_model(home, owner, model, base, kind, content, holds)
        assert found["outcome"] == {"columns": holds} and "1: Quando" in asked
        seen = ok(owner.post(f"{base}/{kind}/preview?columns={','.join(holds)}", content=content))
        assert (seen["new"], seen["examples"][0]["value"]) == (2, value)
        assert ok(owner.get(f"{base}/{kind}"))["count"] == 0  # nothing is saved by itself
    # An answer that cannot be true is not used.
    for kind, holds in (("weight", ["date", "value", "value"]), ("glucose", ["date", "other"])):
        found, _asked = ask_model(home, owner, model, base, kind, b"A;B;C\n05/03/2026;8;9\n", holds)
        assert (found["state"], found["error"]) == ("failed", "columns_unknown")


def test_the_weight_of_a_profile_survives_the_upgrade(folder):
    import sqlite3

    from alembic import command

    from blutbild_buddy import db

    command.upgrade(db._alembic(folder.database), "0013")
    connection = sqlite3.connect(folder.database)
    connection.execute(
        "INSERT INTO accounts (id, name, name_key, password_hash, is_admin, created_at, "
        "password_changed_at) VALUES ('a', 'Olga', 'olga', '', 0, '2026-01-01', '2026-01-01')")
    connection.execute("INSERT INTO people (id, owner_id, name, weight_kg, context, created_at) "
                       "VALUES ('p', 'a', 'Alex Sample', 82.5, '', '2026-01-01')")
    connection.commit()
    connection.close()
    db.upgrade(folder)
    connection = sqlite3.connect(folder.database)
    assert connection.execute("SELECT weight_kg FROM people").fetchall() == [(82.5,)]
    assert connection.execute("SELECT count(*) FROM weight_readings").fetchone() == (0,)
    connection.close()


def losses(owner, base):
    return [(one["key"], one["detail"]["before_value"], one["detail"]["percent"])
            for one in ok(owner.get(f"{base}/results"))["risks"] if "loss" in one["key"]]


def test_a_fast_loss_is_a_risk_of_its_own(home, family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    for ago, value in ((60, "80"), (40, "79"), (20, "75.5"), (0, "75")):
        add(owner, base, date.today() - timedelta(days=ago), value)
    assert losses(owner, base) == [("weight:fast_loss", 80, 6.2)]
    text = facts(home, family["person"])[0].risk("weight:fast_loss")
    assert "within 6 months" in text and "No reason for a warning" not in text
    # It is not shown a second time as a slow one.
    add(owner, base, date.today() - timedelta(days=240), "82")
    assert [one[0] for one in losses(owner, base)] == ["weight:fast_loss"]


def test_two_readings_are_enough_for_a_fast_loss(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    add(owner, base, date.today() - timedelta(days=30), "80")
    add(owner, base, date.today() - timedelta(days=1), "76")  # exactly 5%
    assert losses(owner, base) == []
    add(owner, base, date.today(), "75")
    assert losses(owner, base) == []  # the one before does not say the same yet
    add(owner, base, date.today(), "74.9", time="08:00")
    assert losses(owner, base) == [("weight:fast_loss", 80, 6.4)]


def test_one_wrong_reading_is_no_fast_loss(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    for ago, value in ((50, "80"), (40, "110"), (30, "80.5"), (10, "80")):
        add(owner, base, date.today() - timedelta(days=ago), value)
    assert losses(owner, base) == []  # somebody else was on the scale 40 days ago
    add(owner, base, date.today(), "30")
    assert losses(owner, base) == []  # and today


KEY = "weight:obesity"


def bmi_risk(owner, base):
    """(the list that it is in, the risk)"""
    found = ok(owner.get(f"{base}/results"))
    return next(((name, one) for name in ("risks", "settled") for one in found[name]
                 if one["key"] == KEY), (None, None))


def clarify(owner, base, note="Known", day=None):
    ok(owner.put(f"{base}/risks/{KEY}/clarified",
                 json={"date": str(day or date.today()), "note": note}))


def state(owner, base):
    where, risk = bmi_risk(owner, base)
    return where, risk["clarified"] and risk["clarified"]["open_again"]


def test_a_clarified_bmi_stays_quiet_with_new_weights(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 180}))
    add(owner, base, date.today() - timedelta(days=9), "100")  # BMI 30.9
    assert state(owner, base) == ("risks", None)
    refused(owner.put(f"{base}/risks/{KEY}/clarified",
                      json={"date": str(date.today()), "note": " "}), 422, "invalid")
    clarify(owner, base)
    where, risk = bmi_risk(owner, base)
    assert where == "settled"
    said = risk["clarified"]
    assert (said["value"], said["unit"], said["bmi"], said["next"], said["by"]) == (
        100, "kg", 30.9, 35, "Olga")
    add(owner, base, date.today() - timedelta(days=8), "105")  # exactly 5% more
    assert state(owner, base) == ("settled", None)
    assert bmi_risk(owner, base)[1]["detail"]["value"] == 32.4  # still shown as it is
    assert ok(owner.get(f"{base}/weight"))["bmi"]["category"] == "obesity"
    # Another note does not move the weight that it is compared with.
    clarify(owner, base, "Known for years")
    assert bmi_risk(owner, base)[1]["clarified"]["value"] == 100
    add(owner, base, date.today() - timedelta(days=7), "105.1")
    assert state(owner, base) == ("risks", "weight")
    assert bmi_risk(owner, base)[1]["clarified"]["note"] == "Known for years"
    # Clarified again, it is about the new weight.
    clarify(owner, base)
    assert bmi_risk(owner, base)[1]["clarified"]["value"] == 105.1
    add(owner, base, date.today() - timedelta(days=6), "80")
    assert state_or_none(owner, base) is None  # no obesity any more
    add(owner, base, date.today() - timedelta(days=5), "104")
    assert state(owner, base) == ("settled", None)
    ok(owner.delete(f"{base}/risks/{KEY}/clarified"))
    assert state(owner, base) == ("risks", None)
    refused(owner.delete(f"{base}/risks/{KEY}/clarified"), 404, "not_found")


def state_or_none(owner, base):
    return bmi_risk(owner, base)[0]


def test_the_next_class_of_the_bmi_opens_it_again(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 180}))
    for before, after, reached in (("112", "113.4", 35), ("129", "129.6", 40)):
        add(owner, base, date.today(), before, time=f"0{reached % 7 + 1}:00")
        clarify(owner, base)
        assert bmi_risk(owner, base)[1]["clarified"]["next"] == reached
        add(owner, base, date.today(), after, time=f"0{reached % 7 + 1}:30")
        assert state(owner, base) == ("risks", "bmi"), after
    # Beyond the last class, only the weight counts.
    clarify(owner, base)
    assert bmi_risk(owner, base)[1]["clarified"]["next"] is None
    add(owner, base, date.today(), "137", time="08:00")
    assert state(owner, base) == ("risks", "weight")


def test_a_clarified_bmi_was_about_one_weight_and_one_height(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 180}))
    add(owner, base, date.today() - timedelta(days=1), "220.5", "lb")
    clarify(owner, base)
    add(owner, base, date.today(), "101")
    assert state(owner, base) == ("settled", None)
    ok(owner.patch(base, json={"height_cm": 168}))  # BMI 35.8 with the right height
    assert state(owner, base) == ("risks", "bmi")
    ok(owner.patch(base, json={"height_cm": 180}))
    # The unit of the account is used for the weight at that time as well.
    ok(owner.put("/api/me/units", json={"marker_id": "weight", "unit": "kg"}))
    assert bmi_risk(owner, base)[1]["clarified"]["value"] == 100
    # A reading that is removed was a mistake, so what was said about it does not count.
    rows = ok(owner.get(f"{base}/weight/list"))["readings"]
    ok(owner.delete(f"{base}/weight/{rows[-1]['id']}"))
    assert state(owner, base) == ("risks", "removed")


def test_only_the_bmi_can_be_clarified_and_a_loss_stays_open(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    body = {"date": str(date.today()), "note": "Known"}
    refused(owner.put(f"{base}/risks/{KEY}/clarified", json=body), 409, "nothing_to_clarify")
    ok(owner.patch(base, json={"height_cm": 170}))
    add(owner, base, date.today() - timedelta(days=240), "110")
    add(owner, base, date.today() - timedelta(days=200), "109")
    ok(owner.put(f"{base}/risks/{KEY}/discussed", json={"date": str(date.today())}))
    clarify(owner, base)
    add(owner, base, date.today(), "95")
    refused(owner.put(f"{base}/risks/weight:loss/clarified", json=body), 409,
            "nothing_to_clarify")
    assert state(owner, base) == ("settled", None)
    assert [one[0] for one in losses(owner, base)] == ["weight:loss"]
    refused(family["viewer"].put(f"{base}/risks/{KEY}/clarified", json=body), 403, "not_allowed")
    # What was discussed before belongs to the lower weight, once it is open again.
    assert bmi_risk(owner, base)[1]["discussed"]
    add(owner, base, date.today(), "120", time="08:00")
    assert state(owner, base) == ("risks", "bmi")
    assert bmi_risk(owner, base)[1]["discussed"] is None


def test_the_language_model_knows_that_a_bmi_was_clarified(home, family):
    from blutbild_buddy import texts

    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"height_cm": 180}))
    add(owner, base, date.today() - timedelta(days=2), "100")
    clarify(owner, base, "Muscles, says the doctor")
    for areas in ((), ("lipids",)):
        about, known = facts(home, family["person"], areas)
        assert "Points found by the rules" not in known
        assert "Clarified with a doctor, not open any more:" in known
        assert "Muscles, says the doctor" in known
    assert "Muscles, says the doctor" in about.overall()
    text = about.risk(KEY)
    assert "so it is not open" in text and "nothing else is open here" in text
    before = [texts.basis(one) for one in (text, about.overall())]
    add(owner, base, date.today() - timedelta(days=1), "101")
    about = facts(home, family["person"])[0]
    assert [texts.basis(one) for one in (about.risk(KEY), about.overall())] == before
    add(owner, base, date.today(), "106")
    about, known = facts(home, family["person"])
    assert "It is open again" in about.risk(KEY) and "Points found by the rules" in known
