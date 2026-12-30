"""Home blood glucose: manual readings, table import and averages."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from blutbild_buddy import glucose, glucose_file, glucose_lab, records, sheets, units
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.api import imports
from blutbild_buddy.api.fields import file_name
from blutbild_buddy.models import GlucoseFile, GlucoseReading, GlucoseSource
from blutbild_buddy.problems import Problem

router = APIRouter(prefix="/api/people/{person_id}/glucose")
TABLES = imports.Tables(GlucoseReading, GlucoseFile, GlucoseSource)
Context = Literal["fasting", "before_meal", "after_meal", "bedtime", "random"]


class ReadingIn(imports.ValueIn):
    context: Context


def _understand(request: Request, db: Session, person, columns: str | None = None,
                first: str | None = None, context: str = "random",
                unit: str = "") -> tuple[str, sheets.Found]:
    content = imports.value_table(request, db)
    found = glucose_file.understand(
        content, date.today(), request.app.state.knowledge.knowledge(db),
        imports.roles(columns, glucose_file.ROLES), None if first is None else first == "month",
        person.birth_date, unit or None, context)
    if found is None:
        raise Problem(422, "sheet_unknown")
    return content["kind"], found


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
    knowledge = request.app.state.knowledge.knowledge(db)
    marker = knowledge.markers.get(glucose.marker_id(body.context))
    if marker is None:
        raise Problem(422, "invalid", fields=["context"])
    return _out(imports.add_value(db, access.person, knowledge, glucose_file.KIND, TABLES, marker,
                                  body, context=body.context))


@router.post("/preview")
def preview(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
            first: imports.First = None, context: Annotated[Context, Query()] = "random",
            unit: imports.Unit = "", removed: imports.Again = "skip"):
    """Show what an import would contain. Saves nothing."""
    kind, found = _understand(request, db, access.person, columns, first, context, unit)
    return imports.preview_values(db, access.person, TABLES, kind, found, removed)


@router.post("/columns")
def ask_model(access: Editor, request: Request, db: Db):
    return imports.ask_model(request, db, access, "glucose", _understand)


@router.post("/import")
def import_file(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
                first: imports.First = None, context: Annotated[Context, Query()] = "random",
                unit: imports.Unit = "", name: imports.Name = "", removed: imports.Again = "skip"):
    _kind, found = _understand(request, db, access.person, columns, first, context, unit)
    return imports.save_values(db, access, TABLES, found, file_name(name, "glucose"), removed)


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
    return imports.remove_file(db, access.person, TABLES, file_id)


@router.delete("/{reading_id}")
def remove_reading(reading_id: int, access: Editor, db: Db):
    return imports.remove_reading(db, access.person, TABLES, reading_id)
