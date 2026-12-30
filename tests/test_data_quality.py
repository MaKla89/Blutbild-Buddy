"""Nothing counts twice, nothing impossible is saved, and nothing disappears that is still there."""

import dataclasses
import itertools
import sqlite3
from datetime import date

import pytest
from alembic import command
from conftest import ok, refused
from fake_model import copied
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from test_reports import base as base
from test_reports import changed, gases, get, questions, upload
from test_reports import owner as owner

from blutbild_buddy import db, pressure_file, samples
from blutbild_buddy.models import BloodPressure, Result
from blutbild_buddy.pressure_file import Reading

COPY = dataclasses.replace(samples.BLOOD, laboratory="Copy")
TODAY = date.today()


def read(owner, base, home, model, page, **head):
    model.otherwise = copied(page, **head)
    report = upload(owner, base, page)
    home.work()
    return report


def take_over(owner, base, report):
    return ok(owner.post(f"{base}/reports/{report}/import"))["count"]


def values(owner, base, marker=None, used=True):
    return [one for one in ok(owner.get(f"{base}/results"))["results"]
            if one["used"] == used and marker in (None, one["marker_id"])]


def head(owner, base, report, code):
    return [one for one in get(owner, base, report)["head"]["questions"]
            if one["code"] == code and not one.get("confirmed")]


def answer_same(owner, base, report, same):
    [question] = head(owner, base, report, "same_sample")
    ok(owner.put(f"{base}/reports/{report}/same_sample", json={
        name: question[name] for name in ("report", "day", "other_day")} | {"same": same}))
    return question


# 1: deleting a report

def test_values_of_a_deleted_report_that_another_one_holds(owner, base, home, model):
    remark = "Kontrolle in drei Monaten empfohlen."
    first, second, third = (read(owner, base, home, model, dataclasses.replace(
        samples.BLOOD, laboratory=name, remarks=[remark])) for name in ("One", "Two", "Three"))
    for one in get(owner, base, first)["items"]:
        if one["questions"]:
            ok(owner.put(f"{base}/reports/{first}/entries/{one['id']}", json={"decision": "use"}))
    take_over(owner, base, first)
    # The second and third one add nothing.
    for report in (second, third):
        refused_or_ok = owner.post(f"{base}/reports/{report}/import")
        if refused_or_ok.status_code == 409:
            for one in get(owner, base, report)["items"]:
                if one["questions"] and one["decision"] is None:
                    ok(owner.put(f"{base}/reports/{report}/entries/{one['id']}",
                                 json={"decision": "skip"}))
            take_over(owner, base, report)
    before = values(owner, base)
    assert len(before) == 14 and {one["report_id"] for one in before} == {first}
    assert ok(owner.delete(f"{base}/reports/{first}"))["kept"] >= 14
    after = values(owner, base)
    assert len(after) == 14 and len({one["report_id"] for one in after}) == 1
    assert {one["report_id"] for one in after} <= {second, third}
    # And once more, until the last report is gone.
    other = after[0]["report_id"]
    ok(owner.delete(f"{base}/reports/{other}"))
    assert len(values(owner, base)) == 14
    ok(owner.delete(f"{base}/reports/{({second, third} - {other}).pop()}"))
    assert values(owner, base) == []


def test_a_value_that_was_not_to_be_used_stays_unused(owner, base, home, model):
    first = read(owner, base, home, model, samples.BLOOD)
    take_over(owner, base, first)
    [potassium] = values(owner, base, "potassium")
    ok(owner.put(f"{base}/results/{potassium['id']}/used", json={"used": False}))
    second = read(owner, base, home, model, COPY)
    # It is not used, so the new report brings it in again unless somebody says no.
    entry = next(one for one in get(owner, base, second)["items"]
                 if one["content"].get("marker_id") == "potassium")
    ok(owner.put(f"{base}/reports/{second}/entries/{entry['id']}", json={"decision": "skip"}))
    take_over(owner, base, second)
    ok(owner.delete(f"{base}/reports/{first}"))
    assert len(values(owner, base)) == 13 and values(owner, base, "potassium") == []


def test_a_hidden_duplicate_counts_when_the_other_one_is_deleted(owner, base):
    body = {"marker_id": "tsh", "value": "2", "unit": "mU/l", "date": "2026-02-01"}
    first = ok(owner.post(f"{base}/results", json=body))["id"]
    second = ok(owner.post(f"{base}/results", json=body | {"confirmed": True}))["id"]
    ok(owner.post(f"{base}/check/leave_out_copies"))
    [used] = values(owner, base)
    ok(owner.delete(f"{base}/results/{used['id']}"))
    [left] = values(owner, base)
    assert {used["id"], left["id"]} == {first, second}
    # Taking back what was typed in is the same as deleting it.
    third = ok(owner.post(f"{base}/results", json=body | {"value": "2,0", "confirmed": True}))["id"]
    ok(owner.put(f"{base}/results/{left['id']}/used", json={"used": False}))
    change = next(one for one in ok(owner.get(f"{base}/changes"))
                  if one["item_id"] == third and one["before"] is None)
    ok(owner.post(f"{base}/changes/{change['id']}/undo"))
    assert [one["id"] for one in values(owner, base)] == [left["id"]]


# 2 and 3: a date that was misread

def test_another_date_in_the_review_looks_for_duplicates_again(owner, base, home, model):
    take_over(owner, base, read(owner, base, home, model, samples.BLOOD))
    report = read(owner, base, home, model, COPY)
    found = get(owner, base, report)
    assert {one["decision"] for one in found["items"]} == {"skip"}
    path = f"{base}/reports/{report}"
    ok(owner.put(path, json={"date": "2023-05-02", "confirmed": True}))
    found = get(owner, base, report)
    assert {one["decision"] for one in found["items"]} == {None}
    assert not any(one["code"] == "duplicate" for item in found["items"]
                   for one in item["questions"])
    # And back: the same values are there already.
    ok(owner.put(path, json={"date": "2024-05-02", "confirmed": True}))
    assert {one["decision"] for one in get(owner, base, report)["items"]} == {"skip"}


def test_a_date_that_is_corrected_after_the_import(owner, base, home, model):
    report = read(owner, base, home, model, samples.BLOOD)
    take_over(owner, base, report)
    [moved] = values(owner, base, "sodium")
    by_hand = ok(owner.get(f"{base}/results/{moved['id']}"))["printed"]
    ok(owner.put(f"{base}/results/{moved['id']}", json={
        "marker_id": "sodium", "date": "2024-04-01", **by_hand}))
    ok(owner.post(f"{base}/reports/{report}/read"))
    home.work()
    ok(owner.put(f"{base}/reports/{report}", json={"date": "2024-02-05", "confirmed": True}))
    assert {one["date"] for one in values(owner, base)} == {"2024-05-02", "2024-04-01"}
    take_over(owner, base, report)
    days = {one["marker_id"]: one["date"] for one in values(owner, base)}
    assert days.pop("sodium") == "2024-04-01"  # corrected by hand, and that counts
    assert set(days.values()) == {"2024-02-05"} and len(days) == 13


def test_a_saved_finding_that_is_left_out_later(owner, base, home, model):
    page = dataclasses.replace(samples.BLOOD, remarks=["Kontrolle in drei Monaten empfohlen."])
    report = read(owner, base, home, model, page)
    path = f"{base}/reports/{report}"

    def decide(decision):
        [entry] = [one for one in get(owner, base, report)["items"] if one["kind"] == "finding"]
        ok(owner.put(f"{path}/entries/{entry['id']}", json={"decision": decision}))
        take_over(owner, base, report)

    def findings():
        return [one["id"] for one in ok(owner.get(f"{base}/results"))["findings"]]

    def read_again():
        ok(owner.post(f"{path}/read"))
        home.work()

    decide("use")
    [saved] = findings()
    read_again()
    decide("skip")
    assert findings() == [] and len(values(owner, base)) == 14
    # It does not come back by itself, but it can be brought back, and then it stays.
    read_again()
    take_over(owner, base, report)
    assert findings() == []
    [change] = [one for one in ok(owner.get(f"{base}/changes")) if one["item_id"] == saved]
    assert change["after"] is None
    ok(owner.post(f"{base}/changes/{change['id']}/undo"))
    read_again()
    take_over(owner, base, report)
    assert findings() == [saved]


# 4: one sample with two dates

@pytest.fixture
def two_dates(owner, base, home, model):
    """The second report names only the day on which it was printed."""
    first = read(owner, base, home, model, samples.BLOOD)
    take_over(owner, base, first)
    second = read(owner, base, home, model,
                  dataclasses.replace(COPY, taken="", reported="06.05.2024"))
    return first, second


def test_one_sample_in_two_reports(owner, base, two_dates):
    first, second = two_dates
    refused(owner.post(f"{base}/reports/{second}/import"), 409, "questions_open")
    # Confirming the date does not answer it.
    ok(owner.put(f"{base}/reports/{second}", json={"date": "2024-05-06", "confirmed": True}))
    question = answer_same(owner, base, second, True)
    assert (question["report"], question["day"], question["other_day"], question["use"]) == (
        first, "2024-05-06", "2024-05-02", "2024-05-02")
    found = get(owner, base, second)
    assert (found["date"], found["open"]) == ("2024-05-02", 0)
    assert take_over(owner, base, second) == 0 and len(values(owner, base)) == 14


def test_the_day_of_the_sample_is_the_better_one(owner, base, home, model):
    first = read(owner, base, home, model,
                 dataclasses.replace(COPY, taken="", reported="06.05.2024"))
    take_over(owner, base, first)
    second = read(owner, base, home, model, samples.BLOOD)
    assert answer_same(owner, base, second, True)["use"] == "2024-05-02"
    assert take_over(owner, base, second) == 0
    assert {(one["date"], one["report_id"]) for one in values(owner, base)} == {
        ("2024-05-02", first)}


def test_two_samples_with_the_same_values(owner, base, two_dates):
    _first, second = two_dates
    answer_same(owner, base, second, False)
    assert not head(owner, base, second, "same_sample")
    assert take_over(owner, base, second) == 14
    # Answered once, for good.
    assert [(one["kind"], one["dismissed"]) for one in ok(owner.get(f"{base}/check"))] == [
        ("same_sample", True)]


def test_the_data_check_finds_one_sample_with_two_dates(owner, base, home, two_dates):
    """Reports that were imported with an older version."""
    _first, second = two_dates
    answer_same(owner, base, second, False)
    take_over(owner, base, second)
    with home.app.state.database.write() as session:
        session.execute(text("DELETE FROM dismissals"))
        session.commit()
    [found] = ok(owner.get(f"{base}/check"))
    assert (found["kind"], found["day"], len(found["results"])) == ("same_sample", "2024-05-02", 14)
    ok(owner.post(f"{base}/check/accept", json={"key": found["key"]}))
    assert ok(owner.get(f"{base}/check")) == []
    assert not [one for one in values(owner, base) if one["report_id"] == second]


def test_other_values_are_another_sample(owner, base, home, model):
    take_over(owner, base, read(owner, base, home, model, samples.BLOOD))
    page = changed(samples.BLOOD, Kalium=(["4,8"], "3,5 - 5,1", "mmol/l"),
                   Natrium=(["141"], "136 - 145", "mmol/l"), GPT_ALT=(["30"], "< 35", "U/l"),
                   Leukozyten=(["5,1"], "3,9 - 10,2", "10³/µl"),
                   Thrombozyten=(["300"], "150 - 370", "10³/µl"))
    report = read(owner, base, home, model, dataclasses.replace(page, taken="12.05.2024"))
    assert not head(owner, base, report, "same_sample")


# 5 and 7: values that cannot be right, and typed in twice

def test_typing_in_a_value_asks_back_once(owner, base):
    def send(**fields):
        return owner.post(f"{base}/results", json={
            "marker_id": "potassium", "date": "2026-02-01", "value": "4,2", "unit": "mmol/l",
            **fields})

    refused(send(value="-4,2"), 422, "value_negative")
    doubts = refused(send(value="9,5"), 409, "please_confirm")["doubts"]
    assert [one["code"] for one in doubts] == ["unlikely"]
    result = ok(send(time="07:00"))["id"]
    [doubt] = refused(send(value="42", date="2026-01-02"), 409, "please_confirm")["doubts"]
    assert (doubt["code"], doubt["usual"]) == ("decimal_point", 4.2)
    [doubt] = refused(send(), 409, "please_confirm")["doubts"]
    assert (doubt["code"], doubt["same"]) == ("duplicate", True)
    [doubt] = refused(send(value="4,6"), 409, "please_confirm")["doubts"]
    assert (doubt["same"], doubt["text"]) == (False, "4,2")
    ok(send(time="08:00"))
    ok(send(value="9,5", date="2026-01-01", confirmed=True))
    # What a person confirmed is not asked about again.
    ok(send(value="9,2", date="2026-01-02"))
    # A correction is typed in as well. A note is not.
    path = f"{base}/results/{result}"
    same = {"marker_id": "potassium", "date": "2026-02-01", "value": "4,2", "unit": "mmol/l",
            "time": "07:00"}
    ok(owner.put(path, json=same | {"note": "Invented note"}))
    [doubt] = refused(owner.put(path, json=same | {"value": "4,3", "time": "08:00"}), 409,
                      "please_confirm")["doubts"]
    assert doubt["text"] == "4,2"
    refused(owner.put(path, json=same | {"value": "42"}), 409, "please_confirm")
    ok(owner.put(path, json=same | {"value": "42", "confirmed": True}))


def test_values_below_zero_that_are_normal(owner, base):
    ok(owner.post(f"{base}/results", json={
        "marker_id": "base_excess", "date": "2026-02-01", "value": "-1,2", "unit": "mmol/l"}))


def test_percent_and_absolute_numbers_are_no_duplicates(owner, base):
    for value, unit in (("55", "%"), ("4", "10³/µl")):
        ok(owner.post(f"{base}/results", json={
            "marker_id": "neutrophils", "date": "2026-02-01", "value": value, "unit": unit}))


def test_the_review_asks_about_values_far_outside(owner, base, home, model):
    page = changed(samples.BLOOD, Kalium=(["9,8"], "3,5 - 5,1", "mmol/l"))
    report = read(owner, base, home, model, page)
    assert questions(get(owner, base, report)) == {"Kalium": ["unlikely"]}
    entry = next(one for one in get(owner, base, report)["items"] if one["questions"])
    path = f"{base}/reports/{report}/entries"
    ok(owner.put(f"{path}/{entry['id']}", json={"decision": "use"}))  # as printed
    # Something else that is typed in is asked about again.
    body = {"decision": "use", "value": entry["content"] | {"value": "98"}}
    refused(owner.put(f"{path}/{entry['id']}", json=body), 409, "please_confirm")
    ok(owner.put(f"{path}/{entry['id']}", json=body | {"value": entry["content"] | {
        "value": "4,8"}}))
    new = {"value": {"marker_id": "glucose_fasting", "value": "950", "unit": "mg/dl"}}
    refused(owner.post(path, json=new), 409, "please_confirm")
    ok(owner.post(path, json=new | {"confirmed": True}))


# 6: days that cannot be right

def test_no_day_before_the_birth(owner, base, home, model):
    """The person was born on 15 March 1980."""
    body = {"marker_id": "potassium", "value": "4", "unit": "mmol/l"}
    refused(owner.post(f"{base}/results", json=body | {"date": "1979-01-01"}), 422, "before_birth")
    refused(owner.post(f"{base}/findings", json={
        "title": "Invented finding", "area": "liver", "date": "1979-01-01"}), 422, "before_birth")
    report = read(owner, base, home, model, dataclasses.replace(
        samples.BLOOD, taken="02.05.1924", reported=""))
    assert get(owner, base, report)["date"] is None
    refused(owner.put(f"{base}/reports/{report}", json={"date": "1924-05-02"}), 422,
            "before_birth")


def test_a_column_with_a_day_that_cannot_be_right(owner, base, home, model):
    page = gases("08.06.2026", "", "09.06.2099")
    page["columns"][1]["date"], page["columns"][3]["date"] = "08.06.2026", "09.06.2099"
    model.otherwise = page
    report = upload(owner, base, samples.Sample("odd", "Alex Sample", "", "", "", "", [
        ("PH", ["7.38", "7.40"], "7,35 - 7,45", ""),
        ("Kalium", ["4,0", "4,4"], "3,5 - 5,1", "mmol/l")], ["08.06.2026", "09.06.2099"]))
    home.work()
    [question] = head(owner, base, report, "day_odd")
    [sample] = question["samples"]
    assert sample["date"] == "2099-06-09"
    path = f"{base}/reports/{report}"
    # Without the right day, the question stays.
    ok(owner.put(path, json={"date": "2026-06-08", "confirmed": True}))
    assert head(owner, base, report, "day_odd")
    ok(owner.put(path, json={"date": "2026-06-08", "confirmed": True, "days": [
        {"id": sample["id"], "was": "2099-06-09", "date": "2026-06-09"}]}))
    assert not head(owner, base, report, "day_odd")
    take_over(owner, base, report)
    assert {(one["date"], one["value"]) for one in values(owner, base, "potassium")} == {
        ("2026-06-08", 4.0), ("2026-06-09", 4.4)}


def test_the_data_check_finds_impossible_days(owner, base):
    ok(owner.post(f"{base}/results", json={
        "marker_id": "potassium", "value": "4", "unit": "mmol/l", "date": "1990-01-01"}))
    ok(owner.patch(base, json={"birth_date": "1995-01-01"}))
    found = [one for one in ok(owner.get(f"{base}/check")) if one["kind"] == "day_odd"]
    assert len(found) == 1 and found[0]["change"] == {}


# 9: several samples of one day

def test_a_duplicate_of_the_second_sample_of_a_day(owner, base):
    body = {"marker_id": "potassium", "date": "2026-02-01", "unit": "mmol/l"}
    ok(owner.post(f"{base}/results", json=body | {"value": "4,0", "time": "08:00"}))
    ok(owner.post(f"{base}/results", json=body | {"value": "4,4", "time": "14:00"}))
    [doubt] = refused(owner.post(f"{base}/results", json=body | {"value": "4,4"}), 409,
                      "please_confirm")["doubts"]
    assert doubt["same"]


# 8: blood pressure

def reading(day, clock, high=120, low=80, pulse=None):
    return Reading(date(2026, 2, day), clock, high, low, pulse)


def test_the_same_reading_without_pulse_or_time():
    saved = [reading(1, "07:00", pulse=60), reading(2, None)]
    found = pressure_file.compare(
        [reading(1, "07:00"), reading(2, "08:00"), reading(2, "20:00"), reading(2, "20:00")],
        saved)
    # One saved reading without a time stands for one reading, not for all of the day.
    assert [(one.day.day, one.time) for one, _other in found.known] == [(1, "07:00"), (2, "08:00")]
    assert found.fresh == [reading(2, "20:00")]
    other = reading(1, "07:00", pulse=75)
    assert pressure_file.compare([other], saved).fresh == [other]


@pytest.mark.parametrize(("file", "saved", "fresh", "known"), [
    ([None, 64], [], [64], []),
    ([None, 75], [60], [75], []),  # the one without a pulse adds nothing
    ([60, 75], [None], [75], [(60, None)]),
    ([60, 75], [None, 75], [], [(60, None), (75, 75)]),
    ([None], [60], [], [(None, 60)]),
    ([64], [None], [], [(64, None)]),
    ([75], [60], [75], []),
    ([60, 60, None], [], [60], []),
])
def test_no_pulse_is_lost_in_any_order(file, saved, fresh, known):
    before = [reading(1, "07:00", pulse=one) for one in saved]
    for pulses in itertools.permutations(file):
        found = pressure_file.compare([reading(1, "07:00", pulse=one) for one in pulses], before)
        assert len(found.fresh) == len(fresh) and len(found.known) == len(known)
        # With one saved reading without a pulse, either of two pulses can belong to it.
        kept = [one.pulse for one in found.fresh] + [one.pulse for one, _other in found.known]
        assert sorted(kept, key=str) == sorted(
            fresh + [one for one, _other in known], key=str)
        assert all(one.pulse == other.pulse or None in (one.pulse, other.pulse)
                   for one, other in found.known)


def test_both_pulses_of_one_minute_are_saved(owner, base):
    path = f"{base}/readings"
    ok(owner.post(path, content=table((1, "07:00", 121, ""))))
    ok(owner.post(path, content=table((1, "07:00", 121, ""), (1, "07:00", 121, 60),
                                      (1, "07:00", 121, 75))))
    rows = ok(owner.get(f"{path}/list"))["readings"]
    assert sorted(one["pulse"] for one in rows) == [60, 75]


@pytest.mark.parametrize("rows", list(itertools.permutations(
    [("07:00", 60), ("07:00", 75), ("08:00", 90)])))
def test_the_order_of_the_rows_does_not_change_what_is_saved(owner, base, home, rows):
    """One saved reading has no pulse, the other one no time."""
    path = f"{base}/readings"
    ok(owner.post(path, content=b"Date,Time,Systolic,Diastolic,Pulse\n2026-02-01,07:00,120,80,\n"))
    with home.app.state.database.write() as session:
        first = session.scalar(select(BloodPressure))
        session.add(BloodPressure(person_id=first.person_id, file_id=first.file_id, day=first.day,
                                  time=None, systolic=120, diastolic=80, pulse=60))
        session.commit()
    assert ok(owner.post(path, content=table(*(
        (1, clock, 120, pulse) for clock, pulse in rows))))["added"] == 1
    with home.app.state.database.read() as session:
        assert sorted((one.time, one.pulse) for one in session.scalars(select(BloodPressure))
                      ) == [("07:00", 60), ("07:00", 75), ("08:00", 90)]


def test_matching_does_not_depend_on_the_order():
    """All small mixtures of known and missing times and pulses."""
    kinds = [(clock, pulse) for clock in ("07:00", None) for pulse in (None, 60, 75)]
    for saved in itertools.combinations_with_replacement(kinds, 2):
        before = [reading(1, one[0], pulse=one[1]) for one in saved]
        for rows in itertools.combinations_with_replacement(kinds, 3):
            seen = set()
            for order in itertools.permutations(rows):
                found = pressure_file.compare(
                    [reading(1, clock, pulse=pulse) for clock, pulse in order], before)
                seen.add((
                    tuple(sorted(str((one.time, one.pulse)) for one in found.fresh)),
                    tuple(sorted(str((one.time, one.pulse, other.time, other.pulse))
                                 for one, other in found.known))))
            assert len(seen) == 1, (saved, rows, seen)


def test_morning_and_evening_are_two_readings():
    morning, evening = (Reading(date(2026, 2, 1), None, 120, 80, part=part)
                        for part in ("morning", "evening"))
    assert pressure_file.compare([evening], [morning]).fresh == [evening]
    late = reading(1, "20:00")
    assert pressure_file.compare([late], [morning]).fresh == [late]
    assert pressure_file.compare([late], [evening]).known == [(late, evening)]


def test_many_equal_readings_are_no_problem():
    rows, saved = ([reading(1, None) for _one in range(count)] for count in (3000, 1500))
    assert len(pressure_file.compare(rows, saved).fresh) == 1500


def test_a_shifted_file_adds_missing_pulses(owner, base):
    path = f"{base}/readings"
    days = (1, 2, 3)
    ok(owner.post(path, content=table(*((day, "07:10", 120 + day, "") for day in days))))
    moved = [(day, "08:10", 120 + day, 64) for day in days]
    ok(owner.post(path, content=table(*moved, (4, "07:00", 130, 70))))
    rows = ok(owner.get(f"{path}/list"))["readings"]
    assert [(one["time"], one["pulse"]) for one in rows] == [("07:00", 70), *[("07:10", 64)] * 3]


def test_a_missing_pulse_never_makes_a_double_reading():
    """The first day holds the reading with and without its pulse, from an older version."""
    first = Reading(date(2026, 2, 1), "07:10", 121, 80)
    saved = [BloodPressure(day=first.day, time="07:10", systolic=121, diastolic=80, pulse=pulse,
                           removed=False) for pulse in (None, 64)]
    found = pressure_file.Compared(shifted=[(dataclasses.replace(
        first, time="08:10", pulse=64), saved[0])])
    pressure_file.complete(found, saved, True)
    assert [one.pulse for one in saved] == [None, 64]


def test_a_clock_that_was_set_differently():
    saved = [reading(day, "23:30", 120 + day) for day in range(1, 5)]
    moved = [Reading(date(2026, 2, day + 1), "00:30", 120 + day, 80) for day in range(1, 5)]
    found = pressure_file.compare(moved, saved)
    assert (len(found.shifted), found.hours, found.fresh) == (4, 1, [])
    # Two are a coincidence.
    assert pressure_file.compare(moved[:2], saved).fresh == moved[:2]


def table(*rows):
    return ("Date,Time,Systolic,Diastolic,Pulse\n" + "".join(
        f"2026-02-{day:02},{clock},{high},80,{pulse}\n" for day, clock, high, pulse in rows)
        ).encode()


def test_files_that_overlap(owner, base):
    path = f"{base}/readings"
    first = table((1, "07:00", 121, ""), (2, "07:00", 122, 60), (3, "07:00", 123, 60))
    ok(owner.post(f"{path}?name=one.csv", content=first))
    more = table((1, "07:00", 121, 64), (2, "07:00", 122, 60), (4, "07:00", 124, 60))
    assert ok(owner.post(f"{path}?name=two.csv", content=more))["added"] == 1
    rows = ok(owner.get(f"{path}/list"))["readings"]
    assert {one["systolic"]: one["pulse"] for one in rows} == {124: 60, 123: 60, 122: 60, 121: 64}
    files = {one["name"]: one["id"] for one in ok(owner.get(path))["files"]}
    ok(owner.delete(f"{path}/files/{files['one.csv']}"))
    rows = ok(owner.get(f"{path}/list"))["readings"]
    assert {one["systolic"] for one in rows} == {121, 122, 124}  # the second file holds them


def test_a_deleted_reading_stays_away(owner, base):
    path = f"{base}/readings"
    content = table((1, "07:00", 121, 60), (2, "07:00", 122, 60))
    ok(owner.post(path, content=content))
    gone = ok(owner.get(f"{path}/list"))["readings"][0]
    ok(owner.delete(f"{path}/{gone['id']}"))
    refused(owner.delete(f"{path}/{gone['id']}"), 404, "not_found")
    seen = ok(owner.post(f"{path}/preview", content=content))
    assert (seen["new"], seen["removed"]) == (0, 1)
    refused(owner.post(path, content=content), 409, "readings_known")
    # Unless somebody wants it back.
    assert ok(owner.post(f"{path}/preview?removed=keep", content=content))["new"] == 1
    assert ok(owner.post(f"{path}?removed=keep", content=content))["added"] == 1
    assert ok(owner.get(path))["count"] == 2


@pytest.mark.parametrize("rows", [1, 2])
@pytest.mark.parametrize("first_goes", [True, False])
def test_a_reading_that_came_back_stands_in_both_files(owner, base, rows, first_goes):
    path = f"{base}/readings"
    content = table(*((day, "07:00", 120 + day, 60) for day in range(1, rows + 1)))
    first = ok(owner.post(f"{path}?name=one.csv", content=content))["id"]
    gone = ok(owner.get(f"{path}/list"))["readings"][0]
    ok(owner.delete(f"{path}/{gone['id']}"))
    again = ok(owner.post(f"{path}?name=two.csv&removed=keep", content=content))
    assert again["added"] == 1
    files = [first, again["id"]] if first_goes else [again["id"], first]
    ok(owner.delete(f"{path}/files/{files[0]}"))
    left = ok(owner.get(path))
    assert left["count"] == rows and [one["id"] for one in left["files"]] == files[1:]
    ok(owner.delete(f"{path}/files/{files[1]}"))
    assert ok(owner.get(path))["count"] == 0


def test_a_shifted_file(owner, base):
    path = f"{base}/readings"
    ok(owner.post(path, content=table(*((day, "07:10", 120 + day, 60) for day in (1, 2, 3)))))
    moved = table(*((day, "08:10", 120 + day, 60) for day in (1, 2, 3)))
    seen = ok(owner.post(f"{path}/preview", content=moved))
    assert (seen["new"], seen["shifted"]) == (0, {"count": 3, "hours": 1})
    refused(owner.post(path, content=moved), 409, "readings_known")
    assert ok(owner.post(f"{path}?shifted=keep", content=moved))["added"] == 3


def test_readings_before_the_birth_are_left_out(owner, base):
    content = b"Date,Time,Systolic,Diastolic\n1970-01-01,00:00,120,80\n2026-02-01,07:00,121,80\n"
    seen = ok(owner.post(f"{base}/readings/preview", content=content))
    assert seen["readings"] == 1 and [one["code"] for one in seen["problems"]] == ["early"]


# 11: the database itself

@pytest.mark.parametrize("change", [
    {"kind": "something"}, {"value": None}, {"sign": "~"}, {"date_source": "guess"}])
def test_the_database_refuses_impossible_results(owner, base, home, change):
    ok(owner.post(f"{base}/results", json={
        "marker_id": "potassium", "value": "4", "unit": "mmol/l", "date": "2026-02-01"}))
    with home.app.state.database.write() as session:
        row = session.scalar(select(Result))
        for name, value in change.items():
            setattr(row, name, value)
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()


def test_the_database_refuses_the_same_reading_twice(owner, base, home, family):
    ok(owner.post(f"{base}/readings", content=table((3, "07:00", 121, 60))))
    with home.app.state.database.write() as session:
        file = session.scalar(select(BloodPressure.file_id))
        one = {"person_id": family["person"], "file_id": file, "day": date(2026, 2, 1),
               "time": "07:00", "systolic": 120, "diastolic": 80, "pulse": 60}
        session.add_all([BloodPressure(**one), BloodPressure(**one | {"pulse": 61})])
        session.flush()
        session.add(BloodPressure(**one))
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()


def test_the_upgrade_keeps_everything_and_drops_double_readings(tmp_path):
    place = tmp_path / "old.sqlite"
    settings = db._alembic(place)
    command.upgrade(settings, "0005")
    with sqlite3.connect(place) as old:
        columns = {row[1]: row for row in old.execute("PRAGMA table_info(people)")}
        assert "name" in columns
        fill(old, "accounts", id="a")
        fill(old, "people", id="p", owner_id="a")
        fill(old, "results", id="r", person_id="p", kind="number", value=4.0, sign=None,
             date_source="sample", report_id=None)
        for file in "fgh":
            fill(old, "reading_files", id=file, person_id="p")
        for number, (file, pulse) in enumerate((
                ("f", 60), ("f", 60), ("f", 61), ("f", None), ("f", None),
                ("g", 60), ("g", 60), ("h", 60), ("h", 61))):
            fill(old, "readings", id=number + 1, person_id="p", file_id=file, day="2026-02-01",
                 time="07:00", systolic=120, diastolic=80, pulse=pulse)
    old.close()
    db.migrate(place)
    with sqlite3.connect(place) as new:
        assert new.execute("SELECT id, removed FROM readings ORDER BY id").fetchall() == [
            (1, 0), (3, 0), (4, 0), (5, 0)]
        # The files of the double ones are remembered.
        assert new.execute("SELECT * FROM reading_sources ORDER BY 1, 2").fetchall() == [
            (1, "g"), (1, "h"), (3, "h")]
        assert new.execute("SELECT id, value FROM results").fetchall() == [("r", 4.0)]
        index, = new.execute("SELECT sql FROM sqlite_master WHERE name = 'uq_readings_once'")
        assert "UNIQUE" in index[0] and "time IS NOT NULL" in index[0]
        assert new.execute("PRAGMA foreign_key_check").fetchall() == []
    new.close()


def fill(old, table, **known):
    """A row with something in every column that needs it."""
    row = {}
    for _number, name, kind, needed, default, _key in old.execute(f"PRAGMA table_info({table})"):
        if name in known:
            row[name] = known[name]
        elif needed and default is None:
            row[name] = ("2026-02-01 00:00:00" if "DATETIME" in kind else "2026-02-01"
                         if kind == "DATE" else "{}" if kind == "JSON" else 0
                         if kind in ("INTEGER", "BOOLEAN", "FLOAT") else "x")
    old.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                list(row.values()))
