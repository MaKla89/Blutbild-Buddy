"""Home weight: manual readings, table import, charts and the BMI."""

from datetime import date

from fastapi import APIRouter, Request
from sqlalchemy.orm import Session

from blutbild_buddy import records, sheets, units, weight, weight_file
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.api import imports
from blutbild_buddy.api.fields import file_name
from blutbild_buddy.assess import ADULT
from blutbild_buddy.models import WeightFile, WeightReading, WeightSource
from blutbild_buddy.problems import Problem

router = APIRouter(prefix="/api/people/{person_id}/weight")
TABLES = imports.Tables(WeightReading, WeightFile, WeightSource)


def _understand(request: Request, db: Session, person, columns: str | None = None,
                first: str | None = None, unit: str = "") -> tuple[str, sheets.Found]:
    content = imports.value_table(request, db)
    found = weight_file.understand(
        content, date.today(), request.app.state.knowledge.knowledge(db),
        imports.roles(columns, weight_file.ROLES), None if first is None else first == "month",
        person.birth_date, unit or None)
    if found is None:
        raise Problem(422, "sheet_unknown")
    return content["kind"], found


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
def add_reading(body: imports.ValueIn, access: Editor, request: Request, db: Db):
    """Save one manually entered scale reading."""
    knowledge = request.app.state.knowledge.knowledge(db)
    marker = weight.marker(knowledge)
    if marker is None:
        raise Problem(422, "invalid", fields=["unit"])
    return _out(imports.add_value(db, access.person, knowledge, weight_file.KIND, TABLES, marker,
                                  body))


@router.post("/preview")
def preview(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
            first: imports.First = None, unit: imports.Unit = "",
            removed: imports.Again = "skip"):
    """Show what an import would contain. Saves nothing."""
    kind, found = _understand(request, db, access.person, columns, first, unit)
    return imports.preview_values(db, access.person, TABLES, kind, found, removed)


@router.post("/columns")
def ask_model(access: Editor, request: Request, db: Db):
    return imports.ask_model(request, db, access, "weight", _understand)


@router.post("/import")
def import_file(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
                first: imports.First = None, unit: imports.Unit = "", name: imports.Name = "",
                removed: imports.Again = "skip"):
    _kind, found = _understand(request, db, access.person, columns, first, unit)
    return imports.save_values(db, access, TABLES, found, file_name(name, "weight"), removed)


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
    return imports.remove_file(db, access.person, TABLES, file_id)


@router.delete("/{reading_id}")
def remove_reading(reading_id: int, access: Editor, db: Db):
    return imports.remove_reading(db, access.person, TABLES, reading_id)
