"""Results, findings and personal ranges, with a history of every change by hand."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from blutbild_buddy import glucose, medication, numbers, pressure, reading, weight
from blutbild_buddy.assess import Assessment, Profile, assess, in_unit, judge
from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.models import (
    BloodPressure,
    Change,
    Entry,
    Finding,
    Person,
    PersonalRange,
    Report,
    Result,
    RiskMark,
)
from blutbild_buddy.problems import Problem, not_found

__all__ = ("judge", "reading")  # used through this module by the addresses
FIELDS = {
    "result": ("report_id", "page", "marker_id", "name", "date", "time", "date_source", "kind",
               "sign", "value", "word", "titer", "unit", "low", "high", "expected", "highest_titer",
               "printed", "note", "used", "corrected", "clarified", "ai"),
    "finding": ("report_id", "page", "date", "title", "quote", "area", "follow_up", "due", "note",
                "ai"),
    "range": ("low", "high", "unit", "expected", "highest_titer", "printed", "note"),
}
TABLES = {"result": Result, "finding": Finding, "range": PersonalRange}
_DATES = ("date", "due")
# What a doctor explained was this value. For another one the explanation does not count.
_EXPLAINED = ("marker_id", "kind", "sign", "value", "word", "titer", "unit")


def read_result(knowledge: Knowledge, marker_id: str | None, value: str, unit: str,
                range_text: str) -> dict:
    """The fields of a result from what is printed. The unit may be unknown."""
    marker = knowledge.markers.get(marker_id) if marker_id else None
    found = reading.value(value, knowledge, unit or None)
    unit_text = unit.strip() or found.rest
    unit_id = reading.unit_of(unit_text, knowledge, marker)
    if found.kind != "number":
        unit_id = None
    elif unit_id is None and unit_text and not unit.strip():
        unit_text = ""  # a flag such as "H", not a unit
    expected = reading.expected(range_text, knowledge, unit_text or None)
    fields = {
        "marker_id": marker_id, "kind": found.kind, "sign": found.sign, "value": found.value,
        "word": found.word, "titer": found.titer,
        "unit": unit_id or (unit_text[:40] or None if found.kind == "number" else None),
        "low": None, "high": None, "expected": None, "highest_titer": None,
        "printed": {"value": value.strip()[:200], "unit": unit.strip()[:40],
                    "range": range_text.strip()[:200]},
    }
    if expected is not None:
        low, high = expected.low, expected.high
        # "3.5 - 5.1 mmol/l" beside a value in mEq/l
        other = reading.unit_of(expected.rest, knowledge, marker)
        if other and other != fields["unit"] and fields["kind"] == "number":
            low, high = (None if one is None else in_unit(
                knowledge, marker, one, other, fields["unit"]) for one in (low, high))
        fields |= {"low": low, "high": high, "expected": list(expected.words) or None,
                   "highest_titer": expected.titer}
    return fields


def result_fields(knowledge: Knowledge, text: dict, printed_name: str | None = None,
                  strict: bool = True) -> dict:
    """What a person typed in or confirmed, checked. Tells them what is wrong.

    Not strict: an odd unit or range is kept as text, and the result is not assessed.
    """
    marker_id = text["marker_id"]
    marker = knowledge.markers.get(marker_id) if marker_id else None
    if marker_id and (marker is None or marker.material == "body"):
        raise Problem(422, "invalid", fields=["marker_id"])
    if marker is None and not text["name"]:
        raise Problem(422, "invalid", fields=["name"])
    fields = read_result(knowledge, marker_id, text["value"], text["unit"], text["range"])
    fields["name"] = text["name"] or marker.name.en
    fields["printed"]["name"] = printed_name or fields["name"]
    if fields["kind"] == "none":
        raise Problem(422, "value_unreadable", fields=["value"])
    if fields["kind"] == "number" and fields["value"] < 0 and not _below_zero(marker, fields):
        raise Problem(422, "value_negative", fields=["value"])
    if strict and text["range"] and all(fields[name] is None for name in (
            "low", "high", "expected", "highest_titer")):
        raise Problem(422, "range_unreadable", fields=["range"])
    if strict and fields["kind"] == "number" and marker and marker.unit and not fields["unit"]:
        raise Problem(422, "unit_missing", fields=["unit"])
    return fields | {"date": text["date"], "time": text.get("time"),
                     "date_source": text["date_source"], "note": text["note"]}


def _below_zero(marker, fields: dict) -> bool:
    """Only a few results can be negative, such as base excess. Their ranges show it."""
    if marker is None or (fields["low"] or 0) < 0:
        return True
    ranges = [one for one in marker.ranges if one.kind == "number"]
    return not ranges or any((one.low or 0) < 0 for one in ranges)


def possible_day(day: date, birth_date: date | None) -> bool:
    """The one rule for the day of a result, wherever it comes from."""
    return (birth_date or date(1900, 1, 1)) <= day <= date.today()


def check_day(person: Person, day: date) -> None:
    if person.birth_date and day < person.birth_date:
        raise Problem(422, "before_birth", fields=["date"])


def snapshot(kind: str, row) -> dict:
    values = {name: getattr(row, name) for name in FIELDS[kind]}
    return {name: value.isoformat() if isinstance(value, (date, datetime)) else value
            for name, value in values.items()}


def _restore(values: dict) -> dict:
    return {name: date.fromisoformat(value) if name in _DATES and value else value
            for name, value in values.items()}


def _find(db: Session, person: Person, kind: str, item_id: str):
    if kind == "range":
        return db.get(PersonalRange, (person.id, item_id))
    row = db.get(TABLES[kind], item_id)
    return row if row is not None and row.person_id == person.id else None


def get(db: Session, person: Person, kind: str, item_id: str):
    row = _find(db, person, kind, item_id)
    if row is None:
        raise not_found()
    return row


def write(db: Session, person: Person, kind: str, item_id: str | None, values: dict | None,
          by: str):
    """Add, change or delete (`values` is None) one record and remember what it was."""
    row = _find(db, person, kind, item_id) if item_id else None
    before = snapshot(kind, row) if row is not None else None
    if values is None:
        if row is None:
            raise not_found()
        db.delete(row)
    elif row is None:
        row = TABLES[kind](person_id=person.id, **values)
        if item_id:
            setattr(row, "marker_id" if kind == "range" else "id", item_id)
        db.add(row)
    else:
        if kind == "result" and "clarified" not in values and any(
                name in values and values[name] != getattr(row, name) for name in _EXPLAINED):
            values = values | {"clarified": None}
        for name, value in values.items():
            setattr(row, name, value)
    db.flush()
    after = snapshot(kind, row) if values is not None else None
    if _without_mark(before) != _without_mark(after):
        key = row.marker_id if kind == "range" else row.id
        db.add(Change(person_id=person.id, kind=kind, item_id=key, before=before, after=after,
                      by=by))
        db.flush()
    return row


def _without_mark(values: dict | None) -> dict | None:
    """Without "only read by the AI". That a person agrees with a value does not change it."""
    return values and {name: value for name, value in values.items() if name != "ai"}


def change_result(db: Session, person: Person, knowledge: Knowledge, result_id: str, change: dict,
                  by: str, seen: bool = False) -> None:
    """Change one thing in a saved result. Everything else is read again from the text.
    `seen`: a person has compared it with the report, so it is no longer only read by the AI."""
    row = get(db, person, "result", result_id)
    fields = change
    if "used" not in change:
        text = {"marker_id": row.marker_id, "name": row.name, "value": row.printed["value"],
                "unit": row.printed["unit"], "range": row.printed["range"], "date": row.date,
                "time": row.time, "date_source": row.date_source, "note": row.note}
        fields = result_fields(knowledge, text | change, row.printed.get("name"), strict=False)
        fields["corrected"] = row.corrected or "value" in change
    write(db, person, "result", row.id, fields | ({"ai": None} if seen else {}), by)


def undo(db: Session, person: Person, change_id: int, by: str) -> None:
    change = db.get(Change, change_id)
    if change is None or change.person_id != person.id:
        raise not_found()
    row = _find(db, person, change.kind, change.item_id)
    now = snapshot(change.kind, row) if row is not None else None
    after = change.after
    if after is not None and now is not None:
        # Changes from older versions of the app do not know every field.
        after = {name: after.get(name) for name in now}
    if change.undone or _without_mark(now) != _without_mark(after):
        # Something newer was changed since. That has to be undone first.
        raise Problem(409, "undo_too_late")
    before = None if change.before is None else _restore(change.before)
    if before and after and before.get("ai") == after.get("ai"):
        before.pop("ai", None)  # this change did not confirm it. Somebody may have since
    row = write(db, person, change.kind, change.item_id, before, by)
    if before and before.get("ai"):  # nobody has confirmed it any more
        for entry in db.scalars(select(Entry).where(Entry.item_id == row.id)):
            entry.ai = entry.ai and {name: value for name, value in entry.ai.items()
                                     if name != "confirmed"}
    last = db.scalar(select(Change).where(Change.person_id == person.id)
                     .order_by(Change.id.desc()).limit(1))
    # An undone change and the one that undid it both leave the list.
    change.undone = last.undone = True


def forget(db: Session, person: Person, report_id: str) -> None:
    """Before a report is deleted: its values also leave the history of changes."""
    for change in db.scalars(select(Change).where(
            Change.person_id == person.id, Change.kind != "range")):
        if any(one and one.get("report_id") == report_id for one in (change.before, change.after)):
            db.delete(change)
    db.flush()


def columns(db: Session, person: Person) -> tuple[dict[str, tuple], set[tuple]]:
    """For results from pages with several samples: the page as it was read, and the sample.
    Also the pages where a person confirmed that the samples have the same values."""
    sample = Entry.printed["sample"].as_string()
    confirmed = {
        (report_id, one["page"]) for report_id, printed in db.execute(
            select(Report.id, Report.printed).where(Report.person_id == person.id))
        for one in (printed or {}).get("questions", ())
        if one["code"] == "same_values" and one.get("confirmed")}
    places = {
        item_id: ((report_id, reading, page), name)
        for item_id, report_id, reading, page, name in db.execute(
            select(Entry.item_id, Entry.report_id, Entry.reading, Entry.page, sample)
            .join(Report, Report.id == Entry.report_id)
            .where(Report.person_id == person.id, Entry.kind == "value",
                   Entry.item_id.is_not(None), sample != ""))}
    return places, confirmed


def profile(person: Person) -> Profile:
    return Profile(person.birth_date, person.sex)


def load(db: Session, person: Person) -> tuple[list[Result], list[Finding], dict]:
    results = list(db.scalars(select(Result).where(Result.person_id == person.id)
                              .order_by(Result.date, Result.time, Result.created_at, Result.id)))
    findings = list(db.scalars(select(Finding).where(Finding.person_id == person.id)
                               .order_by(Finding.date.desc(), Finding.id)))
    ranges = {one.marker_id: one for one in db.scalars(
        select(PersonalRange).where(PersonalRange.person_id == person.id))}
    return results, findings, ranges


def readings(db: Session, person: Person) -> list[pressure.Reading]:
    """All readings of blood pressure, oldest first."""
    one = BloodPressure
    return [pressure.Reading(*row) for row in db.execute(
        select(one.day, one.time, one.systolic, one.diastolic, one.pulse, one.part, one.irregular,
               one.note)
        .where(one.person_id == person.id, one.removed.is_(False))
        .order_by(one.day, one.time.is_(None), one.time, one.part.desc(), one.id))]


@dataclass
class Everything:
    """What is known about one person, with the status that the rules give it.

    `results` ends with averages of home readings, so the same rules apply.
    """

    assessment: Assessment
    results: list
    findings: list[Finding]
    ranges: dict
    readings: list[pressure.Reading]
    limits: dict  # of blood pressure and pulse for this person
    glucose_readings: list[glucose.Reading] = field(default_factory=list)
    weight_readings: list[weight.Reading] = field(default_factory=list)
    # Changes no status and no risk. It only explains them.
    medications: list[medication.Medication] = field(default_factory=list)

    @property
    def printed(self) -> list[Result]:
        """Only what comes from reports or was typed in."""
        return [one for one in self.results if not isinstance(one, pressure.Average)]


def assessment(db: Session, person: Person, knowledge: Knowledge, today: date) -> Everything:
    results, findings, ranges = load(db, person)
    rows, about = readings(db, person), profile(person)
    glucose_rows = glucose.readings(db, person)
    weight_rows = weight.readings(db, person)
    results = [*results, *pressure.averages(rows, pressure.units(knowledge)),
               *glucose.averages(glucose_rows, knowledge, today)]
    limits = pressure.limits(knowledge, about, ranges, today)
    extra = [*pressure.risks(knowledge, about, rows, limits, today),
             *glucose.risks(knowledge, about, glucose_rows, today),
             *weight.risks(knowledge, about, person, weight_rows, today)]
    return Everything(assess(knowledge, about, results, findings, ranges, today, extra),
                      results, findings, ranges, rows, limits, glucose_rows, weight_rows,
                      medication.load(db, person))


def discussed(db: Session, person: Person, risks: list, results: list) -> dict[str, dict]:
    """What a doctor said about these risks, by their keys."""
    marks = {one.key: one for one in db.scalars(
        select(RiskMark).where(RiskMark.person_id == person.id))}
    found = {}
    for risk in risks:
        mark, said = marks.get(risk.key), risk.clarified
        # What was said before an older result, or a lower BMI, was clarified was about that one.
        if mark and said and said["open_again"] and mark.date.isoformat() <= said["date"]:
            continue
        if mark and not any(old.used and old.clarified and old.marker_id in risk.markers
                            and old.id not in risk.to_clarify
                            and mark.date.isoformat() <= old.clarified["date"] for old in results):
            found[risk.key] = {"date": mark.date, "note": mark.note, "by": mark.by}
    return found


def result_value(one, knowledge, language: str):
    if one.kind == "number":
        return f"{one.sign} {numbers.written(one.value, language)}" if one.sign else one.value
    if one.kind == "titer":
        return f"{one.sign or ''}1:{one.titer}"
    if one.word in knowledge.words:
        return getattr(knowledge.words[one.word].name, language)
    return one.printed["value"]


def clean(text: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text).strip()
