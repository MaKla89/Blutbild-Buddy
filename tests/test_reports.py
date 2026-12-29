import base64
import dataclasses
import io
import json
import threading
import time
from datetime import timedelta

import pytest
from conftest import ok, refused
from fake_model import Cut, copied
from PIL import Image
from sqlalchemy import select

from blutbild_buddy import review, samples, tasks
from blutbild_buddy.models import Entry, Report, Result, Setting, Task, now
from blutbild_buddy.settings import load_model, save_model


@pytest.fixture
def owner(family):
    ok(family["owner"].patch(f"/api/people/{family['person']}", json={
        "sex": "female", "birth_date": "1980-03-15"}))
    return family["owner"]


@pytest.fixture
def base(family):
    return f"/api/people/{family['person']}"


def send(client, base, content=None, name="blood.pdf"):
    return client.post(f"{base}/reports?name={name}",
                       content=content or samples.pdf(samples.BLOOD))


def upload(client, base, *pages, name="blood.pdf"):
    return ok(send(client, base, samples.pdf(*pages) if pages else None, name))["id"]


def get(client, base, report):
    return ok(client.get(f"{base}/reports/{report}"))


def changed(sample, **rows):
    """The same page with other cells: name=(values, range, unit)."""
    names = {name.replace("_", " "): new for name, new in rows.items()}
    return dataclasses.replace(sample, rows=[
        (row[0], *names[row[0]]) if row[0] in names else row for row in sample.rows])


def questions(report):
    return {one["content"].get("name") or "finding": [q["code"] for q in one["questions"]]
            for one in report["items"] if one["questions"]}


def test_from_the_file_to_the_overview(owner, base, home, model):
    report = upload(owner, base)
    assert get(owner, base, report)["state"] == "waiting"
    assert ok(owner.get(f"{base}/results"))["results"] == []
    home.work()
    found = get(owner, base, report)
    assert (found["state"], found["date"], found["lab"]) == (
        "review", "2024-05-02", "Labor Musterstadt")
    assert (found["entries"], found["open"], found["pages"]) == (14, 0, 1)
    assert ok(owner.get(f"{base}/results"))["results"] == []  # nothing without the review
    assert ok(owner.post(f"{base}/reports/{report}/import"))["count"] == 14
    results = {one["marker_id"]: one for one in ok(owner.get(f"{base}/results"))["results"]}
    assert (results["crp"]["sign"], results["crp"]["status"]) == ("<", "within")
    assert (results["creatinine"]["value"], results["creatinine"]["status"]) == (0.94, "above")
    assert results["erythrocytes"]["unit"] == "10⁶/µl"
    assert ok(owner.get(f"{base}/reports"))[0]["results"] == 14
    refused(owner.post(f"{base}/reports/{report}/import"), 409, "not_in_review")
    page = owner.get(f"{base}/reports/{report}/pages/1")
    assert Image.open(io.BytesIO(page.content)).size[0] > 1500
    file = owner.get(f"{base}/reports/{report}/file")
    assert file.content == samples.pdf(samples.BLOOD)
    assert "attachment" in file.headers["content-disposition"]


def test_the_page_is_sent_inside_the_request(owner, base, home, model):
    upload(owner, base)
    home.work()
    body = model.requests[0]
    assert body["messages"][1]["content"][1]["image_url"]["url"].startswith(
        "data:image/jpeg;base64,")
    assert "Alex" not in str(body)  # the model is not told who it should be


def test_only_real_files_once_and_not_too_large(owner, base, family, home):
    refused(send(owner, base, b"<html>no report</html>"), 422, "file_unknown")
    report = upload(owner, base)
    assert refused(send(owner, base), 409, "report_exists")["report"] == report
    refused(send(owner, base, b"%PDF-" + b"0" * (40 * 1024 * 1024)), 413, "file_too_large")
    refused(send(family["viewer"], base), 403, "not_allowed")
    refused(send(family["nobody"], base, b"x" * 100_000), 413, "too_large")
    assert len(list(home.folder.reports.iterdir())) == 1


@pytest.mark.parametrize(("content", "error"), [
    (b"%PDF-1.4 damaged", "file_damaged"), (b"\x89PNG\r\n\x1a\nbroken", "file_damaged"),
    (samples.pdf(*[samples.SHORT] * 61), "too_many_pages"),
])
def test_files_that_cannot_be_opened(owner, base, home, model, content, error):
    report = ok(send(owner, base, content))["id"]
    home.work()
    found = get(owner, base, report)
    assert (found["state"], found["error"]) == ("failed", error)


def test_photo_without_the_place_where_it_was_taken(owner, base, home, model):
    image = Image.new("RGB", (4000, 3000), "white")
    exif = Image.Exif()
    exif[0x0112], exif[0x010F] = 6, "Invented camera"
    stream = io.BytesIO()
    image.save(stream, "JPEG", exif=exif)
    report = ok(send(owner, base, stream.getvalue(), "photo.jpg"))["id"]
    home.work()
    page = Image.open(io.BytesIO(owner.get(f"{base}/reports/{report}/pages/1").content))
    assert page.size == (1800, 2400) and not page.getexif()


def scanned(*, picture, text):
    """A PDF page with a picture in this share of its height, and a text."""
    height = int(842 * picture)
    body = (f"q 595 0 0 {height} 0 0 cm /Im Do Q BT /F 9 Tf 20 800 Td 3 Tr ({text}) Tj ET").encode()
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
             b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources"
             b"<</Font<</F 5 0 R>>/XObject<</Im 6 0 R>>>>>>",
             b"<</Length %d>>stream\n%s\nendstream" % (len(body), body),
             b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
             b"<</Type/XObject/Subtype/Image/Width 1/Height 1/ColorSpace/DeviceGray"
             b"/BitsPerComponent 8/Length 1>>stream\n\xff\nendstream"]
    out, places = b"%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        places.append(len(out))
        out += b"%d 0 obj%s\nendobj\n" % (number, part)
    return out + b"xref\n0 7\n0000000000 65535 f \n%strailer<</Size 7/Root 1 0 R>>\n" % b"".join(
        b"%010d 00000 n \n" % one for one in places) + b"startxref\n%d\n%%%%EOF" % len(out)


GUESSED = " ".join(f"{one},7" for one in range(900, 930))


def test_the_text_of_a_scan_is_not_trusted(owner, base, home, model):
    report = ok(send(owner, base, scanned(picture=1, text=GUESSED)))["id"]
    home.work()
    found = get(owner, base, report)
    assert (found["entries"], found["open"]) == (14, 0)


def test_a_stamp_is_not_the_text_of_the_table(owner, base, home, model):
    stamp = "Tel. 0000 1234567, Fax 0000 1234568, 02.05.2024 10:15"
    report = ok(send(owner, base, scanned(picture=0.3, text=stamp)))["id"]
    home.work()
    assert get(owner, base, report)["open"] == 0


def test_one_question_if_the_whole_text_does_not_fit(owner, base, home, model):
    report = ok(send(owner, base, scanned(picture=0.3, text=GUESSED)))["id"]
    home.work()
    found = get(owner, base, report)
    assert questions(found) == {} and found["open"] == 1
    assert found["head"]["questions"] == [{"code": "text_differs", "page": 1, "count": 14}]
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2024-05-02", "confirmed": True}))
    ok(owner.post(f"{base}/reports/{report}/import"))


def test_huge_pictures_need_little_memory(tmp_path):
    from blutbild_buddy import pages  # noqa: PLC0415

    def made(form, size, **options):
        file = tmp_path / "picture"
        Image.new("RGB", size).save(file, form, **options)
        return file

    (*_, picture, _), = pages.read(made("JPEG", (9000, 6000)), "image")
    assert Image.open(io.BytesIO(picture)).size == (2400, 1600)
    for file in (made("PNG", (9000, 6000)), made("JPEG", (9000, 6000), progressive=True),
                 made("PNG", (20_000, 12_000))):
        with pytest.raises(pages.FileProblem) as error:
            list(pages.read(file, "image"))
        assert error.value.code == "picture_too_large"


@pytest.mark.usefixtures("no_text")
def test_questions(owner, base, home, model):
    page = changed(samples.BLOOD, Kreatinin=(["94"], "0,50 - 0,90", "mg/dl"),
                   Kalium=(["4,3"], "3,5 - 5,1", "Bananen"), TSH=(["2,13"], "4,2 - 0,27", "mU/l"),
                   Natrium=(["139"], "136 - 145", "mg/dl"), CRP=(["s. Kommentar"], "< 5,0", "mg/l"),
                   Thrombozyten=(["Spur"], "150 - 370", "10³/µl"))
    answer = copied(page)
    answer["rows"][4]["name"] = "Erfundener Faktor"
    answer["rows"][2]["unsure"] = True
    answer["rows"][3]["values"][0]["text"] = "14,3"  # but the page says 41,3
    model.otherwise = answer
    report = upload(owner, base, page)
    home.work()
    found = get(owner, base, report)
    assert questions(found) == {
        "Kreatinin": ["decimal_point"], "Kalium": ["unit_unknown"], "TSH": ["range_odd"],
        "Natrium": ["unit_unusual"], "CRP": ["hard_to_read"], "Thrombozyten": ["words"],
        "Erfundener Faktor": ["marker_unknown"], "Hämoglobin": ["hard_to_read"],
        "Hämatokrit": ["not_in_text", "unlikely"]}
    creatinine = next(one for one in found["items"] if one["content"]["name"] == "Kreatinin")
    assert creatinine["questions"][0]["suggest"] == {"value": "0,94"}
    assert found["open"] == 9
    refused(owner.post(f"{base}/reports/{report}/import"), 409, "questions_open")


def answer_all(client, base, report, **decisions):
    for one in get(client, base, report)["items"]:
        if one["questions"] and one["decision"] is None:
            body = decisions.get(one["content"].get("name", "finding"), {"decision": "use"})
            ok(client.put(f"{base}/reports/{report}/entries/{one['id']}", json=body))


def test_correct_confirm_and_leave_out(owner, base, home, model):
    page = changed(samples.BLOOD, Kreatinin=(["94"], "0,50 - 0,90", "mg/dl"),
                   CRP=(["s. Kommentar"], "< 5,0", "mg/l"))
    model.otherwise = copied(page)
    report = upload(owner, base, page)
    home.work()
    items = {one["content"]["name"]: one for one in get(owner, base, report)["items"]}
    path = f"{base}/reports/{report}/entries"
    refused(owner.put(f"{path}/{items['CRP']['id']}", json={"decision": "use"}), 422,
            "value_unreadable")
    ok(owner.put(f"{path}/{items['CRP']['id']}", json={"decision": "skip"}))
    fixed = items["Kreatinin"]["content"] | {"value": "0,94"}
    done = ok(owner.put(f"{path}/{items['Kreatinin']['id']}",
                        json={"decision": "use", "value": fixed}))
    assert done["edited"] and done["printed"]["value"] == "94"
    # Taking it back shows again what was read.
    back = ok(owner.put(f"{path}/{items['Kreatinin']['id']}", json={"decision": None}))
    assert (back["content"], back["edited"]) == (items["Kreatinin"]["content"], False)
    ok(owner.put(f"{path}/{items['Kreatinin']['id']}", json={"decision": "use", "value": fixed}))
    ok(owner.post(f"{path}", json={"page": 1, "value": {
        "marker_id": "ferritin", "value": "45", "unit": "µg/l"}}))
    assert ok(owner.post(f"{base}/reports/{report}/import"))["count"] == 14
    results = {one["marker_id"]: one for one in ok(owner.get(f"{base}/results"))["results"]}
    assert "crp" not in results and results["ferritin"]["value"] == 45
    assert results["creatinine"]["value"] == 0.94 and results["creatinine"]["corrected"]


def test_several_dates_in_one_table(owner, base, home, model):
    model.otherwise = copied(samples.COLUMNS, person="Alex Sample", birth_date="15.03.1980")
    report = upload(owner, base, samples.COLUMNS)
    home.work()
    found = get(owner, base, report)
    assert (found["date"], found["open"], found["entries"]) == ("2024-08-14", 0, 12)
    ok(owner.post(f"{base}/reports/{report}/import"))
    results = ok(owner.get(f"{base}/results"))["results"]
    ldl = {one["date"]: one["value"] for one in results if one["marker_id"] == "ldl_cholesterol"}
    assert ldl == {"2024-02-06": 156, "2024-08-14": 138}


GASES = samples.Sample("gases", "Alex Sample", "", "", "", "", [
    ("Blutgase",),
    ("PH", ["7.38", "", "7.40"], "7,35 - 7,45", ""),
    ("Kalium", ["4,0", "", "4,4"], "3,5 - 5,1", "mmol/l")], ["first", "second", "third"])


def gases(*headers, day="09.06.2026", **head):
    """A sheet with an empty column between two samples of one day."""
    page = copied(GASES) | head
    for column, header in zip(page["columns"][1:], headers, strict=False):
        column |= {"header": header, "date": day, "time": ""}
    for row in page["rows"]:
        row["values"] = [one for one in row["values"] if one["text"]]
    return page


def test_several_samples_of_one_day(owner, base, home, model):
    model.otherwise = gases("100001 08:10", "100002 09:20", "100003 14:30")
    report = upload(owner, base, GASES)
    home.work()
    found = get(owner, base, report)
    assert (found["date"], found["open"], found["entries"]) == ("2026-06-09", 0, 4)
    assert [one["content"]["time"] for one in found["items"]] == ["08:10", "14:30"] * 2
    ok(owner.post(f"{base}/reports/{report}/import"))
    saved = ok(owner.get(f"{base}/results"))
    assert [(one["time"], one["value"]) for one in saved["results"]
            if one["marker_id"] == "potassium"] == [("08:10", 4.0), ("14:30", 4.4)]
    assert ok(owner.get(f"{base}/check")) == []
    # The same report once more: every value is already there, at its own time.
    again = upload(owner, base, GASES, GASES, name="again.pdf")
    home.work()
    first = get(owner, base, again)["items"][:4]
    assert {one["decision"] for one in first} == {"skip"}


def test_samples_of_one_day_without_times(owner, base, home, model):
    model.otherwise = gases("100001", "100002", "100003")
    report = upload(owner, base, GASES)
    home.work()
    found = get(owner, base, report)
    # One question, and not one for every value.
    assert found["open"] == 1 and not questions(found)
    [question] = found["head"]["questions"]
    assert question["code"] == "same_day"
    assert [one["header"] for one in question["samples"]] == ["100001", "100003"]
    ids = [one["id"] for one in question["samples"]]
    path = f"{base}/reports/{report}"
    refused(owner.put(path, json={"date": "2026-06-09", "times": {ids[0]: "25:00"}}), 422,
            "invalid")
    ok(owner.put(path, json={"date": "2026-06-09", "confirmed": True,
                             "times": {ids[0]: "08:10", ids[1]: "14:30"}}))
    found = get(owner, base, report)
    assert found["open"] == 0
    assert [one["content"]["time"] for one in found["items"]] == ["08:10", "14:30"] * 2


LARGE = samples.Sample("large", "Alex Sample", "", "", "", "", [
    ("Kalium", ["4,0", "4,4"], "3,5 - 5,1", "mmol/l"),
    ("Natrium", ["138", "141"], "135 - 145", "mmol/l"),
    ("Calcium", ["2,31", "2,42"], "2,20 - 2,65", "mmol/l"),
    ("Troponin T", ["<0,3", "<0,3"], "< 14", "ng/l")], ["first", "second"])


def two_samples(same: bool, **head) -> dict:
    page = copied(LARGE) | head
    for column, clock in zip(page["columns"][1:3], ("08:10", "14:30"), strict=True):
        column |= {"header": f"09.06.2026 {clock}", "date": "09.06.2026", "time": clock}
    if same:
        for row in page["rows"]:
            row["values"][1]["text"] = row["values"][0]["text"]
    return page


def potassium(client, base) -> dict:
    return {one["time"]: one["value"] for one in ok(client.get(f"{base}/results"))["results"]
            if one["marker_id"] == "potassium"}


def test_one_sample_that_was_copied_twice(owner, base, home, model):
    """The model is told about it and reads the page once more."""
    model.answers = [two_samples(same=True), two_samples(same=False)]
    report = upload(owner, base, LARGE)
    home.work()
    told = model.requests[1]["messages"][1]["content"][2]["text"]
    assert "columns 1 and 2" in told and '"Kalium": 4,0' in told
    found = get(owner, base, report)
    assert found["open"] == 0 and len(model.requests) == 2
    ok(owner.post(f"{base}/reports/{report}/import"))
    assert potassium(owner, base) == {"08:10": 4.0, "14:30": 4.4}


@pytest.mark.usefixtures("no_text")
def test_two_samples_that_stay_the_same_are_a_question(owner, base, home, model):
    model.otherwise = two_samples(same=True)
    report = upload(owner, base, LARGE)
    home.work()
    found = get(owner, base, report)
    assert found["open"] == 1 and not questions(found) and len(model.requests) == 2
    [question] = found["head"]["questions"]
    assert (question["code"], question["page"]) == ("same_values", 1)
    assert [one["header"] for one in question["samples"]] == [
        "09.06.2026 08:10", "09.06.2026 14:30"]
    path = f"{base}/reports/{report}"
    refused(owner.post(f"{path}/import"), 409, "questions_open")
    ok(owner.put(path, json={"date": "2026-06-09", "confirmed": True}))
    ok(owner.post(f"{path}/import"))
    assert potassium(owner, base) == {"08:10": 4.0, "14:30": 4.0}  # a person said so

    # Read again after the import: only what is different now is asked, and then put right.
    model.otherwise = two_samples(same=False)
    ok(owner.post(f"{path}/read"))
    home.work()
    found = get(owner, base, report)
    asked = [one for one in found["items"] if one["questions"]]
    assert [(one["content"]["value"], one["questions"][0]["code"]) for one in asked] == [
        (value, "differs_from_saved") for value in ("4,4", "141", "2,42")]
    for one in asked:
        ok(owner.put(f"{path}/entries/{one['id']}", json={"decision": "use"}))
    ok(owner.post(f"{path}/import"))
    assert potassium(owner, base) == {"08:10": 4.0, "14:30": 4.4}

    # The other way round, the question also comes for a report that was imported before.
    model.otherwise = two_samples(same=True)
    ok(owner.post(f"{path}/read"))
    home.work()
    assert [one["code"] for one in get(owner, base, report)["head"]["questions"]
            if not one.get("confirmed")] == ["same_values"]


@pytest.mark.usefixtures("no_text")
def test_the_question_names_the_value_that_is_really_saved(owner, base, home, model):
    model.otherwise = copied(samples.BLOOD)
    report = upload(owner, base)
    home.work()
    path = f"{base}/reports/{report}"
    [entry] = [one for one in get(owner, base, report)["items"]
               if one["printed"].get("name") == "Kalium"]
    ok(owner.put(f"{path}/entries/{entry['id']}", json={
        "decision": "use", "value": entry["content"] | {"value": "4,6"}, "confirmed": True}))
    ok(owner.put(path, json={"date": "2024-03-11", "confirmed": True}))
    ok(owner.post(f"{path}/import"))
    model.otherwise = copied(changed(samples.BLOOD, Kalium=(["4,8"], "3,5 - 5,1", "mmol/l")))
    ok(owner.post(f"{path}/read"))
    home.work()
    [entry] = [one for one in get(owner, base, report)["items"] if one["questions"]]
    question = entry["questions"][0]
    assert question["code"] == "differs_from_saved", entry["questions"]
    # Not what was read the first time, because a person had corrected it.
    assert (question["saved"]["value"], entry["printed"]["value"]) == ("4,6", "4,8")


def one_sample(header: str, clock: str = "") -> dict:
    page = two_samples(same=False)
    page["columns"][1] |= {"header": header, "time": clock}
    for row in page["rows"]:
        row["values"] = row["values"][:1]
    return page


@pytest.mark.parametrize(("header", "clock", "saved"), [
    ("09.06.2026 00:00", "00:00", None),  # printed or written by the model without knowing it
    ("Ergebnis 09.06.2026", "", None),
    ("09.06.2026 08:10", "08:10", "08:10"),  # not known the first time
])
def test_a_column_that_is_called_differently_the_next_time(owner, base, home, model, header,
                                                           clock, saved):
    """The values are the same, so they must not be saved a second time."""
    model.otherwise = one_sample("09.06.2026")
    report = upload(owner, base, LARGE)
    home.work()
    ok(owner.post(f"{base}/reports/{report}/import"))
    before = [one["id"] for one in ok(owner.get(f"{base}/results"))["results"]]
    model.otherwise = one_sample(header, clock)
    ok(owner.post(f"{base}/reports/{report}/read"))
    home.work()
    found = get(owner, base, report)
    assert not questions(found) and found["open"] == 0 and found["entries"] == len(before)
    ok(owner.post(f"{base}/reports/{report}/import"))
    after = ok(owner.get(f"{base}/results"))["results"]
    assert [one["id"] for one in after] == before and {one["time"] for one in after} == {saved}


@pytest.mark.usefixtures("no_text")
def test_the_data_check_looks_inside_a_report(owner, base, home, model):
    # Two samples of one day without times that agree in some values: both stay.
    page = two_samples(same=False)
    for column in page["columns"][1:3]:
        column |= {"header": "09.06.2026", "time": ""}
    page["rows"][0]["values"][1]["text"] = page["rows"][0]["values"][0]["text"]
    model.otherwise = page
    report = upload(owner, base, LARGE)
    home.work()
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2026-06-09", "confirmed": True}))
    ok(owner.post(f"{base}/reports/{report}/import"))
    assert ok(owner.get(f"{base}/check")) == []

    # One sample that an older version saved again, without the time.
    model.otherwise = one_sample("08.06.2026 08:10", "08:10")
    model.otherwise["columns"][1]["date"] = "08.06.2026"
    report = upload(owner, base, LARGE, samples.SHORT, name="other.pdf")
    home.work()
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2026-06-08", "confirmed": True}))
    for one in get(owner, base, report)["items"]:
        ok(owner.put(f"{base}/reports/{report}/entries/{one['id']}", json={
            "decision": "use" if one["page"] == 1 else "skip"}))
    # Nearly the same values as the day before: here they are two samples.
    [question] = [one for one in get(owner, base, report)["head"]["questions"]
                  if one["code"] == "same_sample"]
    ok(owner.put(f"{base}/reports/{report}/same_sample", json={
        name: question[name] for name in ("report", "day", "other_day")} | {"same": False}))
    ok(owner.post(f"{base}/reports/{report}/import"))
    with home.app.state.database.write() as db:
        copied_ids = []
        for row in list(db.scalars(select(Result).where(Result.report_id == report))):
            values = {one.name: getattr(row, one.name) for one in Result.__table__.columns
                      if one.name != "id"}
            db.add(again := Result(**values | {"time": None}))
            db.flush()
            copied_ids.append(again.id)
        db.commit()
    found = ok(owner.get(f"{base}/check"))
    assert {one["kind"] for one in found} == {"duplicate"}
    assert {one["results"][0] for one in found} == set(copied_ids)
    keep = found[0]
    ok(owner.post(f"{base}/check/dismiss", json={"key": keep["key"]}))
    assert ok(owner.post(f"{base}/check/leave_out_copies")) == {"count": len(copied_ids) - 1}
    unused = {one["id"] for one in ok(owner.get(f"{base}/results"))["results"] if not one["used"]}
    assert unused == set(copied_ids) - {keep["results"][0]}


@pytest.mark.usefixtures("no_text")
def test_the_data_check_finds_samples_that_were_copied(owner, base, home, model):
    model.otherwise = two_samples(same=True)
    report = upload(owner, base, LARGE)
    home.work()
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2026-06-09", "confirmed": True}))
    ok(owner.post(f"{base}/reports/{report}/import"))
    assert ok(owner.get(f"{base}/check")) == []  # a person said that it is right
    # Imported by a version that did not ask about it.
    with home.app.state.database.write() as db:
        row = db.get(Report, report)
        row.printed = row.printed | {"questions": []}
        db.commit()
    [found] = ok(owner.get(f"{base}/check"))
    assert (found["kind"], len(found["results"]), found["change"]) == ("copied", 3, {})
    assert ok(owner.post(f"{base}/check/leave_out_copies")) == {"count": 0}


@pytest.mark.usefixtures("no_text")
def test_a_second_answer_that_cannot_be_used(owner, base, home, model):
    model.answers = [two_samples(same=True), "no JSON"]
    report = upload(owner, base, LARGE)
    home.work()
    assert [one["code"] for one in get(owner, base, report)["head"]["questions"]] == [
        "same_values"]


@pytest.mark.usefixtures("no_text")
def test_samples_that_agree_in_some_values_are_fine(owner, base, home, model):
    page = two_samples(same=False)
    page["rows"][0]["values"][1]["text"] = "4,0"
    model.otherwise = page
    report = upload(owner, base, LARGE)
    home.work()
    assert get(owner, base, report)["open"] == 0 and len(model.requests) == 1


def test_a_column_that_may_hold_references(owner, base, home, model):
    page = gases("09.06.2026 08:10", "", "Zielwert")
    page["columns"][3]["date"] = ""
    for row in page["rows"]:
        row["range"] = ""
    model.otherwise = page
    report = upload(owner, base, GASES)
    home.work()
    found = get(owner, base, report)
    role, day = found["head"]["questions"]
    sample = {"id": "1 Zielwert", "header": "Zielwert", "examples": ["PH: 7.40", "Kalium: 4,4"]}
    assert (role["code"], role["samples"]) == ("column_role", [sample])
    # If it holds results, their day is missing. One answer settles both.
    assert (day["code"], day["samples"]) == ("column_day", [sample | {"date": None}])
    ok(owner.put(f"{base}/reports/{report}", json={
        "date": "2026-06-09", "confirmed": True, "no_results": ["1 Zielwert"]}))
    ok(owner.post(f"{base}/reports/{report}/import"))
    saved = ok(owner.get(f"{base}/results"))["results"]
    assert [one["value"] for one in saved] == [7.38, 4.0]


def test_only_a_time_above_the_columns(owner, base, home, model):
    model.otherwise = gases("08:10", "09:20", "14:30", day="", sample_date="09.06.2026")
    report = upload(owner, base, GASES)
    home.work()
    found = get(owner, base, report)
    assert (found["date"], found["open"]) == ("2026-06-09", 0)
    # The same time twice is one sample, or a reading error.
    model.otherwise = gases("a 08:10", "b", "c 08:10")
    report = upload(owner, base, GASES, GASES, name="other.pdf")
    home.work()
    assert "same_day" in [one["code"] for one in get(owner, base, report)["head"]["questions"]]


def test_columns_without_dates_are_a_question(owner, base, home, model):
    answer = copied(samples.COLUMNS, person="", birth_date="", report_date="")
    answer["columns"][1] |= {"header": "liegend", "date": ""}
    answer["columns"][2] |= {"header": "stehend", "date": ""}
    model.otherwise = answer
    report = upload(owner, base, samples.COLUMNS)
    home.work()
    found = get(owner, base, report)
    missing, days = found["head"]["questions"]
    assert found["date"] is None and missing == {"code": "date_missing"}
    # One question for the columns, and none for the single values.
    assert not questions(found) and days["code"] == "column_day"
    assert [(one["id"], one["date"]) for one in days["samples"]] == [
        ("1 liegend", None), ("1 stehend", None)]
    refused(owner.put(f"{base}/reports/{report}/entries/{found['items'][0]['id']}",
                      json={"decision": "use"}), 422, "date_missing_first")


def photo(client, base):
    """Without a text inside, to which the values could be compared."""
    stream = io.BytesIO()
    Image.new("RGB", (900, 1200), "white").save(stream, "JPEG")
    return ok(send(client, base, stream.getvalue(), "photo.jpg"))["id"]


def beside(*headers, old=("4,0", "139"), day="02.05.2024"):
    """The usual German sheet: the new results, and those from before in the next column."""
    page = copied(samples.Sample("beside", "Alex Sample", "15.03.1980", day, "", "Labor", [
        ("Kalium", ["4,3", old[0]], "3,5 - 5,1", "mmol/l"),
        ("Natrium", ["141", old[1]], "136 - 145", "mmol/l")], list(headers)))
    for column in page["columns"]:
        column["date"] = ""
    for row in page["rows"]:
        row["values"] = [one for one in row["values"] if one["text"]]
    return page


@pytest.mark.parametrize(("page", "days"), [
    (beside("Ergebnis", "Vorwert", old=("", "")), {"2024-05-02"}),
    (beside("Ergebnis", "Vorwert 04.09.2023"), {"2024-05-02", "2023-09-04"}),
])
def test_the_day_of_the_new_results_is_no_question(owner, base, home, model, page, days):
    model.otherwise = page
    report = photo(owner, base)
    home.work()
    found = get(owner, base, report)
    assert (found["date"], found["open"], found["head"]["questions"]) == ("2024-05-02", 0, [])
    ok(owner.post(f"{base}/reports/{report}/import"))
    assert {one["date"] for one in ok(owner.get(f"{base}/results"))["results"]} == days


@pytest.mark.parametrize(("page", "asked"), [
    # A newer column, the same day once more, and no day at the top of the page.
    (beside("Ergebnis", "09.06.2025"), ["1 Ergebnis"]),
    (beside("Ergebnis", "02.05.2024"), ["1 Ergebnis"]),
    (beside("Ergebnis", "Vorwert 04.09.2023", day=""), ["1 Ergebnis"]),
    (beside("Probe A", "Probe B"), ["1 Probe A", "1 Probe B"]),
    (beside("Vorwert", "", old=("", "")), ["1 Vorwert"]),
])
def test_an_unclear_day_is_never_guessed(owner, base, home, model, page, asked):
    model.otherwise = page
    report = photo(owner, base)
    home.work()
    [question] = [one for one in get(owner, base, report)["head"]["questions"]
                  if one["code"] == "column_day"]
    assert [one["id"] for one in question["samples"]] == asked


def test_an_empty_column_does_not_date_the_report(owner, base, home, model):
    model.otherwise = beside("Ergebnis", "Vorwert 04.09.2023", old=("", ""), day="") | {
        "report_date": "03.05.2024"}
    report = photo(owner, base)
    home.work()
    found = get(owner, base, report)
    assert (found["date"], found["date_source"]) == ("2024-05-03", "report")


def test_one_answer_for_a_column_without_a_day(owner, base, home, model):
    # The value from before is saved already. It is found again as soon as its day is known.
    ok(owner.post(f"{base}/results", json={
        "marker_id": "sodium", "value": "139", "unit": "mmol/l", "date": "2023-09-04"}))
    model.otherwise = beside("Ergebnis", "Vorwert")
    report = photo(owner, base)
    home.work()
    found = get(owner, base, report)
    [question] = found["head"]["questions"]
    assert found["open"] == 1 and not questions(found)
    assert question == {"code": "column_day", "samples": [{
        "id": "1 Vorwert", "header": "Vorwert", "date": None,
        "examples": ["Kalium: 4,0", "Natrium: 139"]}]}
    path = f"{base}/reports/{report}"
    refused(owner.post(f"{path}/import"), 409, "questions_open")
    ok(owner.put(path, json={"date": "2024-05-02", "confirmed": True}))
    assert get(owner, base, report)["open"] == 1  # no import without the day
    ok(owner.put(path, json={"date": "2024-05-02", "confirmed": True, "days": [
        {"id": "1 Vorwert", "date": "2023-09-04"}]}))
    found = get(owner, base, report)
    assert found["open"] == 0
    assert [one["decision"] for one in found["items"]] == [None, None, None, "skip"]
    ok(owner.post(f"{path}/import"))
    saved = ok(owner.get(f"{base}/results"))["results"]
    assert sorted((one["marker_id"], one["date"], one["value"]) for one in saved) == [
        ("potassium", "2023-09-04", 4.0), ("potassium", "2024-05-02", 4.3),
        ("sodium", "2023-09-04", 139), ("sodium", "2024-05-02", 141)]
    # Read again: the day of the column is known from the first time.
    ok(owner.post(f"{path}/read"))
    home.work()
    found = get(owner, base, report)
    assert found["open"] == 0 and [one["decision"] for one in found["items"]] == [
        "use", "use", "use", "skip"]


def test_a_column_from_before_can_be_left_out(owner, base, home, model):
    model.otherwise = beside("Ergebnis", "Vorwert")
    report = photo(owner, base)
    home.work()
    path = f"{base}/reports/{report}"
    ok(owner.put(path, json={"date": "2024-05-02", "confirmed": True,
                             "no_results": ["1 Vorwert"]}))
    ok(owner.post(f"{path}/import"))
    assert [one["value"] for one in ok(owner.get(f"{base}/results"))["results"]] == [4.3, 141]


def test_columns_that_an_older_version_has_read(owner, base, home, model):
    """It asked for the day of every single value, and took both columns for one sample."""
    model.otherwise = beside("Ergebnis", "Vorwert")
    report = photo(owner, base)
    home.work()
    with home.app.state.database.write() as db:
        row = db.get(Report, report)
        row.printed = row.printed | {"questions": []}
        for entry in db.scalars(select(Entry).where(Entry.report_id == report)):
            old = entry.printed["column"] == "Vorwert"
            entry.questions = [{"code": "columns", "header": entry.printed["column"]}] + [
                {"code": "duplicate", "same": False, "here": True, "text": "4,3", "unit": ""}] * old
        db.get(Setting, review.RULES).value = {"number": 1}
        db.commit()
        assert get(owner, base, report)["open"] == 4
        assert review.use_new_rules(db, home.app.state.knowledge.knowledge(db))
        db.commit()
    found = get(owner, base, report)
    [question] = found["head"]["questions"]
    assert found["open"] == 1 and not questions(found)
    assert [one["id"] for one in question["samples"]] == ["1 Vorwert"]


def test_report_of_somebody_else(owner, base, home, model):
    answer = copied(samples.BLOOD, person="Robin Other", birth_date="01.02.1990")
    model.otherwise = answer
    report = upload(owner, base)
    home.work()
    found = get(owner, base, report)
    assert [one["code"] for one in found["head"]["questions"]] == [
        "name_differs", "birth_date_differs"]
    refused(owner.post(f"{base}/reports/{report}/import"), 409, "questions_open")
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2024-05-02", "confirmed": True}))
    ok(owner.post(f"{base}/reports/{report}/import"))
    # The next time the same name is known.
    model.otherwise = copied(samples.SHORT, person="Robin Other", birth_date="",
                             sample_date="01.06.2024")
    second = upload(owner, base, samples.SHORT)
    home.work()
    assert get(owner, base, second)["head"]["questions"] == []


def test_urine_words_titers_and_sentences(owner, base, home, model):
    model.otherwise = copied(samples.URINE)
    report = upload(owner, base, samples.URINE)
    home.work()
    found = get(owner, base, report)
    marker = {one["printed"]["name"]: one["content"]["marker_id"]
              for one in found["items"] if one["kind"] == "value"}
    assert marker["Leukozyten"] == "urine_leukocytes" and marker["Glukose"] == "urine_glucose"
    # Words and titers that were read without doubt are no question.
    assert questions(found) == {"finding": ["finding"]}
    answer_all(owner, base, report)
    ok(owner.post(f"{base}/reports/{report}/import"))
    everything = ok(owner.get(f"{base}/results"))
    assert [one["follow_up"] for one in everything["findings"]].count("needed") == 1
    status = {one["marker_id"]: one["status"] for one in everything["results"]}
    assert status == {"urine_protein": "unexpected", "urine_glucose": "expected",
                      "urine_nitrite": "expected", "urine_leukocytes": "unexpected",
                      "ana": "unexpected"}


def test_what_is_saved_already_is_not_saved_twice(owner, base, home, model):
    for sample in (samples.BLOOD, dataclasses.replace(samples.BLOOD, laboratory="Copy")):
        report = upload(owner, base, sample)
        home.work()
        found = get(owner, base, report)
        assert found["open"] == 0
        ok(owner.post(f"{base}/reports/{report}/import"))
    assert {one["decision"] for one in found["items"]} == {"skip"}
    assert len(ok(owner.get(f"{base}/results"))["results"]) == 14


def test_two_reports_that_were_read_before_the_first_import(owner, base, home, model):
    """Neither of them could know the values of the other one while it was read."""
    first = upload(owner, base)
    home.work()
    page = changed(samples.BLOOD, Kalium=(["4,8"], "3,5 - 5,1", "mmol/l"))
    page = dataclasses.replace(page, rows=[*page.rows, ("Zauberwert", ["7"], "1 - 9", "U/l")])
    model.otherwise = copied(page)
    second = upload(owner, base, page)
    third = upload(owner, base, dataclasses.replace(page, laboratory="Copy"))
    home.work()
    ok(owner.post(f"{base}/reports/{first}/import"))
    refused(owner.post(f"{base}/reports/{second}/import"), 409, "questions_new")
    assert questions(get(owner, base, second))["Kalium"] == ["duplicate"]
    answer_all(owner, base, second, Kalium={"decision": "skip"})
    assert ok(owner.post(f"{base}/reports/{second}/import"))["count"] == 1
    # A name without a marker is not saved twice either.
    refused(owner.post(f"{base}/reports/{third}/import"), 409, "questions_new")
    answer_all(owner, base, third, Kalium={"decision": "use"})
    assert ok(owner.post(f"{base}/reports/{third}/import"))["count"] == 1
    values = [one["value"] for one in ok(owner.get(f"{base}/results"))["results"]
              if one["marker_id"] == "potassium"]
    assert len(ok(owner.get(f"{base}/results"))["results"]) == 16 and 4.8 in values


@pytest.mark.usefixtures("no_text")
def test_jump_by_a_factor_of_ten_compared_with_earlier_values(owner, base, home, model):
    ok(owner.post(f"{base}/results", json={
        "marker_id": "ferritin", "date": "2023-01-01", "value": "45", "unit": "µg/l"}))
    page = dataclasses.replace(samples.SHORT, rows=[("Ferritin", ["450"], "15 - 150", "µg/l")])
    model.otherwise = copied(page)
    report = upload(owner, base, page)
    home.work()
    question = get(owner, base, report)["items"][0]["questions"][0]
    assert (question["code"], question["usual"], question["suggest"]) == (
        "decimal_point", 45, {"value": "45"})


@pytest.mark.usefixtures("no_text")
def test_reading_twice(owner, base, home, model):
    with home.app.state.database.write() as db:
        save_model(db, home.folder, dataclasses.replace(load_model(db), read_twice=True))
        db.commit()
    second = copied(changed(samples.BLOOD, Kalium=(["4,8"], "3,5 - 5,1", "mmol/l")))
    second["rows"].append(second["rows"][0] | {"name": "Ferritin"})
    model.answers = [copied(samples.BLOOD), second]
    report = upload(owner, base)
    home.work()
    found = get(owner, base, report)
    assert questions(found) == {"Kalium": ["readings_differ"], "Ferritin": ["readings_differ"]}
    # The second time, the model sees the page in another size.
    sizes = []
    for body in model.requests:
        data = body["messages"][1]["content"][1]["image_url"]["url"].split(",")[1]
        with Image.open(io.BytesIO(base64.b64decode(data))) as picture:
            sizes.append(max(picture.size))
    assert len(sizes) == 2 and 1500 < sizes[1] < sizes[0] <= 2400


def test_incomplete_answers_are_asked_again_three_times(owner, base, home, model):
    wrong = copied(samples.BLOOD)
    wrong["rows"][0]["values"][0]["column"] = 3  # the column with the ranges
    model.answers = [wrong, "no JSON at all"]
    report = upload(owner, base)
    home.work()
    assert get(owner, base, report)["state"] == "review" and len(model.requests) == 3
    # The model is told what was wrong, after the picture.
    first, second, third = (body["messages"][1]["content"] for body in model.requests)
    assert first == second[:2] == third[:2] and len(first) == 2
    name = wrong["rows"][0]["name"]
    assert f'1. "{name}" has a value from a column without results' in second[2]["text"]
    assert f'1. "{name}"' in third[2]["text"] and "2. The answer was not" in third[2]["text"]
    model.answers = ["nothing"] * 3
    other = upload(owner, base, samples.SHORT)
    home.work()
    found = get(owner, base, other)
    assert (found["state"], found["error"]) == ("failed", "answer_invalid")


def test_an_answer_that_was_cut_off_is_not_asked_for_again(owner, base, home, model):
    model.answers = [Cut(json.dumps(copied(samples.BLOOD))[:500])]
    report = upload(owner, base)
    home.work()
    found = get(owner, base, report)
    assert (found["state"], found["error"]) == ("failed", "answer_cut")
    assert len(model.requests) == 1


def test_waiting_for_the_model_and_going_on(owner, base, home, model):
    address, model_was = model.url, None
    with home.app.state.database.write() as db:
        model_was = load_model(db)
        save_model(db, home.folder, dataclasses.replace(model_was, url="http://127.0.0.1:9/v1"))
        db.commit()
    report = upload(owner, base)
    home.work()
    found = get(owner, base, report)
    assert (found["task"]["state"], found["task"]["error"]) == ("no_model", "unreachable")
    assert found["pages"] == 1 and found["task"]["next_try_at"]  # the page can be seen already
    with home.app.state.database.write() as db:
        save_model(db, home.folder, dataclasses.replace(model_was, url=address))
        tasks.try_now(db)
        db.commit()
    home.work()
    assert get(owner, base, report)["state"] == "review"


def test_by_hand_without_any_model(owner, base, home):
    report = upload(owner, base)
    home.work()
    found = get(owner, base, report)
    assert found["task"]["error"] == "not_configured" and found["pages"] == 1
    ok(owner.post(f"{base}/reports/{report}/by_hand"))
    refused(owner.post(f"{base}/reports/{report}/import"), 409, "questions_open")
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2024-05-02"}))
    entry = ok(owner.post(f"{base}/reports/{report}/entries", json={"page": 1, "value": {
        "marker_id": "potassium", "value": "4,3", "unit": "mmol/l", "range": "3,5 - 5,1"}}))["id"]
    ok(owner.delete(f"{base}/reports/{report}/entries/{entry}"))
    ok(owner.post(f"{base}/reports/{report}/entries", json={"page": 1, "value": {
        "marker_id": "potassium", "value": "4,3", "unit": "mmol/l"}}))
    assert ok(owner.post(f"{base}/reports/{report}/import"))["count"] == 1


def test_stopping_leaves_nothing_half_done(owner, base, home, model):
    model.delay = 1
    report = upload(owner, base)
    thread = threading.Thread(target=home.work)
    thread.start()
    while not model.requests:
        time.sleep(0.05)
    ok(owner.post(f"{base}/reports/{report}/stop"))
    thread.join(15)
    found = get(owner, base, report)
    assert (found["state"], found["error"], found["entries"]) == ("failed", "stopped", 0)
    assert model.broken.wait(5)


def test_an_interrupted_reading_goes_on_with_the_next_page(owner, base, home, model):
    model.answers = [copied(samples.BLOOD), (503, "Loading model")]
    model.otherwise = copied(samples.URINE)
    report = upload(owner, base, samples.BLOOD, samples.URINE)
    home.work()
    assert get(owner, base, report)["task"]["done"] == 1
    with home.app.state.database.write() as db:
        tasks.try_now(db)
        db.commit()
    home.work()
    assert get(owner, base, report)["state"] == "review" and len(model.requests) == 3
    with home.app.state.database.read() as db:
        assert db.query(Task).one().payload == {}  # nothing about health stays in the queue


@pytest.mark.usefixtures("no_text")
def test_reading_again_asks_only_about_differences(owner, base, home, model):
    report = upload(owner, base)
    home.work()
    ok(owner.post(f"{base}/reports/{report}/import"))
    before = {one["marker_id"]: one["id"] for one in ok(owner.get(f"{base}/results"))["results"]}
    answer = copied(changed(samples.BLOOD, Kalium=(["4,8"], "3,5 - 5,1", "mmol/l")))
    del answer["rows"][-1]  # TSH is missing this time
    answer["rows"].append(answer["rows"][0] | {
        "name": "Ferritin", "values": [{"column": 1, "text": "87,7"}], "unit": "µg/l"})
    model.otherwise = answer
    ok(owner.post(f"{base}/reports/{report}/read"))
    home.work()
    found = get(owner, base, report)
    assert questions(found) == {"Kalium": ["differs_from_saved", "not_in_text"],
                                "TSH": ["not_read_again"], "Ferritin": ["new_in_report"]}
    assert len(found["items"]) == 15  # 14 from the first time, and one new
    answer_all(owner, base, report)
    ok(owner.post(f"{base}/reports/{report}/import"))
    after = {one["marker_id"]: one for one in ok(owner.get(f"{base}/results"))["results"]}
    assert after["potassium"]["value"] == 4.8 and after["potassium"]["id"] == before["potassium"]
    assert after["tsh"]["id"] == before["tsh"] and len(after) == 15


def test_corrections_survive_reading_again(owner, base, home, model):
    report = upload(owner, base)
    home.work()
    ok(owner.post(f"{base}/reports/{report}/import"))
    result = next(one for one in ok(owner.get(f"{base}/results"))["results"]
                  if one["marker_id"] == "potassium")
    ok(owner.put(f"{base}/results/{result['id']}", json={
        "marker_id": "potassium", "date": "2024-05-02", "value": "4,4", "unit": "mmol/l"}))
    ok(owner.post(f"{base}/reports/{report}/read"))
    home.work()
    assert get(owner, base, report)["open"] == 0
    ok(owner.post(f"{base}/reports/{report}/import"))
    assert ok(owner.get(f"{base}/results/{result['id']}"))["value"] == 4.4


def test_a_correction_in_the_second_review_counts(owner, base, home, model):
    report = upload(owner, base)
    home.work()
    ok(owner.post(f"{base}/reports/{report}/import"))
    ok(owner.post(f"{base}/reports/{report}/read"))
    home.work()
    entry = next(one for one in get(owner, base, report)["items"]
                 if one["content"]["name"] == "Kalium")
    ok(owner.put(f"{base}/reports/{report}/entries/{entry['id']}", json={
        "decision": "use", "value": entry["content"] | {"value": "4,6"}}))
    assert ok(owner.post(f"{base}/reports/{report}/import"))["count"] == 1

    def potassium():
        return next(one for one in ok(owner.get(f"{base}/results"))["results"]
                    if one["marker_id"] == "potassium")

    assert (potassium()["value"], potassium()["corrected"]) == (4.6, True)
    # What is changed afterwards survives the next import.
    ok(owner.put(f"{base}/results/{potassium()['id']}", json={
        "marker_id": "potassium", "date": "2024-05-02", "value": "4,4", "unit": "mmol/l"}))
    ok(owner.post(f"{base}/reports/{report}/read"))
    home.work()
    ok(owner.post(f"{base}/reports/{report}/import"))
    assert potassium()["value"] == 4.4


def test_a_deleted_finding_does_not_come_back(owner, base, home, model):
    model.otherwise = copied(samples.URINE)
    report = upload(owner, base, samples.URINE)
    home.work()
    answer_all(owner, base, report)
    ok(owner.post(f"{base}/reports/{report}/import"))
    finding = ok(owner.get(f"{base}/results"))["findings"][0]["id"]
    ok(owner.delete(f"{base}/findings/{finding}"))
    for way in ("read", "by_hand"):
        ok(owner.post(f"{base}/reports/{report}/{way}"))
        home.work()
        answer_all(owner, base, report)
        ok(owner.post(f"{base}/reports/{report}/import"))
        assert len(ok(owner.get(f"{base}/results"))["findings"]) == 1  # there were two


def test_nothing_of_a_deleted_report_stays_in_the_changes(owner, base, home, model):
    model.otherwise = copied(samples.URINE)
    report = upload(owner, base, samples.URINE)
    home.work()
    answer_all(owner, base, report)
    ok(owner.post(f"{base}/reports/{report}/import"))
    everything = ok(owner.get(f"{base}/results"))
    ok(owner.put(f"{base}/results/{everything['results'][0]['id']}/used", json={"used": False}))
    ok(owner.delete(f"{base}/findings/{everything['findings'][0]['id']}"))
    own = ok(owner.post(f"{base}/results", json={
        "marker_id": "potassium", "date": "2024-05-02", "value": "4,4", "unit": "mmol/l"}))["id"]
    assert len(ok(owner.get(f"{base}/changes"))) == 3
    ok(owner.delete(f"{base}/reports/{report}"))
    assert [one["item_id"] for one in ok(owner.get(f"{base}/changes"))] == [own]


def test_deleting_takes_everything_along(owner, base, home, model):
    report = upload(owner, base)
    home.work()
    ok(owner.post(f"{base}/reports/{report}/import"))
    result = ok(owner.get(f"{base}/results"))["results"][0]["id"]
    refused(owner.delete(f"{base}/results/{result}"), 409, "from_report")
    ok(owner.delete(f"{base}/reports/{report}"))
    assert ok(owner.get(f"{base}/results"))["results"] == []
    assert list(home.folder.reports.iterdir()) == []
    upload(owner, base)
    name = ok(owner.get(base))["name"]
    ok(owner.post(f"{base}/delete", json={"name": name}))
    assert list(home.folder.reports.iterdir()) == []


def test_the_real_process(folder, owner, base, home, model):
    """The server starts it, and it ends by itself."""
    worker = home.app.state.worker
    worker.enabled = True
    report = upload(owner, base)
    for _ in range(200):
        if get(owner, base, report)["state"] == "review":
            break
        time.sleep(0.05)
    assert get(owner, base, report)["state"] == "review"
    for _ in range(100):
        if worker._process is None:
            break
        time.sleep(0.05)
    assert worker._process is None
    worker.close()


def test_a_task_that_waited_for_the_model_starts_one_process(home, admin, monkeypatch):
    """Not one after the other, which would keep the server busy for ever."""
    started = []

    class Process:
        def __init__(self, *_args, **_options):
            started.append(time.monotonic())

        def wait(self):
            home.work()
            return 0

    monkeypatch.setattr(tasks.subprocess, "Popen", Process)
    with home.app.state.database.write() as db:
        task = tasks.add(db, "texts", ok(admin.get("/api/me"))["id"],
                         payload={"items": [], "language": "en"})
        task.state, task.next_try_at = "no_model", now() - timedelta(minutes=5)
        db.commit()
    worker = tasks.Worker(home.app.state.database)
    worker.start()
    time.sleep(2.5)
    worker.close()
    assert len(started) == 1
    with home.app.state.database.read() as db:
        assert db.query(Task).one().state == "done"


def test_a_process_that_crashes_gets_a_pause(home, admin, monkeypatch):
    started = []

    class Process:
        def __init__(self, *_args, **_options):
            started.append(1)
            if len(started) == 1:
                raise OSError("no memory")

        def wait(self):
            return 1

    monkeypatch.setattr(tasks.subprocess, "Popen", Process)
    monkeypatch.setattr(tasks, "SHORTEST_PAUSE", 0.2)
    with home.app.state.database.write() as db:
        tasks.add(db, "texts", ok(admin.get("/api/me"))["id"])
        db.commit()
    worker = tasks.Worker(home.app.state.database)
    worker.start()
    time.sleep(1)
    worker.close()
    assert len(started) == 3  # at 0, 0.2 and 0.6 seconds


FACTOR = samples.Sample("factor", "Alex Sample", "15.03.1980", "02.05.2024", "", "", [
    ("Erfundener Faktor", ["7", "8"], "1 - 9", "U/l"),
    ("Kalium", ["4,0", "4,4"], "3,5 - 5,1", "mmol/l")], ["02.05.2024", "02.06.2024"])


def factors(report):
    return [(one["content"]["marker_id"], one["decision"], [q["code"] for q in one["questions"]])
            for one in report["items"] if one["printed"]["name"] == "Erfundener Faktor"]


def two_reports_with_a_name(owner, base, home, model, second=FACTOR):
    model.answers = [copied(FACTOR), copied(second)]
    first = upload(owner, base, FACTOR)
    other = upload(owner, base, dataclasses.replace(second, laboratory="Other"), name="two.pdf")
    home.work()
    return first, other


def answer_first(owner, base, report, **content):
    entry = next(one for one in get(owner, base, report)["items"]
                 if one["printed"]["name"] == "Erfundener Faktor")
    return ok(owner.put(f"{base}/reports/{report}/entries/{entry['id']}", json={
        "decision": "use", "confirmed": True, "value": entry["content"] | content}))


def test_the_same_name_is_asked_about_once(owner, base, home, model):
    later = dataclasses.replace(FACTOR, dates=["02.07.2024", "02.08.2024"])
    first, other = two_reports_with_a_name(owner, base, home, model, later)
    assert [get(owner, base, one)["open"] for one in (first, other)] == [2, 2]
    answer_first(owner, base, first, marker_id="alt", name="GPT")
    for report in (first, other):
        found = get(owner, base, report)
        assert factors(found) == [("alt", "use", ["marker_unknown"])] * 2 and not found["open"]
    # Another answer to the first one goes for those that followed it.
    answer_first(owner, base, first, marker_id="ast", name="GOT")
    assert {one[0] for report in (first, other)
            for one in factors(get(owner, base, report))} == {"ast"}
    # And for a report that is read later, although nothing is imported yet.
    model.answers = [copied(dataclasses.replace(FACTOR, dates=["02.09.2024", "02.10.2024"]))]
    third = upload(owner, base, samples.SHORT, name="three.pdf")
    home.work()
    assert factors(get(owner, base, third)) == [("ast", None, [])] * 2


def test_a_name_that_is_kept_is_kept_everywhere(owner, base, home, model):
    first, other = two_reports_with_a_name(
        owner, base, home, model, dataclasses.replace(FACTOR, dates=["02.07.2024", "02.08.2024"]))
    answer_first(owner, base, first, name="Mein Faktor")
    found = get(owner, base, other)
    assert found["open"] == 0
    assert [one["content"]["name"] for one in found["items"]][:2] == ["Mein Faktor"] * 2


def test_a_name_with_another_doubt_stays_a_question(owner, base, home, model):
    later = dataclasses.replace(FACTOR, dates=["02.07.2024", "02.08.2024"], rows=[
        ("Erfundener Faktor", ["7", "900"], "1 - 9", "U/l"), FACTOR.rows[1]])
    first, other = two_reports_with_a_name(owner, base, home, model, later)
    answer_first(owner, base, first, marker_id="alt", name="GPT")
    assert factors(get(owner, base, other)) == [
        ("alt", "use", ["marker_unknown"]), ("alt", None, ["unlikely"])]


def test_an_answer_does_not_fit_another_unit(owner, base, home, model):
    later = dataclasses.replace(FACTOR, dates=["02.07.2024", "02.08.2024"], rows=[
        ("Erfundener Faktor", ["7", "8"], "1 - 9", "mmol/l"), FACTOR.rows[1]])
    first, other = two_reports_with_a_name(owner, base, home, model, later)
    answer_first(owner, base, first, marker_id="alt", name="GPT")
    assert factors(get(owner, base, other)) == [(None, None, ["marker_unknown"])] * 2


def test_leaving_out_a_value_says_nothing_about_its_name(owner, base, home, model):
    first, _other = two_reports_with_a_name(owner, base, home, model)
    entry = get(owner, base, first)["items"][0]
    ok(owner.put(f"{base}/reports/{first}/entries/{entry['id']}", json={"decision": "skip"}))
    assert [one[1] for one in factors(get(owner, base, first))] == ["skip", None]


def test_all_findings_are_one_question(owner, base, home, model):
    model.otherwise = copied(samples.URINE, findings=[
        {"quote": f"Satz {number}.", "title": f"Satz {number}", "area": "urine",
         "follow_up": False} for number in range(3)])
    report = upload(owner, base, samples.URINE)
    home.work()
    found = get(owner, base, report)
    assert found["open"] == 1
    ids = [one["id"] for one in found["items"] if one["kind"] == "finding"]
    values = [one["id"] for one in found["items"] if one["kind"] == "value"]
    path = f"{base}/reports/{report}/findings"
    assert ok(owner.post(path, json={"use": [*ids[:1], *values]})) == {"count": 1}
    assert get(owner, base, report)["open"] == 1
    assert ok(owner.post(path, json={"use": ids[1:2], "skip": ids})) == {"count": 2}
    ok(owner.post(f"{base}/reports/{report}/import"))
    assert [one["title"] for one in ok(owner.get(f"{base}/results"))["findings"]] in (
        ["Satz 0", "Satz 1"], ["Satz 1", "Satz 0"])


@pytest.mark.usefixtures("no_text")
def test_words_and_titers_that_look_wrong(owner, base, home, model):
    page = samples.Sample("odd", "Alex Sample", "15.03.1980", "02.05.2024", "", "", [
        ("ANA", ["1:380"], "< 1:80", ""), ("Kalium", ["Spur"], "3,5 - 5,1", "mmol/l"),
        ("Borrelien-IgG", ["1:320"], "", "")])
    model.otherwise = copied(page)
    report = upload(owner, base, page)
    home.work()
    assert questions(get(owner, base, report)) == {"ANA": ["titer"], "Kalium": ["words"]}


def test_a_missing_range_is_a_note(owner, base, home, model):
    page = dataclasses.replace(samples.SHORT, rows=[
        ("PO2", ["88"], "", "mmHg"), ("Kalium", ["4,1"], "", "mmol/l")])
    model.otherwise = copied(page)
    report = upload(owner, base, page)
    home.work()
    found = get(owner, base, report)
    assert found["open"] == 0
    assert {one["printed"]["name"]: one["no_range"] for one in found["items"]} == {
        "PO2": True, "Kalium": False}


def test_reports_that_an_older_version_has_read(owner, base, home, model):
    first, other = two_reports_with_a_name(
        owner, base, home, model, dataclasses.replace(FACTOR, dates=["02.07.2024", "02.08.2024"]))
    answer_first(owner, base, first, marker_id="alt", name="GPT")
    with home.app.state.database.write() as db:
        for one in db.scalars(select(Entry).where(Entry.report_id == other)):
            one.decision = None
            if one.printed["name"] == "Erfundener Faktor":
                one.content = one.content | {"marker_id": None, "name": "Erfundener Faktor"}
            else:
                one.questions = [{"code": "range_missing"}]
        knowledge = home.app.state.knowledge.knowledge(db)
        assert not review.use_new_rules(db, knowledge)  # already done at the start
        db.delete(db.get(Setting, review.RULES))
        db.flush()
        assert review.use_new_rules(db, knowledge)
        db.commit()
    found = get(owner, base, other)
    assert found["open"] == 0 and {one[0] for one in factors(found)} == {"alt"}


@pytest.mark.usefixtures("no_text")
def test_accept_all_suggestions(owner, base, home, model):
    page = changed(samples.BLOOD, Kreatinin=(["94"], "0,50 - 0,90", "mg/dl"),
                   Kalium=(["7,2"], "3,5 - 5,1", "mmol/l"),
                   Natrium=(["139"], "136 - 145", "Bananen"),
                   CRP=(["s. Kommentar"], "< 5,0", "mg/l"))
    answer = copied(page, findings=[
        {"quote": f"Satz {number}.", "title": f"Satz {number}", "area": "other",
         "follow_up": False} for number in range(2)])
    answer["rows"][2]["unsure"] = True
    answer["rows"][4]["name"] = "Erfundener Faktor"
    model.otherwise = answer
    report = upload(owner, base, page)
    home.work()
    found = get(owner, base, report)
    # Nobody can read one value, and another one would be "act soon".
    assert (found["open"], found["suggestions"]) == (7, 5)
    path = f"{base}/reports/{report}"
    assert ok(owner.post(f"{path}/suggestions")) == {"count": 5}
    found = get(owner, base, report)
    assert (found["open"], found["suggestions"]) == (2, 0)
    assert {one["content"]["name"] for one in found["items"]
            if one["questions"] and one["decision"] is None} == {"Kalium", "CRP"}
    creatinine = next(one for one in found["items"] if one["content"].get("name") == "Kreatinin")
    assert (creatinine["content"]["value"], creatinine["edited"]) == ("0,94", True)
    assert ok(owner.get(f"{base}/results"))["results"] == []  # the review is still open
    refused(owner.post(f"{path}/import"), 409, "questions_open")
    # Every answer can be taken back, and is a suggestion again.
    back = ok(owner.put(f"{path}/entries/{creatinine['id']}", json={"decision": None}))
    assert (back["content"]["value"], back["edited"]) == ("94", False)
    assert get(owner, base, report)["suggestions"] == 1
    assert get(owner, base, report)["by_ai"] == 0  # nothing counts yet
    assert ok(owner.post(f"{path}/suggestions")) == {"count": 1}
    answer_all(owner, base, report, CRP={"decision": "skip"})
    ok(owner.post(f"{path}/import"))
    results = {one["marker_id"]: one for one in ok(owner.get(f"{base}/results"))["results"]}
    assert results["creatinine"]["value"] == 0.94 and results["creatinine"]["corrected"]
    # Nobody has checked these. The mark stays after the import, until a person confirms them.
    marked = {name for name, one in results.items() if one["ai"]}
    assert {"creatinine", "sodium"} <= marked and not marked & {"potassium", "tsh"}
    findings = ok(owner.get(f"{base}/results"))["findings"]
    assert [one["ai"] for one in findings] == [True, True]
    assert get(owner, base, report)["by_ai"] == 5 + 1  # both sentences were one question
    assert ok(owner.get(f"{base}/reports"))[0]["by_ai"] == 6
    ok(owner.put(f"{base}/results/{results['creatinine']['id']}/confirm", json={}))
    assert get(owner, base, report)["by_ai"] == 5
    refused(owner.post(f"{path}/suggestions"), 409, "not_in_review")


def test_accept_all_leaves_the_person_and_the_date_open(owner, base, home, model):
    model.otherwise = copied(samples.BLOOD, person="Robin Other")
    model.otherwise["rows"][2]["unsure"] = True
    report = upload(owner, base, samples.BLOOD)
    home.work()
    ok(owner.post(f"{base}/reports/{report}/suggestions"))
    found = get(owner, base, report)
    assert [one["code"] for one in found["head"]["questions"] if not one.get("confirmed")] == [
        "name_differs"]
    assert found["open"] == 1


@pytest.mark.usefixtures("no_text")
def test_accept_all_does_nothing_without_a_date(owner, base, home, model):
    page = dataclasses.replace(samples.BLOOD, taken="", reported="")
    model.otherwise = copied(page)
    model.otherwise["rows"][2]["unsure"] = True
    report = upload(owner, base, page)
    home.work()
    found = get(owner, base, report)
    assert (found["date"], found["open"], found["suggestions"]) == (None, 2, 0)
    assert ok(owner.post(f"{base}/reports/{report}/suggestions")) == {"count": 0}


@pytest.mark.usefixtures("no_text")
@pytest.mark.parametrize(("value", "left", "decision"), [("4,3", 0, "skip"), ("4,6", 1, None)])
def test_accept_all_and_a_value_of_the_same_day(owner, base, home, model, value, left, decision):
    ok(owner.post(f"{base}/results", json={
        "marker_id": "potassium", "date": "2024-05-02", "value": value, "unit": "mmol/l"}))
    page = changed(samples.BLOOD, Kalium=(["4,3"], "3,5 - 5,1", "mmol/l"))
    model.otherwise = copied(page)
    next(one for one in model.otherwise["rows"] if one["name"] == "Kalium")["unsure"] = True
    report = upload(owner, base, page)
    home.work()
    assert ok(owner.post(f"{base}/reports/{report}/suggestions")) == {"count": 1 - left}
    found = get(owner, base, report)
    assert found["open"] == left
    assert [one["decision"] for one in found["items"]
            if one["content"]["marker_id"] == "potassium"] == [decision]


def test_accept_all_is_only_for_this_report(owner, base, home, model):
    first, other = two_reports_with_a_name(
        owner, base, home, model, dataclasses.replace(FACTOR, dates=["02.07.2024", "02.08.2024"]))
    assert ok(owner.post(f"{base}/reports/{first}/suggestions")) == {"count": 2}
    assert [get(owner, base, one)["open"] for one in (first, other)] == [0, 2]


def test_accept_all_marks_every_value_of_a_page_that_was_not_compared(owner, base, home, model):
    report = ok(send(owner, base, scanned(picture=0.3, text=GUESSED)))["id"]
    home.work()
    assert ok(owner.post(f"{base}/reports/{report}/suggestions")) == {"count": 1}
    ok(owner.post(f"{base}/reports/{report}/import"))
    results = ok(owner.get(f"{base}/results"))["results"]
    assert len(results) == 14 and all(one["ai"] for one in results)


def test_accepted_names_are_not_remembered(owner, base, home, model):
    first, _other = two_reports_with_a_name(owner, base, home, model)
    ok(owner.post(f"{base}/reports/{first}/suggestions"))
    ok(owner.post(f"{base}/reports/{first}/import"))
    model.answers = [copied(dataclasses.replace(FACTOR, dates=["02.09.2024", "02.10.2024"]))]
    third = upload(owner, base, samples.SHORT, name="three.pdf")
    home.work()
    assert factors(get(owner, base, third)) == [(None, None, ["marker_unknown"])] * 2
