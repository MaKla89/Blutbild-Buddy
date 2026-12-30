"""Blood pressure and pulse from home: files, averages, risks and texts."""

import io
import json
from datetime import date, datetime, time, timedelta

import pytest
from conftest import ok, refused
from openpyxl import Workbook, load_workbook

from blutbild_buddy import pressure, pressure_file, sheets
from blutbild_buddy.pressure import Reading

TODAY = date(2026, 6, 30)


def read(content: bytes, **more):
    return pressure_file.understand(sheets.read(content), TODAY, **more)


def values(found):
    return [(one.day.isoformat(), one.time, one.systolic, one.diastolic, one.pulse)
            for one in found.readings]


def pdf(*lines) -> bytes:
    """(x, y, text)"""
    text = b"BT /F 10 Tf\n" + b"".join(
        b"1 0 0 1 %d %d Tm (%s) Tj\n" % (x, y, one.encode("cp1252").replace(b"(", b"\\(")
                                          .replace(b")", b"\\)")) for x, y, one in lines) + b"ET"
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
             b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources"
             b"<</Font<</F 5 0 R>>>>>>",
             b"<</Length %d>>stream\n%s\nendstream" % (len(text), text),
             b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"]
    out, starts = b"%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        starts.append(len(out))
        out += b"%d 0 obj%sendobj\n" % (number, part)
    table = b"".join(b"%010d 00000 n \n" % one for one in starts)
    return out + (b"xref\n0 6\n0000000000 65535 f \n%strailer<</Size 6/Root 1 0 R>>\n"
                  b"startxref\n%d\n%%%%EOF" % (table, len(out)))


def excel(*sheets_) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets_:
        page = book.create_sheet(name)
        for row in rows:
            page.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


OMRON = b"""Date,Time,Systolic (mmHg),Diastolic (mmHg),Pulse (bpm),Irregular heartbeat,TruRead,Notes
02 Feb 2026,07:12,128,82,64,-,-,after coffee
02 Feb 2026,21:40,133,85,70,Detected,-,-
"""


def test_omron_table():
    found = read(OMRON)
    assert found.layout.certain
    assert values(found) == [("2026-02-02", "07:12", 128, 82, 64),
                             ("2026-02-02", "21:40", 133, 85, 70)]
    assert [one.irregular for one in found.readings] == [False, True]
    assert [one.note for one in found.readings] == ["after coffee", ""]
    assert [one.when for one in found.readings] == ["morning", "evening"]


@pytest.mark.parametrize("code", ["utf-8-sig", "utf-16", "cp1252"])
def test_german_table(code):
    text = ('"Datum";"Uhrzeit";"Systolisch";"Diastolisch";"Puls";"Unregelmäßiger Herzschlag"\n'
            '"2 Mai 2026";"7:12";"128";"82";"64";""\n"03.05.2026";"19:12";"131";"84";"61";"1"\n')
    found = read(text.encode(code))
    assert found.layout.certain
    assert values(found) == [("2026-05-02", "07:12", 128, 82, 64),
                             ("2026-05-03", "19:12", 131, 84, 61)]
    assert found.readings[1].irregular


def test_both_numbers_in_one_cell_and_the_american_clock():
    found = read(b"Date,Time,Reading,Heart Rate\n03/14/2026,7:12 AM,130 Sys / 87 Dia,64\n"
                 b"03/15/2026,9:05 PM,131/88,66\n")
    assert found.order == "month"
    assert values(found) == [("2026-03-14", "07:12", 130, 87, 64),
                             ("2026-03-15", "21:05", 131, 88, 66)]


def test_day_and_month_can_be_unclear():
    table = b"Date,Sys,Dia\n03/04/2026,130,80\n04/04/2026,131,81\n"
    assert read(table).order == "either"
    assert read(table).readings[0].day == date(2026, 4, 3)
    assert read(table, month_first=True).readings[0].day == date(2026, 3, 4)


def test_hyphens_can_be_the_american_order_as_well():
    table = b"Date,Sys,Dia\n03-04-2026,130,80\n"
    assert read(table).order == "either"
    assert read(table).readings[0].day == date(2026, 4, 3)
    found = read(table + b"03-15-2026,131,81\n")
    assert (found.order, found.problems) == ("month", [])
    assert [one.day for one in found.readings] == [date(2026, 3, 4), date(2026, 3, 15)]
    # Without headings, the column is found as well.
    assert read(b"03-15-2026,131,81\n03-16-2026,128,79\n").readings[0].day == date(2026, 3, 15)


def test_excel_with_morning_and_evening_side_by_side():
    head = ["Datum", "RR sys", "dia", "Puls", "RR sys", "dia", "Puls"]
    january = [["Mein Blutdruck"], [None, "morgens", None, None, "abends"], head,
               [datetime(2026, 1, 1), 121, 80, 60, 131, 85, 70],
               [datetime(2026, 1, 2)],
               [datetime(2026, 1, 3), 122, 81, 61, None, None, None]]
    february = [head, [datetime(2026, 2, 1), 125, 82, 62, 128, 83, 66]]
    found = read(excel(("Januar", january), ("Februar", february), ("Info", [["Hallo", "Welt"]])))
    assert found.layout.certain and found.skipped == ["Info"]
    assert [(one.day.month, one.day.day, one.when, one.systolic) for one in found.readings] == [
        (1, 1, "morning", 121), (1, 1, "evening", 131), (1, 3, "morning", 122),
        (2, 1, "", 125), (2, 1, "", 128)]


def test_excel_with_real_times_and_a_date_only_once():
    found = read(excel(("", [["Datum", "Uhrzeit", "Blutdruck", "Puls"],
                             [datetime(2026, 1, 5), time(7, 5), "128/82", 60],
                             [None, time(19, 5), "130 / 82", 61.0]])))
    assert values(found) == [("2026-01-05", "07:05", 128, 82, 60),
                             ("2026-01-05", "19:05", 130, 82, 61)]


def test_rows_that_cannot_be_right_are_named():
    found = read(b"Date,Sys,Dia,Pulse\n2026-01-01,120,80,60\n2026-01-02,80,120,60\n"
                 b"2026-01-03,1200,80,60\n2027-01-03,120,80,60\n,,,\n2026-01-04,,,\n"
                 b"soon,121,80,60\n2026-01-06,121,80,60\n")
    assert [one.day.day for one in found.readings] == [1, 6]
    assert [(one["row"], one["code"]) for one in found.problems] == [
        (3, "odd"), (4, "numbers"), (5, "future"), (7, "date")]


def test_pdf_as_a_table():
    lines = [(40, 800, "Blutdruckbericht"), (40, 785, "01.03.2026 - 31.03.2026"),
             (40, 770, "Durchschnitt 128 / 82 mmHg 64 bpm"), (40, 750, "Datum"),
             (120, 750, "Zeit"), (200, 750, "SYS (mmHg)"), (300, 750, "DIA (mmHg)"),
             (400, 750, "Puls (bpm)"), (40, 600, "Seite 1 von 10")]
    for one in range(3):
        lines += [(40, 730 - one * 15, f"0{one + 1}.03.2026"), (120, 730 - one * 15, "07:10"),
                  (200, 730 - one * 15, str(128 + one)), (300, 730 - one * 15, "82"),
                  (400, 730 - one * 15, "64")]
    found = read(pdf(*lines))
    assert found.layout.certain
    assert values(found) == [(f"2026-03-0{one + 1}", "07:10", 128 + one, 82, 64)
                             for one in range(3)]


def test_pdf_with_the_date_above_several_readings():
    found = read(pdf((40, 800, "Blood pressure report"), (40, 780, "2 Mar 2026"),
                     (60, 760, "7:15 AM"), (160, 760, "133/85 mmHg"), (300, 760, "66 bpm"),
                     (60, 745, "8:15 PM"), (160, 745, "129/81 mmHg"), (300, 745, "61 bpm")))
    assert values(found) == [("2026-03-02", "07:15", 133, 85, 66),
                             ("2026-03-02", "20:15", 129, 81, 61)]


@pytest.mark.parametrize(("content", "code"), [
    (pdf((40, 800, "x")), "sheet_no_text"), (b"\x89PNG\r\n", "sheet_picture"),
    (b"PK\x03\x04 broken", "sheet_broken"), (b"%PDF- broken", "sheet_broken"),
    (b"hello", "sheet_unknown"), (b"\xd0\xcf\x11\xe0 old", "sheet_old"), (b"", "sheet_unknown"),
])
def test_files_that_cannot_be_read(content, code):
    with pytest.raises(sheets.SheetProblem) as caught:
        sheets.read(content)
    assert caught.value.code == code
    with pytest.raises(sheets.SheetProblem) as caught:
        sheets.read_apart(io.BytesIO(content))
    assert caught.value.code == code


def test_nothing_is_imported_twice():
    first = read(OMRON).readings
    assert pressure_file.compare(first, first).fresh == []
    assert pressure_file.compare([*first, *first], []).fresh == first
    # Without a time, two equal readings on one day are two readings.
    plain = [Reading(TODAY, None, 120, 80)] * 2
    assert pressure_file.compare(plain, []).fresh == plain
    assert pressure_file.compare(plain, plain[:1]).fresh == plain[:1]


# Averages


def many(*blocks, last=TODAY, per_day=2):
    """Readings on every day: (days, systolic, diastolic), oldest first."""
    found, day = [], last - timedelta(sum(one[0] for one in blocks) - 1)
    for days, systolic, diastolic in blocks:
        for _ in range(days):
            found += [Reading(day, f"{7 + 12 * one:02}:00", systolic, diastolic, 60)
                      for one in range(per_day)]
            day += timedelta(1)
    return found


def test_every_day_counts_the_same():
    day = date(2026, 1, 1)
    found = [Reading(day, None, 120, 80)] * 9 + [Reading(day + timedelta(1), None, 140, 90)]
    assert pressure.average(found) == {"systolic": 130, "diastolic": 85, "pulse": None}


def test_periods_from_the_last_days_to_everything():
    found = pressure.periods(many((300, 140, 90), (90, 130, 82), (23, 126, 80), (7, 120, 76)), {})
    assert [one.name for one in found] == ["week", "month", "quarter", "year", "all"]
    assert [one.average["systolic"] for one in found] == [120, 125, 128, 136, 137]
    assert found[0].days == 7 and found[1].before == {
        "systolic": 130, "diastolic": 82, "pulse": 60}


def test_the_first_day_of_a_new_series_does_not_count():
    old = many((3, 120, 80), last=TODAY - timedelta(100))
    new = many((1, 180, 100), (6, 130, 80))
    assert pressure.periods([*old, *new], {})[0].average["systolic"] == 130
    assert pressure.periods(many((1, 180, 100), (1, 130, 80)), {})[0].average["systolic"] == 155


# In the app


def table(rows) -> bytes:
    return ("Date,Time,Systolic,Diastolic,Pulse\n" + "".join(
        f"{one.day},{one.time},{one.systolic},{one.diastolic},{one.pulse}\n"
        for one in rows)).encode()


@pytest.fixture
def person(family):
    owner, base = family["owner"], f"/api/people/{family['person']}"
    ok(owner.patch(base, json={"birth_date": "1970-01-01", "sex": "female"}))

    def send(*blocks, last=None, **more):
        rows = many(*blocks, last=last or date.today(), **more)
        return ok(owner.post(f"{base}/readings", content=table(rows)))

    return owner, base, send


def heart(owner, base):
    found = ok(owner.get(f"{base}/results"))
    area = next(one for one in found["areas"] if one["id"] == "heart")
    return (area["status"], area["reason"]), {
        one["key"]: (one["urgency"], one["reason"], one["markers"]) for one in found["risks"]}


BOTH = ["systolic", "diastolic"]


def test_import_and_removal(person):
    owner, base, send = person
    seen = ok(owner.post(f"{base}/readings/preview", content=OMRON))
    assert (seen["readings"], seen["new"], seen["certain"]) == (2, 2, True)
    assert seen["headings"][0] == "Date" and seen["average"]["systolic"] == 131
    assert ok(owner.get(f"{base}/readings"))["count"] == 0  # nothing was saved
    file = ok(owner.post(f"{base}/readings?name=C:\\x\\Omron.csv", content=OMRON))
    assert (file["added"], file["known"]) == (2, 0)
    refused(owner.post(f"{base}/readings", content=OMRON), 409, "readings_known")
    more = OMRON + b"03 Feb 2026,07:00,125,80,60,-,-,-\n"
    assert ok(owner.post(f"{base}/readings", content=more))["added"] == 1
    found = ok(owner.get(f"{base}/readings"))
    assert [(one["name"], one["readings"]) for one in found["files"]] == [
        ("readings", 1), ("Omron.csv", 2)]
    rows = ok(owner.get(f"{base}/readings/list"))["readings"]
    assert [one["time"] for one in rows] == ["07:00", "21:40", "07:12"]
    ok(owner.delete(f"{base}/readings/{rows[0]['id']}"))
    ok(owner.delete(f"{base}/readings/files/{file['id']}"))
    # The second file holds the readings of the first one as well, so they stay.
    found = ok(owner.get(f"{base}/readings"))
    assert [(one["name"], one["readings"]) for one in found["files"]] == [("readings", 2)]
    ok(owner.delete(f"{base}/readings/files/{found['files'][0]['id']}"))
    assert ok(owner.get(f"{base}/readings"))["count"] == 0
    refused(owner.delete(f"{base}/readings/{rows[0]['id']}"), 404, "not_found")


def test_a_single_reading_can_be_typed_in(person):
    owner, base, _send = person
    one = {"day": "2026-02-01", "time": "07:12", "systolic": 128, "diastolic": 82, "pulse": 64}
    saved = ok(owner.post(f"{base}/readings/one", json=one | {"note": " after coffee "}))
    refused(owner.post(f"{base}/readings/one", json=one), 409, "reading_known")
    for wrong in ({"systolic": 80}, {"diastolic": 5}, {"pulse": 900}):
        refused(owner.post(f"{base}/readings/one", json=one | wrong), 422, "odd")
    refused(owner.post(f"{base}/readings/one", json=one | {"day": "2999-01-01"}), 422, "invalid")
    row, = ok(owner.get(f"{base}/readings/list"))["readings"]
    assert (row["id"], row["pulse"], row["note"]) == (saved["id"], 64, "after coffee")
    # Deleted by mistake, and typed in again.
    ok(owner.delete(f"{base}/readings/{row['id']}"))
    assert ok(owner.post(f"{base}/readings/one", json=one)) == saved
    # Without a time, two equal ones can both be real. The part of the day still counts.
    late = one | {"time": None, "part": "evening"}
    for _ in range(2):
        ok(owner.post(f"{base}/readings/one", json=late))
    found = ok(owner.get(f"{base}/readings"))
    assert (found["count"], found["files"]) == (3, [])
    assert found["periods"][-1]["evening"]["systolic"] == 128


def test_a_file_does_not_take_a_reading_that_was_typed_in(person):
    owner, base, _send = person
    seen = ok(owner.post(f"{base}/readings/preview", content=OMRON))["examples"][0]
    ok(owner.post(f"{base}/readings/one", json={
        name: seen[name] for name in ("day", "time", "systolic", "diastolic", "pulse")}))
    assert ok(owner.post(f"{base}/readings/preview", content=OMRON))["new"] == 1
    file = ok(owner.post(f"{base}/readings", content=OMRON))
    assert (file["added"], file["known"]) == (1, 1)
    ok(owner.delete(f"{base}/readings/files/{file['id']}"))
    assert ok(owner.get(f"{base}/readings"))["count"] == 1


def test_a_person_can_say_what_the_columns_are(person):
    owner, base, _send = person
    odd = b"A;B;C;D\n05.03.2026;64;128;82\n06.03.2026;65;129;83\n"
    seen = ok(owner.post(f"{base}/readings/preview", content=odd))
    assert not seen["certain"]  # but a good guess: the upper value is the larger one
    assert seen["columns"] == ["date", "pulse", "systolic", "diastolic"]
    seen = ok(owner.post(f"{base}/readings/preview?columns=date,pulse,systolic,diastolic",
                         content=odd))
    assert seen["examples"][0]["systolic"] == 128 and seen["examples"][0]["pulse"] == 64
    seen = ok(owner.post(f"{base}/readings/preview?columns=date,,systolic,diastolic",
                         content=odd))
    assert seen["examples"][0]["pulse"] is None
    refused(owner.post(f"{base}/readings?columns=date,name", content=odd), 422, "invalid")
    refused(owner.post(f"{base}/readings?columns=date,,,", content=odd), 422, "sheet_nothing")


def test_the_language_model_finds_unknown_columns(person, home, model):
    owner, base, _send = person
    odd = b"A;B;C;D\n05.03.2026;64;128;82\n06.03.2026;65;129;83\n"
    asked = []

    def reply(body):
        asked.append(body["messages"][-1]["content"])
        return json.dumps({"columns": [
            {"number": number, "holds": one} for number, one in enumerate(
                ["date", "pulse", "systolic", "diastolic"], 1)]})

    model.otherwise = reply
    task = ok(owner.post(f"{base}/readings/columns", content=odd))["task"]
    home.work()
    found = next(one for one in ok(owner.get("/api/tasks"))["tasks"] if one["id"] == task)
    assert found["outcome"] == {"columns": ["date", "pulse", "systolic", "diastolic"]}
    assert "3: 128" in asked[0]
    # An answer that cannot be true is not shown.
    model.otherwise = lambda _body: json.dumps({"columns": [
        {"number": 1, "holds": "date"}, {"number": 2, "holds": "systolic"},
        {"number": 3, "holds": "diastolic"}]})
    task = ok(owner.post(f"{base}/readings/columns", content=odd))["task"]
    home.work()
    found = next(one for one in ok(owner.get("/api/tasks"))["tasks"] if one["id"] == task)
    assert (found["state"], found["error"]) == ("failed", "columns_unknown")


def test_without_a_language_model_only_known_columns(person):
    owner, base, _send = person
    refused(owner.post(f"{base}/readings/columns", content=OMRON), 409, "not_configured")


def test_good_blood_pressure_makes_the_area_unremarkable(person):
    owner, base, send = person
    assert heart(owner, base) == (("no_data", "nothing"), {})
    send((30, 122, 78))
    assert heart(owner, base) == (("fine", "fine"), {})
    results = ok(owner.get(f"{base}/results"))["results"]
    assert {one["marker_id"] for one in results} == {"systolic", "diastolic", "pulse"}
    assert results[0]["average"]["readings"] == 60
    # An average cannot be opened, corrected or checked like a printed value.
    refused(owner.get(f"{base}/results/{results[0]['id']}"), 404, "not_found")
    assert ok(owner.get(f"{base}/check")) == []


def test_two_days_are_not_enough(person):
    owner, base, send = person
    send((2, 150, 95))
    assert heart(owner, base) == (("no_data", "nothing"), {})
    assert not ok(owner.get(f"{base}/readings"))["periods"][0]["enough"]


def test_high_once_and_for_a_long_time(person):
    owner, base, send = person
    send((30, 142, 88))
    assert heart(owner, base) == (("watch", "outside"), {
        "outside:systolic": ("watch", "once", BOTH)})
    send((30, 141, 88), last=date.today() - timedelta(30))
    assert heart(owner, base)[1] == {"outside:systolic": ("discuss", "again", BOTH)}


@pytest.mark.parametrize(("systolic", "diastolic", "status", "urgency", "reason"), [
    (149, 94, "watch", "watch", "once"),
    (150, 80, "notable", "discuss", "notable"),
    (130, 95, "notable", "discuss", "notable"),
    (162, 99, "notable", "discuss", "notable"),
])
def test_clearly_high_averages_are_notable(person, systolic, diastolic, status, urgency, reason):
    owner, base, send = person
    send((30, systolic, diastolic))
    area, risks = heart(owner, base)
    assert area[0] == status and [one[:2] for one in risks.values()] == [(urgency, reason)]
    # A target that a doctor set counts first.
    ok(owner.put(f"{base}/ranges/systolic", json={"range": "< 170", "unit": "mmHg"}))
    ok(owner.put(f"{base}/ranges/diastolic", json={"range": "< 110", "unit": "mmHg"}))
    assert heart(owner, base) == (("fine", "fine"), {})


def test_slow_rise_over_months(person):
    owner, base, send = person
    send((30, 122, 76), (30, 126, 76), (30, 131, 76))
    assert heart(owner, base) == (("watch", "trend"), {
        "trend:systolic": ("watch", "above", ["systolic"])})


def test_small_steps_are_no_trend(person):
    owner, base, send = person
    send((30, 128, 76), (30, 129, 76), (30, 130, 76))
    assert heart(owner, base)[1] == {}


def test_only_the_last_days_are_high(person):
    owner, base, send = person
    send((23, 125, 78), (7, 140, 88))
    assert heart(owner, base) == (("watch", "recent"), {
        "pressure:recent": ("watch", "recent", BOTH)})


def test_very_high_readings(person):
    owner, base, send = person
    send((29, 122, 78), (1, 190, 112), per_day=1)
    assert heart(owner, base) == (("notable", "very_high"), {
        "pressure:very_high": ("act", "very_high", BOTH)})
    later = b"Date,Time,Systolic,Diastolic\n%s,23:00,130,80\n" % str(date.today()).encode()
    ok(owner.post(f"{base}/readings", content=later))
    assert heart(owner, base) == (("watch", "very_high_once"), {
        "pressure:very_high": ("discuss", "very_high_once", BOTH)})


def test_old_readings_do_not_alarm(person):
    owner, base, send = person
    send((30, 190, 112), last=date.today() - timedelta(500))
    assert heart(owner, base)[0] == ("outdated", "outdated")
    assert [one[1] for one in heart(owner, base)[1].values()] == ["missing"]


def test_a_personal_target_counts(person):
    owner, base, send = person
    send((30, 132, 78))
    assert heart(owner, base)[0] == ("fine", "fine")
    ok(owner.put(f"{base}/ranges/systolic", json={"range": "< 130", "unit": "mmHg"}))
    assert heart(owner, base)[0] == ("watch", "outside")
    found = ok(owner.get(f"{base}/readings"))
    assert found["limits"]["systolic"] == {"low": None, "high": 130, "source": "personal"}
    assert found["periods"][0]["high"] == 100


def test_not_for_children(person):
    owner, base, send = person
    ok(owner.patch(base, json={"birth_date": str(date.today() - timedelta(4000))}))
    send((30, 190, 125))
    found = ok(owner.get(f"{base}/results"))
    assert {one["status"] for one in found["results"]} == {"unknown"}
    assert found["risks"] == [] and ok(owner.get(f"{base}/readings"))["limits"] == {}


def test_together_with_a_laboratory_value(person):
    owner, base, send = person
    send((30, 142, 80))
    ok(owner.post(f"{base}/results", json={"marker_id": "ldl_cholesterol", "value": "170",
                                           "unit": "mg/dl", "range": "< 116",
                                           "date": str(date.today())}))
    assert heart(owner, base)[1] == {"pattern:pressure_and_ldl_high": (
        "discuss", "pattern", ["systolic", "ldl_cholesterol"])}


def test_both_numbers_are_covered_by_one_connection(person):
    owner, base, send = person
    send((30, 142, 90))
    ok(owner.post(f"{base}/results", json={"marker_id": "ldl_cholesterol", "value": "170",
                                           "unit": "mg/dl", "range": "< 116",
                                           "date": str(date.today())}))
    assert list(heart(owner, base)[1]) == ["pattern:pressure_and_ldl_high"]


def test_no_report_can_contain_an_average(person):
    owner, base, _send = person
    refused(owner.post(f"{base}/results", json={
        "marker_id": "systolic", "value": "120", "unit": "mmHg", "date": "2026-01-02"}),
        422, "invalid")


def test_excel_export_has_the_readings(person):
    owner, base, send = person
    send((5, 122, 78))
    book = load_workbook(io.BytesIO(owner.get(f"{base}/results.xlsx?language=de").content))
    assert book.sheetnames == ["Ergebnisse", "Befunde", "Blutdruck"]
    assert book["Ergebnisse"].max_row == 1 and book["Blutdruck"].max_row == 11


def test_texts_and_assistant_know_the_long_view(person, home, model):
    owner, base, send = person
    send((300, 138, 88), (90, 131, 82), (30, 124, 79))
    asked = []

    def reply(body):
        asked.append("\n".join(str(one["content"]) for one in body["messages"]))
        return "Calm words without a number."

    model.otherwise = reply
    ok(owner.post(f"{base}/texts", json={"language": "en", "kinds": ["area", "overall"]}))
    ok(owner.post(f"{base}/conversations", json={"language": "en", "text": "How is it?"}))
    home.work()
    assert len(asked) == 3
    for text in asked:
        assert "Last 12 months" in text and "All readings" in text
        assert "up to 134/84 is within the range" in text
    assert sum("[R1] average from" in text for text in asked) == 1


def test_pressure_interpretations_start_with_enough_average_days(person, home, model):
    owner, base, send = person
    send((2, 150, 95), last=date.today() - timedelta(1))
    missing = ok(owner.get(f"{base}/texts?language=en"))["missing"]
    assert {one["key"] for one in missing if one["kind"] == "interpretation"} == set()

    send((1, 150, 95))
    missing = ok(owner.get(f"{base}/texts?language=en"))["missing"]
    markers = {"systolic", "diastolic", "pulse"}
    assert {one["key"] for one in missing if one["kind"] == "interpretation"} == markers

    asked = []

    def reply(body):
        asked.append(body["messages"][-1]["content"])
        return "No numbers in this text."

    model.otherwise = reply
    for marker in markers:
        ok(owner.post(f"{base}/texts", json={
            "language": "en", "kinds": ["interpretation"], "key": marker}))
    home.work()
    saved = ok(owner.get(f"{base}/texts?language=en"))["texts"]
    assert {one["key"] for one in saved if one["kind"] == "interpretation"} == markers
    assert len(asked) == 3
    assert all("average from" in one for one in asked)


def test_the_chart_keeps_the_ranges_of_both_values_apart():
    found = pressure.charts([
        Reading(TODAY, "07:00", 141, 80), Reading(TODAY, "12:00", 118, 91),
        Reading(TODAY, "20:00", 125, 72)])
    assert found["quarter"]["points"] == [{
        "day": TODAY, "readings": 3, "systolic": 128, "diastolic": 81, "pulse": None,
        "systolic_range": [118, 141], "diastolic_range": [72, 91]}]


def test_the_report_gets_few_points():
    assert pressure.simple([]) is None
    assert pressure.simple([Reading(TODAY, "07:00", 141, 80)]) is None
    # Two years with a reading every day: twelve whole months, and nothing older.
    newest = date(2026, 7, 20)
    days = [Reading(newest - timedelta(one), "07:00", 130, 80) for one in range(730, -1, -1)]
    found = pressure.simple(days)
    assert found["step"] == "month"
    assert [found["points"][0]["day"], found["points"][-1]["day"]] == [
        date(2025, 8, 1), date(2026, 7, 1)]
    assert len(found["points"]) == 12 and found["points"][0]["readings"] == 31
    # A few weeks would be only one or two months.
    found = pressure.simple(days[-30:])
    assert found["step"] == "week" and len(found["points"]) == 6
