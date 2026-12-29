"""Home blood glucose: manual readings, table import and averages."""

from dataclasses import asdict
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import delete, exists, func, insert, select, update
from sqlalchemy.orm import Session

from blutbild_buddy import (
    glucose,
    glucose_file,
    glucose_lab,
    llm_columns,
    records,
    settings,
    sheets,
    tasks,
    units,
)
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.api import imports
from blutbild_buddy.api.fields import Day, Note, Short, Time, file_name
from blutbild_buddy.models import GlucoseFile, GlucoseReading, GlucoseSource
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/people/{person_id}/glucose")
Unit = Annotated[str, Query(max_length=40)]
Context = Annotated[Literal["fasting", "before_meal", "after_meal", "bedtime", "random"], Query()]


class ReadingIn(BaseModel):
    day: Day
    time: Time | None = None
    context: Literal["fasting", "before_meal", "after_meal", "bedtime", "random"]
    value: Annotated[Short, StringConstraints(min_length=1)]
    unit: Annotated[Short, StringConstraints(max_length=40)] = ""
    note: Annotated[Note, StringConstraints(max_length=200)] = ""


def _understand(request: Request, db: Session, person, columns: str | None,
                first: str | None, context: str, unit: str) -> tuple[str, sheets.Found]:
    content = imports.content(request, db)
    if content["kind"] not in ("csv", "xlsx", "copied"):
        raise Problem(422, "sheet_unknown")
    knowledge = request.app.state.knowledge.knowledge(db)
    found = glucose_file.understand(
        content, date.today(), imports.roles(columns, glucose_file.ROLES),
        None if first is None else first == "month",
        person.birth_date, knowledge, context, unit or None)
    if found is None:
        raise Problem(422, "sheet_unknown")
    return content["kind"], found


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
def preview(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
            first: imports.First = None, context: Context = "random", unit: Unit = "",
            removed: imports.Again = "skip"):
    """Show what an import would contain. Saves nothing."""
    kind, found = _understand(request, db, access.person, columns, first, context, unit)
    fresh, _known, gone = glucose_file.compare(found.readings, _saved(db, access.person))
    return imports.seen(kind, found) | {
        "new": len(fresh) + (len(gone) if removed == "keep" else 0), "removed": len(gone),
        "examples": [asdict(one) for one in found.readings[:5]],
    }


@router.post("/columns")
def ask_model(access: Editor, request: Request, db: Db):
    """The language model works out what an unknown table contains."""
    if not settings.load_model(db).ready:
        raise Problem(409, "not_configured")
    _kind, found = _understand(request, db, access.person, None, None, "random", "")
    task = tasks.add(db, "columns", access.me.account.id, access.person.id,
                     payload={"rows": llm_columns.sample(found), "kind": "glucose"},
                     priority=tasks.SOON)
    db.commit()
    request.app.state.worker.wake()
    return {"task": task.id}


@router.post("/import")
def import_file(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
                first: imports.First = None, context: Context = "random", unit: Unit = "",
                name: imports.Name = "", removed: imports.Again = "skip"):
    _kind, found = _understand(request, db, access.person, columns, first, context, unit)
    saved = _saved(db, access.person)
    fresh, known, _gone = glucose_file.compare(found.readings, saved)
    back = [(one, row) for one, row in known if row.removed] if removed == "keep" else []
    imports.check(db, access.person, GlucoseReading, found, len(fresh), len(back))
    file = GlucoseFile(person_id=access.person.id, name=file_name(name, "glucose"),
                       created_by=access.me.account.name)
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
    results, _findings, ranges = records.load(db, access.person)
    profile = records.profile(access.person)
    chosen = access.me.account.units or {}
    courses = glucose.courses(rows, knowledge, profile, ranges, date.today(), chosen)
    glucose_lab.beside(courses, results, knowledge)
    return {
        "count": len(rows),
        "averages": [units.show(knowledge, chosen, one.marker_id, _average_out(one))
                     for one in glucose.averages(rows, knowledge, date.today())],
        "courses": courses,
        "hba1c": glucose_lab.hba1c(rows, results, knowledge, profile,
                                   units.glucose_unit(knowledge, chosen, rows, results)),
        "files": imports.files(db, access.person, GlucoseReading, GlucoseFile),
    }


@router.get("/list")
def list_readings(access: Viewer, request: Request, db: Db, skip: imports.Skip = 0):
    """Newest first."""
    rows, more = imports.newest(db, access.person, GlucoseReading, skip)
    knowledge, chosen = request.app.state.knowledge.knowledge(db), access.me.account.units or {}
    return {"more": more, "readings": [units.show(
        knowledge, chosen, glucose.marker_id(row.context), _out(row)) for row in rows]}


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
