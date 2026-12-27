"""From a reading to saved results: comparing with an older reading, and the import."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from blutbild_buddy import extract, reading, records
from blutbild_buddy.assess import Profile
from blutbild_buddy.knowledge.lookup import Knowledge, name_key
from blutbild_buddy.models import Entry, Finding, Person, Report, Result, now
from blutbild_buddy.problems import Problem

SAVED = {"value": Result, "finding": Finding}
# The import changes a result that was saved before: read differently, or corrected in the review.
REPLACES = ("differs_from_saved", "correction")


def known(db: Session, person: Person, report: Report) -> extract.Known:
    results = db.scalars(select(Result).where(Result.person_id == person.id).order_by(Result.date))
    others = db.scalars(select(Report).where(
        Report.person_id == person.id, Report.id != report.id, Report.imported_at.is_not(None)))
    names = {name_key(one.printed["person"]) for one in others
             if one.printed and one.printed.get("person")}
    return extract.Known(
        person.name, person.birth_date, person.sex,
        tuple(one for one in results if one.report_id != report.id), frozenset(names))


def _same(entry: Entry, new: dict) -> bool:
    if entry.kind != new["kind"] or entry.page != new["page"]:
        return False
    names = ("quote",) if new["kind"] == "finding" else ("name", "column")
    return all(name_key(entry.printed.get(one, "")) == name_key(new["printed"].get(one, ""))
               for one in names)


def _equal(entry: Entry, new: dict) -> bool:
    return all("".join(str(entry.printed.get(one, "")).split()) == "".join(
        str(new["printed"].get(one, "")).split()) for one in ("value", "unit", "range"))


def _again(entry: Entry, new: dict, day: date | None) -> bool:
    """The same value, although the heading of its column or the name was read differently.
    Without this, it would be saved a second time."""
    if entry.kind != "value" or new["kind"] != "value":
        return False
    then, now_read = entry.content, new["content"]
    if any("".join(str(entry.printed.get(one, "")).split()) != "".join(
            str(new["printed"].get(one, "")).split()) for one in ("value", "unit")):
        return False
    same_marker = then["marker_id"] and then["marker_id"] == now_read["marker_id"]
    return bool(
        (same_marker or name_key(entry.printed.get("name", "")) == name_key(
            new["printed"].get("name", "")))
        and (then["date"] or day and day.isoformat()) == (
            now_read["date"] or day and day.isoformat())
        and not extract.other_sample(then.get("time"), now_read.get("time")))


def _matches(old: list[Entry], found: list[dict], day: date | None) -> list[Entry | None]:
    """For every new entry the older one that it replaces. The clearest ones first."""
    left, matches = list(old), [None] * len(found)
    for fits in (_same, lambda one, new: one.page == new["page"] and _again(one, new, day),
                 lambda one, new: _again(one, new, day)):
        for place, new in enumerate(found):
            if matches[place] is None and (
                    before := next((one for one in left if fits(one, new)), None)):
                matches[place] = before
                left.remove(before)
    return matches


def save_reading(db: Session, report: Report, head: dict, found: list[dict]) -> None:
    """Replace the entries. What was decided before stays, if it was read the same way."""
    old = list(db.scalars(select(Entry).where(Entry.report_id == report.id)
                          .order_by(Entry.position)))
    report.reading += 1
    if report.imported_at is None:
        report.date = date.fromisoformat(head["date"]) if head["date"] else None
        report.date_source, report.lab = head["date_source"], head["lab"]
        report.printed = head
    else:
        # The person and the date were confirmed. What is new are columns that look wrong.
        report.printed = (report.printed or {}) | {"columns": head["columns"], "questions": [
            *(one for one in (report.printed or {}).get("questions", ())
              if one["code"] != "same_values"),
            *(one for one in head["questions"] if one["code"] == "same_values")]}
    matches = _matches(old, found, report.date)
    for position, (new, before) in enumerate(zip(found, matches, strict=True)):
        entry = Entry(report_id=report.id, reading=report.reading, position=position, **new)
        questions = new["questions"]
        if before is not None:
            old.remove(before)
            db.delete(before)  # the new entry takes its place
            entry.item_id = before.item_id
            # Not decided yet: a newer version of the app may know more now.
            if _equal(before, new) and (before.edited or before.decision or before.item_id):
                # What was decided before the app knew times gets the one that is printed.
                entry.content = {"time": new["content"].get("time")} | before.content
                if not reading.sample_time(entry.content["time"]) and new["content"].get("time"):
                    entry.content = entry.content | {"time": new["content"]["time"]}
                entry.edited = before.edited
                entry.decision, questions = before.decision, before.questions
                if entry.decision is None and before.item_id:
                    entry.decision = "use"
            elif before.item_id:
                questions = [{"code": "differs_from_saved", "saved": before.printed}, *questions]
        elif report.imported_at is not None and new["kind"] == "value":
            questions = questions or [{"code": "new_in_report"}]
        entry.questions = questions
        if entry.decision is None and _already_there(questions):
            entry.decision = "skip"
        db.add(entry)
    for entry in old:
        if entry.item_id is None and not entry.edited:
            db.delete(entry)
            continue
        # Saved or typed in before, but not found this time. It stays until somebody decides.
        entry.position += len(found)
        if entry.item_id and entry.decision != "skip" and entry.reading:
            entry.decision, entry.questions = None, [{"code": "not_read_again"}]
    db.flush()
    leave_out_deleted(db, report)
    report.state, report.error = "review", None


def leave_out_deleted(db: Session, report: Report) -> None:
    """What somebody deleted after the import does not come back by itself."""
    for entry in db.scalars(select(Entry).where(
            Entry.report_id == report.id, Entry.item_id.is_not(None))):
        if db.get(SAVED[entry.kind], entry.item_id) is None:
            entry.item_id, entry.decision = None, "skip"


def saved_meanwhile(db: Session, person: Person, report: Report, knowledge: Knowledge) -> bool:
    """Two reports with the same values can be read before one of them is imported.
    True if somebody has to look at a value again."""
    around, asks = known(db, person, report), False
    quotes = {(one.date, name_key(one.quote)) for one in db.scalars(select(Finding).where(
        Finding.person_id == person.id, Finding.report_id != report.id)) if one.quote}
    for entry in db.scalars(select(Entry).where(
            Entry.report_id == report.id, Entry.item_id.is_(None))):
        if entry.decision == "skip" or any(
                one["code"] == "duplicate" and not one.get("here") for one in entry.questions):
            continue
        day = day_of(report, entry.content)
        if entry.kind == "finding":
            if (day, name_key(entry.content["quote"])) in quotes:
                entry.questions = [*entry.questions, {"code": "duplicate", "same": True}]
                entry.decision = "skip"
            continue
        found = [one for one in extract.check_value(knowledge, entry.content, day, around)
                 if one["code"] == "duplicate"]
        if found:
            entry.questions = [*entry.questions, *found]
            entry.decision = "skip" if found[0]["same"] else None
            asks = asks or entry.decision is None
    return asks


def _already_there(questions: list[dict]) -> bool:
    """The same value of the same day was saved before. That needs no question."""
    return bool(questions) and all(
        one["code"] == "duplicate" and one["same"] for one in questions)


def open_questions(report: Report, entries: list[Entry]) -> int:
    head = sum(1 for one in (report.printed or {}).get("questions", ())
               if one["code"] != "date_missing" and not one.get("confirmed"))
    return (head + (report.date is None)
            + sum(1 for one in entries if one.questions and one.decision is None))


def day_of(report: Report, content: dict) -> date | None:
    return date.fromisoformat(content["date"]) if content["date"] else report.date


def result_fields(knowledge: Knowledge, report: Report, entry: Entry) -> dict:
    fields = records.result_fields(knowledge, entry.content | {
        "date": day_of(report, entry.content), "date_source": report.date_source},
        entry.printed.get("name") or None, strict=False)
    return fields | {"page": entry.page or None}


def finding_fields(report: Report, entry: Entry) -> dict:
    content = entry.content
    return {name: content[name] for name in ("title", "quote", "area", "follow_up", "note")} | {
        "date": day_of(report, content), "page": entry.page or None,
        "due": date.fromisoformat(content["due"]) if content["due"] else None}


def import_report(db: Session, person: Person, report: Report, knowledge: Knowledge,
                  by: str) -> int:
    """Confirmed entries become results and findings. All or nothing."""
    entries = list(db.scalars(select(Entry).where(Entry.report_id == report.id)
                              .order_by(Entry.position)))
    if report.state != "review":
        raise Problem(409, "not_in_review")
    if open_questions(report, entries):
        raise Problem(409, "questions_open")
    count = 0
    for entry in entries:
        kind = "result" if entry.kind == "value" else "finding"
        saved = db.get(SAVED[entry.kind], entry.item_id) if entry.item_id else None
        if entry.decision == "skip":
            if saved is not None and kind == "result":
                records.write(db, person, kind, saved.id, {"used": False}, by)
            continue
        if entry.kind == "value":
            fields = result_fields(knowledge, report, entry) | {"corrected": entry.edited}
        else:
            fields = finding_fields(report, entry)
        if saved is None:
            saved = SAVED[entry.kind](person_id=person.id, report_id=report.id, **fields)
            db.add(saved)
            db.flush()
            entry.item_id = saved.id
            count += 1
        elif any(one["code"] in REPLACES for one in entry.questions):
            records.write(db, person, kind, saved.id, fields, by)
            # Done. Another import must not replace what is changed later.
            entry.questions = [one for one in entry.questions if one["code"] not in REPLACES]
            count += 1
        elif kind == "result" and entry.content.get("time") and not reading.sample_time(saved.time):
            records.write(db, person, kind, saved.id, {"time": entry.content["time"]}, by)
    report.state, report.imported_at, report.imported_by = "done", now(), by
    db.flush()
    return count


def as_read(entry: Entry) -> dict:
    """The texts as printed, or what the words of another language mean."""
    return {one: entry.printed.get(one, "") for one in ("value", "unit", "range")} | (
        entry.printed.get("meant") or {})


def recheck(db: Session, person: Person, report: Report, entry: Entry,
            knowledge: Knowledge) -> list[dict]:
    """The questions about a value after somebody changed it."""
    if entry.kind != "value":
        return []
    return extract.check_value(knowledge, entry.content, day_of(report, entry.content),
                               known(db, person, report), entry.item_id)


def profile(person: Person) -> Profile:
    return Profile(person.birth_date, person.sex)
