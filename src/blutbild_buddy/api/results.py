"""Results, findings and personal ranges of one person."""

from collections import defaultdict
from dataclasses import asdict
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import AfterValidator, BaseModel, Field, StringConstraints
from pydantic_core import to_json
from sqlalchemy import select
from sqlalchemy.orm import Session

from blutbild_buddy import (
    extract,
    glucose_lab,
    medication,
    pressure,
    records,
    review,
    units,
    weight,
)
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.api.fields import Day, Note, Short, Time
from blutbild_buddy.assess import Judged, Seen, area_of, comparable, in_order, in_unit
from blutbild_buddy.knowledge import names
from blutbild_buddy.models import Change, Entry, Person, PersonalRange, Report, Result
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/people/{person_id}")

CHANGES_SHOWN = 100


def judged_out(one: Judged) -> dict:
    used = one.used
    return {
        "status": one.status, "reason": one.reason, "notable": one.notable,
        "act_soon": one.act_soon, "harmless": one.harmless,
        "range": {"source": used.source, "low": used.low, "high": used.high, "unit": used.unit,
                  "words": used.words, "titer": used.titer, "checked": used.checked}
        if used else None,
    }


def result_out(knowledge, one: Result, judged: Judged) -> dict:
    return {
        "id": one.id, "marker_id": one.marker_id, "name": one.name,
        "area": area_of(knowledge, one), "date": one.date, "time": one.time,
        "date_source": one.date_source, "kind": one.kind, "sign": one.sign, "value": one.value,
        "word": one.word, "titer": one.titer, "unit": one.unit, "text": one.printed["value"],
        "used": one.used, "corrected": one.corrected, "ai": bool(one.ai),
        "clarified": one.clarified, "note": one.note, "fasting_open": names.fasting_open(one),
        "report_id": one.report_id,
        "average": {"first": one.first, "days": one.days, "readings": one.readings,
                    "period": one.average_period}
        if isinstance(one, pressure.Average) else None,
    } | judged_out(judged)


def finding_out(one) -> dict:
    return {"id": one.id, "date": one.date, "title": one.title, "quote": one.quote,
            "area": one.area, "follow_up": one.follow_up, "due": one.due, "note": one.note,
            "report_id": one.report_id, "page": one.page, "ai": bool(one.ai)}


def range_out(one) -> dict:
    return {"marker_id": one.marker_id, "printed": one.printed, "unit": one.unit,
            "note": one.note}


def step_out(one) -> dict:
    return {"id": one.id, "day": one.day, "precision": one.precision, "amount": one.amount,
            "unit": one.unit, "frequency": one.frequency, "reason": one.reason}


def medication_out(one: medication.Medication) -> dict:
    return {"id": one.id, "name": one.name, "substance": one.substance,
            "steps": [step_out(step) for step in one.steps]}


@router.get("/results")
def list_results(access: Viewer, request: Request, db: Db):
    """Everything for the overview, the risks and the results at once."""
    knowledge = request.app.state.knowledge.knowledge(db)
    everything = records.assessment(db, access.person, knowledge, date.today())
    found = everything.assessment
    # Of two units of one sample, the main unit of the marker is last, as for the status.
    # If somebody chose a unit, what was printed in it comes before what has to be converted.
    chosen = access.me.account.units or {}
    results = sorted(everything.results, key=lambda one: (
        one.date, one.time or "",
        one.marker_id in knowledge.markers
        and one.unit == (chosen.get(one.marker_id) or knowledge.markers[one.marker_id].unit)))
    series = _in_one_unit(knowledge, results, found.seen, chosen)
    profile = records.profile(access.person)
    glucose_unit = units.glucose_unit(knowledge, chosen, everything.glucose_readings, results)
    marks = records.discussed(db, access.person, [*found.risks, *found.settled], results)

    def risk_out(one) -> dict:
        out = asdict(one) | {"discussed": marks.get(one.key)}
        if one.detail and "unit" in one.detail:  # a single reading of a meter
            out["detail"] = units.show(knowledge, chosen, one.markers[0], one.detail)
        if one.clarified:  # the weight at that time
            out["clarified"] = units.show(knowledge, chosen, weight.MARKER, one.clarified)
        return out

    def shown(one) -> dict:
        out = result_out(knowledge, one, found.seen[one.id]) | series.get(one.id, {})
        estimate = glucose_lab.estimate(knowledge, one, profile, glucose_unit)
        return units.show(knowledge, chosen, one.marker_id, out) | (
            {"estimate": estimate} if estimate else {})

    # Written at once, because looking at every field again takes as long as everything above.
    return Response(to_json({
        "results": [shown(one) for one in results],
        "readings": len(everything.readings),
        "glucose_readings": len(everything.glucose_readings),
        "weight_readings": len(everything.weight_readings),
        "findings": [finding_out(one) for one in everything.findings],
        "ranges": [range_out(one) for one in everything.ranges.values()],
        "medications": [medication_out(one) for one in everything.medications],
        "areas": [asdict(one) for one in found.areas],
        "risks": [risk_out(one) for one in found.risks],
        "settled": [risk_out(one) for one in found.settled],
    }), media_type="application/json")


@router.get("/unconfirmed")
def list_unconfirmed(access: Viewer, request: Request, db: Db):
    """Everything with the mark "AI", which no person has confirmed, in the order of the reports.
    With the units as printed, because it is compared with them."""
    knowledge = request.app.state.knowledge.knowledge(db)
    everything = records.assessment(db, access.person, knowledge, date.today())
    reports = {one.id: one for one in db.scalars(
        select(Report).where(Report.person_id == access.person.id))}
    entries = {one.item_id: one for one in db.scalars(select(Entry).where(
        Entry.report_id.in_(reports), Entry.item_id.is_not(None)))}
    found = []
    for kind, rows in (("result", everything.printed), ("finding", everything.findings)):
        for one in rows:
            if not one.ai:
                continue
            entry = entries.get(one.id)
            out = (result_out(knowledge, one, everything.assessment.seen[one.id])
                   if kind == "result" else finding_out(one))
            found.append((_place(reports.get(one.report_id), one, entry), {
                "kind": kind, "item": out, "report_id": one.report_id, "page": one.page,
                "column": entry.printed.get("column", "") if entry else "",
                "printed": one.printed if kind == "result" else None}))
    return [one for _place_of, one in sorted(found, key=lambda each: each[0])]


def _place(report: Report | None, one, entry: Entry | None) -> tuple:
    """The newest report first."""
    day = (report and report.date) or one.date
    return -day.toordinal(), one.report_id or "", one.page or 0, (
        entry.position if entry else 0), one.id


def _in_one_unit(knowledge, results, judged, chosen: dict[str, str]) -> dict[str, dict]:
    """For the charts: numbers also in the chosen unit, or else in the newest one into which they
    can be converted.

    Results with the same unit then belong into one chart. All others need one of their own.
    """
    lines, converted = defaultdict(list), {}
    for one in results:
        if one.used:
            marker = knowledge.markers.get(one.marker_id)
            lines[one.marker_id or f":{one.name.strip().lower()}"].append(
                Seen(one, judged[one.id], marker))
    for line in lines.values():
        for part in comparable(knowledge, line[0].marker, in_order(line), lambda one: one.result):
            newest = part[-1].result
            unit = chosen.get(newest.marker_id)
            if unit is None or in_unit(
                    knowledge, part[-1].marker, newest.value, newest.unit, unit) is None:
                unit = newest.unit
            for seen in part:
                one = seen.result
                if one.unit != unit:
                    value = in_unit(knowledge, seen.marker, one.value, one.unit, unit)
                    converted[one.id] = {"same": {"value": value, "unit": unit}}
    return converted


def check_seen(body: BaseModel, now: dict | None, *fields: str) -> None:
    """The page sends back what it was given, as `seen`. If one of the fields that it is about to
    write is different by now, somebody else changed it, and that must not be lost."""
    if "seen" not in body.model_fields_set:
        return
    now = jsonable_encoder(now)
    if body.seen is None or now is None:
        same = body.seen is now
    else:
        same = all(name in body.seen and body.seen[name] == now[name] for name in fields)
    if not same:
        raise Problem(409, "changed_meanwhile")


class ResultIn(BaseModel):
    marker_id: Annotated[str, Field(max_length=60)] | None = None
    name: Annotated[Short, StringConstraints(max_length=100)] = ""
    date: Day
    time: Time | None = None
    date_source: Literal["sample", "report"] = "sample"
    value: Annotated[Short, StringConstraints(min_length=1)]
    unit: Annotated[Short, StringConstraints(max_length=40)] = ""
    range: Short = ""
    note: Note = ""
    # A person has seen the doubts about this value and wants to save it all the same.
    confirmed: bool = False


# What is asked about while somebody types in a value. The page explains everything else.
DOUBTS = ("duplicate", "decimal_point", "unlikely")


def ask_first(db: Session, person: Person, knowledge, body: ResultIn,
              item_id: str | None = None) -> None:
    """The same rules as in the review of a report."""
    if body.confirmed:
        return
    known = extract.Known(person.name, person.birth_date, person.sex, tuple(
        db.scalars(select(Result).where(Result.person_id == person.id).order_by(Result.date))))
    doubts = [one for one in extract.check_value(
        knowledge, body.model_dump(exclude={"date", "confirmed", "seen"}), body.date, known,
        item_id) if one["code"] in DOUBTS]
    if doubts:
        raise Problem(409, "please_confirm", doubts=doubts)


def result_fields(knowledge, body: ResultIn, printed_name: str | None = None) -> dict:
    return records.result_fields(knowledge, body.model_dump(), printed_name)


@router.post("/results")
def add_result(body: ResultIn, access: Editor, request: Request, db: Db):
    knowledge = request.app.state.knowledge.knowledge(db)
    records.check_day(access.person, body.date)
    fields = result_fields(knowledge, body)
    ask_first(db, access.person, knowledge, body)
    row = records.write(db, access.person, "result", None, fields, access.me.account.name)
    db.commit()
    return {"id": row.id}


@router.get("/results/{result_id}")
def get_result(result_id: str, access: Viewer, request: Request, db: Db):
    """With everything that the page for corrections needs."""
    one = records.get(db, access.person, "result", result_id)
    knowledge = request.app.state.knowledge.knowledge(db)
    personal = records.load(db, access.person)[2].get(one.marker_id)
    judged = records.judge(knowledge, one, records.profile(access.person), personal)
    report = db.get(Report, one.report_id) if one.report_id else None
    changes = db.scalars(select(Change).where(
        Change.person_id == access.person.id, Change.kind == "result", Change.item_id == one.id,
        Change.undone.is_(False)).order_by(Change.id.desc()))
    return result_out(knowledge, one, judged) | {
        "printed": one.printed, "page": one.page,
        "first": next((change.before["printed"] for change in reversed(list(changes))
                       if change.before), None),
        "report": {"id": report.id, "file_name": report.file_name} if report else None,
        "personal": range_out(personal) if personal else None,
    }


class ResultChange(ResultIn):
    seen: dict | None = None  # see `check_seen`


@router.put("/results/{result_id}")
def correct_result(result_id: str, body: ResultChange, access: Editor, request: Request, db: Db):
    one = records.get(db, access.person, "result", result_id)
    names = ("marker_id", "name", "date", "time", "date_source", "printed", "note")
    check_seen(body, {name: getattr(one, name) for name in names}, *names)
    knowledge = request.app.state.knowledge.knowledge(db)
    records.check_day(access.person, body.date)
    fields = result_fields(knowledge, body, one.printed.get("name"))
    if any(fields[name] != getattr(one, name) for name in (
            "marker_id", "name", "date", "time", "kind", "sign", "value", "word", "titer",
            "unit")):
        ask_first(db, access.person, knowledge, body, one.id)  # not for a new note
    was_ai = one.ai
    records.write(db, access.person, "result", one.id, fields | {"corrected": True, "ai": None},
                  access.me.account.name)
    review.confirm_saved(db, one, was_ai)
    db.commit()
    return {"ok": True}


class UsedIn(BaseModel):
    used: bool
    reason: Note = ""  # added to the note


@router.put("/results/{result_id}/used")
def use_result(result_id: str, body: UsedIn, access: Editor, db: Db):
    one = records.get(db, access.person, "result", result_id)
    # What was noted before stays. If there is no room, the reason is cut.
    more = {"note": "; ".join(filter(None, (one.note, body.reason)))[:500]} if body.reason else {}
    was_ai = one.ai
    records.write(db, access.person, "result", result_id, {"used": body.used, "ai": None} | more,
                  access.me.account.name)
    review.confirm_saved(db, one, was_ai)
    db.commit()
    return {"ok": True}


class ClarifiedIn(BaseModel):
    date: Day
    note: Annotated[Note, StringConstraints(min_length=1)]
    # For a value beyond the limit for "Act soon": a doctor has really seen it.
    confirmed: bool = False


@router.put("/results/{result_id}/clarified")
def clarify_result(result_id: str, body: ClarifiedIn, access: Editor, request: Request, db: Db):
    """A doctor explained this one result. Its status stays, but it needs no attention any more."""
    one = records.get(db, access.person, "result", result_id)
    found = records.assessment(db, access.person, request.app.state.knowledge.knowledge(db),
                               date.today()).assessment
    behind = {name for risk in (*found.risks, *found.settled) for name in risk.to_clarify}
    if one.id not in behind and not one.clarified:
        raise Problem(409, "nothing_to_clarify")
    if body.date < one.date:
        raise Problem(422, "clarified_too_early", fields=["date"])
    if found.seen[one.id].act_soon and not body.confirmed:
        raise Problem(409, "doctor_must_know")
    records.write(db, access.person, "result", one.id, {"clarified": {
        "date": body.date.isoformat(), "note": body.note, "by": access.me.account.name}},
        access.me.account.name)
    db.commit()
    return {"ok": True}


@router.delete("/results/{result_id}/clarified")
def not_clarified(result_id: str, access: Editor, db: Db):
    one = records.get(db, access.person, "result", result_id)
    if not one.clarified:
        raise not_found()
    records.write(db, access.person, "result", one.id, {"clarified": None},
                  access.me.account.name)
    db.commit()
    return {"ok": True}


@router.put("/results/{result_id}/confirm")
def confirm_result(result_id: str, access: Editor, db: Db):
    """A person agrees with a value that counts because of an AI review."""
    review.confirm_saved(db, records.get(db, access.person, "result", result_id))
    db.commit()
    return {"ok": True}


@router.put("/findings/{finding_id}/confirm")
def confirm_finding(finding_id: str, access: Editor, db: Db):
    review.confirm_saved(db, records.get(db, access.person, "finding", finding_id))
    db.commit()
    return {"ok": True}


@router.delete("/results/{result_id}")
def delete_result(result_id: str, access: Editor, request: Request, db: Db):
    """Only for what was typed in. A value from a report can only be left unused."""
    row = records.get(db, access.person, "result", result_id)
    if row.report_id:
        raise Problem(409, "from_report")
    gone = review.copy_of(row, "result")
    records.write(db, access.person, "result", result_id, None, access.me.account.name)
    review.hand_over(db, access.person, request.app.state.knowledge.knowledge(db), [gone],
                     access.me.account.name)
    db.commit()
    return {"ok": True}


class RangeIn(BaseModel):
    range: Annotated[Short, StringConstraints(min_length=1, max_length=100)]
    unit: Annotated[Short, StringConstraints(max_length=40)] = ""
    note: Note = ""
    seen: dict | None = None  # see `check_seen`. None: there was no personal range


@router.put("/ranges/{marker_id}")
def set_range(marker_id: str, body: RangeIn, access: Editor, request: Request, db: Db):
    knowledge = request.app.state.knowledge.knowledge(db)
    marker = knowledge.markers.get(marker_id)
    if marker is None:
        raise Problem(422, "invalid", fields=["marker_id"])
    before = db.get(PersonalRange, (access.person.id, marker_id))
    check_seen(body, range_out(before) if before else None, "printed", "unit", "note")
    found = records.reading.expected(body.range, knowledge, body.unit or None)
    if found is None:
        raise Problem(422, "range_unreadable", fields=["range"])
    number = found.low is not None or found.high is not None
    unit = records.reading.unit_of(body.unit or found.rest, knowledge, marker) if number else None
    if number and marker.unit and unit is None:
        raise Problem(422, "unit_missing", fields=["unit"])
    records.write(db, access.person, "range", marker_id, {
        "low": found.low, "high": found.high, "unit": unit, "expected": list(found.words) or None,
        "highest_titer": found.titer, "printed": body.range, "note": body.note},
        access.me.account.name)
    db.commit()
    return {"ok": True}


@router.delete("/ranges/{marker_id}")
def remove_range(marker_id: str, access: Editor, db: Db):
    records.write(db, access.person, "range", marker_id, None, access.me.account.name)
    db.commit()
    return {"ok": True}


class FindingIn(BaseModel):
    date: Day
    title: Annotated[Short, StringConstraints(min_length=1)]
    quote: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000),
                     AfterValidator(records.clean)] = ""
    area: Annotated[str, Field(max_length=60)]
    follow_up: Literal["needed", "planned", "none"] = "none"
    due: date | None = None
    note: Note = ""


class FindingChange(FindingIn):
    seen: dict | None = None  # see `check_seen`


def finding_fields(knowledge, body: FindingIn) -> dict:
    if body.area not in knowledge.areas:
        raise Problem(422, "invalid", fields=["area"])
    if body.due and not body.date <= body.due <= date(body.date.year + 30, 12, 31):
        raise Problem(422, "due_wrong")
    return body.model_dump(exclude={"seen"}) | {
        "due": body.due if body.follow_up != "none" else None}


@router.post("/findings")
def add_finding(body: FindingIn, access: Editor, request: Request, db: Db):
    records.check_day(access.person, body.date)
    fields = finding_fields(request.app.state.knowledge.knowledge(db), body)
    row = records.write(db, access.person, "finding", None, fields, access.me.account.name)
    db.commit()
    return {"id": row.id}


@router.put("/findings/{finding_id}")
def change_finding(finding_id: str, body: FindingChange, access: Editor, request: Request,
                   db: Db):
    one = records.get(db, access.person, "finding", finding_id)
    check_seen(body, finding_out(one),
               "date", "title", "quote", "area", "follow_up", "due", "note")
    records.check_day(access.person, body.date)
    fields = finding_fields(request.app.state.knowledge.knowledge(db), body)
    was_ai = one.ai
    records.write(db, access.person, "finding", finding_id, fields | {"ai": None},
                  access.me.account.name)
    review.confirm_saved(db, one, was_ai)
    db.commit()
    return finding_out(one)


@router.delete("/findings/{finding_id}")
def delete_finding(finding_id: str, access: Editor, db: Db):
    one = records.get(db, access.person, "finding", finding_id)
    report = db.get(Report, one.report_id) if one.report_id else None
    records.write(db, access.person, "finding", finding_id, None, access.me.account.name)
    if report is not None and report.state == "review":
        # Else the next answer in this review, or its end, would save the finding again.
        review.leave_out_deleted(db, report)
    db.commit()
    return {"ok": True}


@router.get("/changes")
def list_changes(access: Viewer, db: Db):
    rows = db.scalars(select(Change).where(
        Change.person_id == access.person.id, Change.undone.is_(False))
        .order_by(Change.id.desc()).limit(CHANGES_SHOWN))
    return [{"id": one.id, "kind": one.kind, "item_id": one.item_id, "at": one.at, "by": one.by,
             "before": one.before, "after": one.after} for one in rows]


@router.post("/changes/{change_id}/undo")
def undo_change(change_id: int, access: Editor, request: Request, db: Db):
    change = db.get(Change, change_id)
    # Taking back a typed value is the same as deleting it.
    added = change is not None and change.before is None and change.kind == "result"
    row = db.get(Result, change.item_id) if added else None
    gone = [review.copy_of(row, "result")] if row is not None else []
    records.undo(db, access.person, change_id, access.me.account.name)
    if gone:
        review.hand_over(db, access.person, request.app.state.knowledge.knowledge(db), gone,
                         access.me.account.name)
    db.commit()
    return {"ok": True}


@router.get("/results.xlsx")
def export(access: Viewer, request: Request, db: Db, language: Literal["de", "en"] = "en"):
    from blutbild_buddy import excel

    knowledge = request.app.state.knowledge.knowledge(db)
    found = records.assessment(db, access.person, knowledge, date.today())
    content = excel.workbook(knowledge, found.printed, found.findings, found.assessment, language,
                             found.readings, found.glucose_readings, found.weight_readings,
                             found.medications, list(found.ranges.values()), {
                                 one.id: (one.lab, one.file_name) for one in db.scalars(
                                     select(Report).where(Report.person_id == access.person.id))})
    return Response(
        content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition":
                 f'attachment; filename="blutbild-{date.today().isoformat()}.xlsx"'})
