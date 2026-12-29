"""Home weight: manual readings, table import, charts and the BMI."""

from dataclasses import asdict
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import delete, exists, func, insert, select, update
from sqlalchemy.orm import Session

from blutbild_buddy import llm_columns, records, settings, tasks, units, weight, weight_file
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.api import imports
from blutbild_buddy.api.fields import Day, Note, Short, Time, file_name
from blutbild_buddy.assess import ADULT
from blutbild_buddy.models import WeightFile, WeightReading, WeightSource
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/people/{person_id}/weight")
Unit = Annotated[str, Query(max_length=40)]


class ReadingIn(BaseModel):
    day: Day
    time: Time | None = None
    value: Annotated[Short, StringConstraints(min_length=1)]
    unit: Annotated[Short, StringConstraints(max_length=40)] = ""
    note: Annotated[Note, StringConstraints(max_length=200)] = ""


def _understand(request: Request, db: Session, person, columns: str | None,
                first: str | None, unit: str) -> tuple[str, object]:
    content = imports.content(request, db)
    if content["kind"] not in ("csv", "xlsx", "copied"):
        raise Problem(422, "sheet_unknown")
    knowledge = request.app.state.knowledge.knowledge(db)
    found = weight_file.understand(
        content, date.today(), imports.roles(columns, weight_file.ROLES),
        None if first is None else first == "month", person.birth_date, knowledge, unit or None)
    if found is None:
        raise Problem(422, "sheet_unknown")
    return content["kind"], found


def _saved(db: Session, person) -> list[WeightReading]:
    """Also readings somebody deleted, so an import does not resurrect them."""
    return list(db.scalars(select(WeightReading).where(
        WeightReading.person_id == person.id).order_by(WeightReading.day, WeightReading.id)))


def _out(row: WeightReading) -> dict:
    return {"id": row.id, "day": row.day, "time": row.time, "value": row.value,
            "unit": row.unit, "note": row.note, "file_id": row.file_id}


def _bmi_out(request: Request, db: Session, person, rows: list[weight.Reading]) -> dict | None:
    knowledge = request.app.state.knowledge.knowledge(db)
    current = weight.current_kg(knowledge, person, rows)
    if current is None or not person.height_cm:
        return None
    kg, from_series = current
    value = round(kg / (person.height_cm / 100) ** 2, 1)
    age = records.profile(person).age(date.today())
    return {"value": value, "category": weight.bmi_category(knowledge, value, age),
            "adult": age is None or age >= ADULT,
            "day": rows[-1].day if from_series else None, "fallback": not from_series}


@router.post("")
def add_reading(body: ReadingIn, access: Editor, request: Request, db: Db):
    """Save one manually entered scale reading."""
    records.check_day(access.person, body.day)
    knowledge = request.app.state.knowledge.knowledge(db)
    known = weight.marker(knowledge)
    if known is None:
        raise Problem(422, "invalid", fields=["unit"])
    parsed = records.reading.value(body.value, knowledge, body.unit or None)
    if parsed.kind != "number" or parsed.value is None or parsed.sign:
        raise Problem(422, "value_unreadable", fields=["value"])
    unit_text = body.unit or parsed.rest
    unit = records.reading.unit_of(unit_text, knowledge, known)
    if unit is None or unit not in known.units:
        raise Problem(422, "unit_missing", fields=["unit"])
    if body.unit and parsed.rest and records.reading.unit_of(
            parsed.rest, knowledge, known) not in (None, unit):
        raise Problem(422, "invalid", fields=["unit"])
    # A broad data-check limit, not a medical reference range.
    in_kg = knowledge.convert(known, parsed.value, unit, "kg")
    if in_kg is None or not weight.MIN_KG <= in_kg <= weight.MAX_KG:
        raise Problem(422, "odd", fields=["value"])
    row = WeightReading(person_id=access.person.id, file_id=None, day=body.day, time=body.time,
                        value=parsed.value, unit=unit, note=body.note)
    db.add(row)
    db.commit()
    return _out(row)


@router.post("/preview")
def preview(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
            first: imports.First = None, unit: Unit = "", removed: imports.Again = "skip"):
    """Show what an import would contain. Saves nothing."""
    kind, found = _understand(request, db, access.person, columns, first, unit)
    fresh, _known, gone = weight_file.compare(found.readings, _saved(db, access.person))
    return imports.seen(kind, found) | {
        "new": len(fresh) + (len(gone) if removed == "keep" else 0), "removed": len(gone),
        "examples": [asdict(one) for one in found.readings[:5]],
    }


@router.post("/columns")
def ask_model(access: Editor, request: Request, db: Db):
    """The language model works out what an unknown table contains."""
    if not settings.load_model(db).ready:
        raise Problem(409, "not_configured")
    _kind, found = _understand(request, db, access.person, None, None, "")
    task = tasks.add(db, "columns", access.me.account.id, access.person.id,
                     payload={"rows": llm_columns.sample(found), "kind": "weight"},
                     priority=tasks.SOON)
    db.commit()
    request.app.state.worker.wake()
    return {"task": task.id}


@router.post("/import")
def import_file(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
                first: imports.First = None, unit: Unit = "", name: imports.Name = "",
                removed: imports.Again = "skip"):
    _kind, found = _understand(request, db, access.person, columns, first, unit)
    saved = _saved(db, access.person)
    fresh, known, _gone = weight_file.compare(found.readings, saved)
    back = [(one, row) for one, row in known if row.removed] if removed == "keep" else []
    imports.check(db, access.person, WeightReading, found, len(fresh), len(back))
    file = WeightFile(person_id=access.person.id, name=file_name(name, "weight"),
                      created_by=access.me.account.name)
    db.add(file)
    db.flush()
    # A deleted reading only comes back if a person asks for it in the preview.
    for one, row in back:
        row.removed, row.note = False, records.clean(one.note)
    for one in fresh:
        db.add(WeightReading(person_id=access.person.id, file_id=file.id, day=one.day,
                             time=one.time, value=one.value, unit=one.unit,
                             note=records.clean(one.note)))
    # Keep the other files as sources too. Whichever file is removed, a shared
    # reading stays until its last file is removed.
    sources = [
        {"reading_id": row.id, "file_id": file.id}
        for _one, row in known if row.file_id is not None and row.file_id != file.id
    ]
    if sources:
        db.execute(insert(WeightSource), sources)
    db.commit()
    added = len(fresh) + len(back)
    return {"id": file.id, "added": added, "known": len(found.readings) - added}


@router.get("")
def summary(access: Viewer, request: Request, db: Db):
    knowledge, chosen = request.app.state.knowledge.knowledge(db), access.me.account.units or {}
    rows = weight.readings(db, access.person)
    # The unit that this account prefers, or else the one of the newest reading.
    unit = chosen.get(weight.MARKER) or weight.display_unit(rows)
    course = weight.course(rows, knowledge, unit)
    newest = rows[-1] if rows else None
    return {
        "count": len(rows),
        "unit": unit,
        "newest": units.show(knowledge, chosen, weight.MARKER, {
            "day": newest.day, "time": newest.time, "value": newest.value,
            "unit": newest.unit}) if newest else None,
        # The undated value of the profile is a fallback until the first entry exists.
        "fallback_kg": access.person.weight_kg if not rows else None,
        "bmi": _bmi_out(request, db, access.person, rows),
        "charts": weight.charts_of(course),
        "simple": weight.simple_of(course),
        "files": imports.files(db, access.person, WeightReading, WeightFile),
    }


@router.get("/list")
def list_readings(access: Viewer, request: Request, db: Db, skip: imports.Skip = 0):
    """Newest first."""
    rows, more = imports.newest(db, access.person, WeightReading, skip)
    knowledge, chosen = request.app.state.knowledge.knowledge(db), access.me.account.units or {}
    return {"more": more, "readings": [
        units.show(knowledge, chosen, weight.MARKER, _out(row)) for row in rows]}


@router.delete("/files/{file_id}")
def remove_file(file_id: str, access: Editor, db: Db):
    file = db.get(WeightFile, file_id)
    if file is None or file.person_id != access.person.id:
        raise not_found()
    one, source = WeightReading, WeightSource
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
    row = db.get(WeightReading, reading_id)
    if row is None or row.person_id != access.person.id or row.removed:
        raise not_found()
    row.removed, row.note = True, ""
    db.commit()
    return {"ok": True}
