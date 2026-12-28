"""Home blood glucose: manual readings, table import and averages."""

import re
from dataclasses import asdict
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import AfterValidator, BaseModel, StringConstraints
from sqlalchemy import delete, exists, func, insert, select, update
from sqlalchemy.orm import Session

from blutbild_buddy import glucose, glucose_file, records, sheets
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.models import GlucoseFile, GlucoseReading, GlucoseSource
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/people/{person_id}/glucose")
SHOWN = 100
PROBLEMS_SHOWN = 30
MOST = 200_000


def past(value: date) -> date:
    if not date(1900, 1, 1) <= value <= date.today():
        raise ValueError("not a possible day")
    return value


Day = Annotated[date, AfterValidator(past)]
Time = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200),
                  AfterValidator(records.clean)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200),
                 AfterValidator(records.clean)]
Columns = Annotated[str | None, Query(max_length=800), StringConstraints(pattern=r"^[a-z_,]*$")]
First = Annotated[Literal["day", "month"] | None, Query()]
Context = Annotated[Literal["fasting", "before_meal", "after_meal", "bedtime", "random"], Query()]
# Readings that somebody deleted here before
Removed = Annotated[Literal["skip", "keep"], Query()]


class ReadingIn(BaseModel):
    day: Day
    time: Time | None = None
    context: Literal["fasting", "before_meal", "after_meal", "bedtime", "random"]
    value: Annotated[Short, StringConstraints(min_length=1)]
    unit: Annotated[Short, StringConstraints(max_length=40)] = ""
    note: Note = ""


def _roles(columns: str | None) -> list[str] | None:
    if columns is None:
        return None
    roles = columns.split(",")
    if set(roles) - set(glucose_file.ROLES):
        raise Problem(422, "invalid", fields=["columns"])
    return roles


def _understand(request: Request, db: Session, person, columns: str | None,
                first: str | None, context: str, unit: str):
    db.commit()  # nothing was changed while a large file is read
    try:
        content = sheets.read_apart(request.state.upload)
    except sheets.SheetProblem as error:
        raise Problem(422, error.code) from error
    if content["kind"] not in ("csv", "xlsx"):
        raise Problem(422, "sheet_unknown")
    knowledge = request.app.state.knowledge.knowledge(db)
    found = glucose_file.understand(
        content, date.today(), _roles(columns), None if first is None else first == "month",
        person.birth_date, knowledge, context, unit or None)
    if found is None:
        raise Problem(422, "sheet_unknown")
    return content, found


def _saved(db: Session, person) -> list[GlucoseReading]:
    """Also readings somebody deleted, so an import does not resurrect them."""
    return list(db.scalars(select(GlucoseReading).where(
        GlucoseReading.person_id == person.id).order_by(GlucoseReading.day, GlucoseReading.id)))


def _out(row: GlucoseReading) -> dict:
    return {"id": row.id, "day": row.day, "time": row.time, "context": row.context,
            "value": row.value, "unit": row.unit, "note": row.note,
            "file_id": row.file_id}


def _average_out(one) -> dict:
    return {"id": one.id, "marker_id": one.marker_id, "date": one.date, "value": one.value,
            "unit": one.unit, "first": one.first, "days": one.days, "readings": one.readings,
            "period": one.average_period}


@router.post("")
def add_reading(body: ReadingIn, access: Editor, request: Request, db: Db):
    """Save one manually entered meter reading."""
    records.check_day(access.person, body.day)
    knowledge = request.app.state.knowledge.knowledge(db)
    marker = knowledge.markers.get(glucose.marker_id(body.context))
    if marker is None:
        raise Problem(422, "invalid", fields=["context"])
    parsed = records.reading.value(body.value, knowledge, body.unit or None)
    if parsed.kind != "number" or parsed.value is None or parsed.sign:
        raise Problem(422, "value_unreadable", fields=["value"])
    unit_text = body.unit or parsed.rest
    unit = records.reading.unit_of(unit_text, knowledge, marker)
    if unit is None or unit not in marker.units:
        raise Problem(422, "unit_missing", fields=["unit"])
    if body.unit and parsed.rest and records.reading.unit_of(
            parsed.rest, knowledge, marker) not in (None, unit):
        raise Problem(422, "invalid", fields=["unit"])
    # A broad data-check limit, not a medical reference range.
    in_mg_dl = knowledge.convert(marker, parsed.value, unit, "mg/dl")
    if in_mg_dl is None or not 0 < in_mg_dl <= 2000:
        raise Problem(422, "odd", fields=["value"])
    row = GlucoseReading(person_id=access.person.id, file_id=None, day=body.day, time=body.time,
                         context=body.context, value=parsed.value, unit=unit, note=body.note)
    db.add(row)
    db.commit()
    return _out(row)


@router.post("/preview")
def preview(access: Editor, request: Request, db: Db, columns: Columns = None,
            first: First = None, context: Context = "random",
            unit: Annotated[str, Query(max_length=40)] = "", removed: Removed = "skip"):
    """Show what an import would contain. Saves nothing."""
    content, found = _understand(request, db, access.person, columns, first, context, unit)
    fresh, _known, gone = glucose_file.compare(found.readings, _saved(db, access.person))
    head = found.layout.header
    return {
        "kind": content["kind"], "columns": found.layout.roles,
        "certain": found.layout.certain, "usable": found.layout.usable, "order": found.order,
        "headings": found.rows[head] if head >= 0 else [],
        "rows": found.rows[head + 1:head + 5],
        "readings": len(found.readings), 
        "new": len(fresh) + (len(gone) if removed == "keep" else 0), "removed": len(gone),
        "first": found.readings[0].day if found.readings else None,
        "last": found.readings[-1].day if found.readings else None,
        "examples": [asdict(one) for one in found.readings[:5]],
        "problems": found.problems[:PROBLEMS_SHOWN], "problem_count": len(found.problems),
        "skipped": found.skipped[:20],
    }


@router.post("/import")
def import_file(access: Editor, request: Request, db: Db, columns: Columns = None,
                first: First = None, context: Context = "random",
                unit: Annotated[str, Query(max_length=40)] = "",
                name: Annotated[str, Query(max_length=400)] = "", removed: Removed = "skip"):
    _content, found = _understand(request, db, access.person, columns, first, context, unit)
    saved = _saved(db, access.person)
    fresh, known, _gone = glucose_file.compare(found.readings, saved)
    back = [(one, row) for one, row in known if row.removed] if removed == "keep" else []
    if not found.readings:
        raise Problem(422, "sheet_nothing")
    if not fresh and not back:
        raise Problem(409, "readings_known")
    count = db.scalar(select(func.count()).select_from(GlucoseReading).where(
        GlucoseReading.person_id == access.person.id))
    if count + len(fresh) > MOST:
        raise Problem(409, "sheet_too_long")
    clean = records.clean(re.split(r"[/\\]", name)[-1])[:200] or "glucose"
    file = GlucoseFile(person_id=access.person.id, name=clean, created_by=access.me.account.name)
    db.add(file)
    db.flush()
    # A deleted reading only comes back if a person asks for it in the preview.
    for one, row in back:
        row.removed, row.note = False, records.clean(one.note)
    for one in fresh:
        db.add(GlucoseReading(person_id=access.person.id, file_id=file.id, day=one.day,
                              time=one.time, context=one.context, value=one.value,
                              unit=one.unit, note=records.clean(one.note)))
    # Keep the other files as sources too. Whichever file is removed, a shared
    # reading stays until its last file is removed.
    sources = [
        {"reading_id": row.id, "file_id": file.id}
        for _one, row in known if row.file_id is not None and row.file_id != file.id
    ]
    if sources:
        db.execute(insert(GlucoseSource), sources)
    db.commit()
    added = len(fresh) + len(back)
    return {"id": file.id, "added": added, "known": len(found.readings) - added}


@router.get("")
def summary(access: Viewer, request: Request, db: Db):
    knowledge = request.app.state.knowledge.knowledge(db)
    rows = glucose.readings(db, access.person)
    one = GlucoseReading
    counts = {file: found for file, *found in db.execute(
        select(one.file_id, func.count(), func.min(one.day), func.max(one.day))
        .where(one.person_id == access.person.id, one.removed.is_(False),
               one.file_id.is_not(None)).group_by(one.file_id))}
    files = db.scalars(select(GlucoseFile).where(GlucoseFile.person_id == access.person.id)
                       .order_by(GlucoseFile.created_at.desc(), GlucoseFile.id))
    return {
        "count": len(rows),
        "averages": [_average_out(one) for one in glucose.averages(rows, knowledge, date.today())],
        "courses": glucose.courses(rows, knowledge, records.profile(access.person),
                                   records.load(db, access.person)[2], date.today()),
        "files": [{"id": file.id, "name": file.name, "at": file.created_at, "by": file.created_by,
                   "readings": counts.get(file.id, [0])[0],
                   "first": counts.get(file.id, [0, None, None])[1],
                   "last": counts.get(file.id, [0, None, None])[2]} for file in files],
    }


@router.get("/list")
def list_readings(access: Viewer, db: Db, skip: Annotated[int, Query(ge=0, le=MOST)] = 0):
    one = GlucoseReading
    rows = list(db.scalars(select(one).where(
        one.person_id == access.person.id, one.removed.is_(False)).order_by(
        one.day.desc(), one.time.is_(None), one.time.desc(), one.id.desc())
        .offset(skip).limit(SHOWN + 1)))
    return {"more": len(rows) > SHOWN, "readings": [_out(row) for row in rows[:SHOWN]]}


@router.delete("/files/{file_id}")
def remove_file(file_id: str, access: Editor, db: Db):
    file = db.get(GlucoseFile, file_id)
    if file is None or file.person_id != access.person.id:
        raise not_found()
    one, source = GlucoseReading, GlucoseSource
    other = select(func.min(source.file_id)).where(
        source.reading_id == one.id, source.file_id != file.id).scalar_subquery()
    db.execute(update(one).where(one.file_id == file.id, exists().where(
        source.reading_id == one.id, source.file_id != file.id)).values(file_id=other),
        execution_options={"synchronize_session": False})
    db.execute(delete(source).where(source.file_id == file.id),
               execution_options={"synchronize_session": False})
    db.delete(file)
    db.commit()
    return {"ok": True}


@router.delete("/{reading_id}")
def remove_reading(reading_id: int, access: Editor, db: Db):
    row = db.get(GlucoseReading, reading_id)
    if row is None or row.person_id != access.person.id or row.removed:
        raise not_found()
    row.removed, row.note = True, ""
    db.commit()
    return {"ok": True}
