"""Blood pressure and pulse from home: import, averages and single readings."""

from dataclasses import asdict
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from blutbild_buddy import pressure, pressure_file, records, sheets
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.api import imports
from blutbild_buddy.api.fields import Day, Note, Time, file_name
from blutbild_buddy.models import BloodPressure, Person, ReadingFile, ReadingSource
from blutbild_buddy.problems import Problem

router = APIRouter(prefix="/api/people/{person_id}/readings")
TABLES = imports.Tables(BloodPressure, ReadingFile, ReadingSource)


def _understand(request: Request, db: Session, person: Person, columns: str | None = None,
                first: str | None = None) -> tuple[str, sheets.Found]:
    content = imports.content(request, db)
    found = pressure_file.understand(
        content, date.today(), imports.roles(columns, pressure_file.ROLES),
        None if first is None else first == "month", person.birth_date)
    if found is None:
        raise Problem(422, "sheet_unknown")
    return content["kind"], found


def _compare(saved: list[BloodPressure], found, shifted: str) -> pressure_file.Compared:
    compared = pressure_file.compare(found.readings, saved)
    if shifted == "keep":
        moved = {id(one) for one, _other in compared.shifted}
        fresh = {id(one) for one in compared.fresh} | moved
        compared.fresh = [one for one in found.readings if id(one) in fresh]
    return compared


def _gone(compared: pressure_file.Compared) -> dict[int, tuple]:
    """What this file holds and somebody deleted before."""
    return {row.id: (one, row) for one, row in compared.known if row.removed}


class ReadingIn(BaseModel):
    """One reading that a person types in. Without a time, `part` can say when it was."""

    day: Day
    time: Time | None = None
    part: Literal["", "morning", "evening"] = ""
    systolic: int
    diastolic: int
    pulse: int | None = None
    irregular: bool = False
    note: Annotated[Note, StringConstraints(max_length=200)] = ""


@router.post("/one")
def add_reading(body: ReadingIn, access: Editor, db: Db):
    """Save one manually entered reading."""
    records.check_day(access.person, body.day)
    if not pressure_file.possible(body.systolic, body.diastolic, body.pulse):
        raise Problem(422, "odd", fields=["systolic"])
    values = body.model_dump() | {"part": "" if body.time else body.part}
    one = BloodPressure
    # Without a time, two equal readings of one day can both be real.
    same = body.time and db.scalar(select(one).where(
        one.person_id == access.person.id, one.day == body.day, one.time == body.time,
        one.systolic == body.systolic, one.diastolic == body.diastolic,
        one.pulse.is_not_distinct_from(body.pulse)))
    if same and not same.removed:
        raise Problem(409, "reading_known")
    if same:  # it was deleted before, and a person wants it back
        row = same
        row.removed, row.irregular, row.note = False, body.irregular, body.note
    else:
        row = one(person_id=access.person.id, **values)
        db.add(row)
    db.commit()
    return {"id": row.id}


@router.post("/preview")
def preview(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
            first: imports.First = None, shifted: imports.Again = "skip",
            removed: imports.Again = "skip"):
    """What would be imported. Saves nothing."""
    kind, found = _understand(request, db, access.person, columns, first)
    compared = _compare(imports.saved(db, access.person, BloodPressure), found, shifted)
    gone = len(_gone(compared))
    return imports.seen(kind, found) | {
        "new": len(compared.fresh) + (gone if removed == "keep" else 0),
        "removed": gone,
        "shifted": {"count": len(compared.shifted), "hours": compared.hours}
        if compared.shifted else None,
        "examples": [asdict(one) for one in found.readings[:5]],
        "average": pressure.average(found.readings) if found.readings else None,
    }


@router.post("/columns")
def ask_model(access: Editor, request: Request, db: Db):
    return imports.ask_model(request, db, access, "pressure", _understand)


@router.post("")
def import_file(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
                first: imports.First = None, name: imports.Name = "",
                shifted: imports.Again = "skip", removed: imports.Again = "skip"):
    _kind, found = _understand(request, db, access.person, columns, first)
    saved = imports.saved(db, access.person, BloodPressure)
    compared = _compare(saved, found, shifted)
    fresh = compared.fresh
    back = _gone(compared) if removed == "keep" else {}
    imports.check(db, access.person, BloodPressure, found, len(fresh), len(back))
    file = ReadingFile(person_id=access.person.id, name=file_name(name, "readings"),
                       created_by=access.me.account.name)
    db.add(file)
    db.flush()
    for one, row in back.values():
        row.removed, row.note = False, records.clean(one.note)
    if fresh:
        db.execute(insert(BloodPressure), [
            asdict(one) | {"note": records.clean(one.note), "person_id": access.person.id,
                           "file_id": file.id} for one in fresh])
    # The other readings stand in this file as well, also those that came back. They still
    # belong to their first file. Whichever of the files is removed, they stay. What a person
    # typed in belongs to no file.
    same = compared.known + (compared.shifted if shifted == "skip" else [])
    if any(row.file_id is not None for _one, row in same):
        db.execute(insert(ReadingSource), [
            {"reading_id": one, "file_id": file.id}
            for one in {row.id for _one, row in same if row.file_id is not None}])
    pressure_file.complete(compared, saved, shifted == "skip")
    db.commit()
    added = len(fresh) + len(back)
    return {"id": file.id, "added": added, "known": len(found.readings) - added}


@router.get("")
def summary(access: Viewer, request: Request, db: Db):
    knowledge = request.app.state.knowledge.knowledge(db)
    rows = records.readings(db, access.person)
    limits = pressure.limits(knowledge, records.profile(access.person),
                             records.load(db, access.person)[2], date.today())
    blocks = pressure.averages(rows, pressure.units(knowledge))
    return {
        "count": len(rows), "irregular": sum(one.irregular for one in rows),
        "limits": {name: {"low": used.low, "high": used.high, "source": used.source}
                   for name, used in limits.items()},
        "periods": [pressure.period_out(one) for one in pressure.periods(rows, limits)],
        "blocks": dict(zip(("high", "all"), pressure.above(blocks, limits), strict=True)),
        "charts": pressure.charts(rows),
        "simple": pressure.simple(rows),
        "files": imports.files(db, access.person, BloodPressure, ReadingFile),
    }


@router.get("/list")
def list_readings(access: Viewer, db: Db, skip: imports.Skip = 0):
    """Newest first."""
    rows, more = imports.newest(db, access.person, BloodPressure, skip, BloodPressure.part)
    return {"more": more, "readings": [
        {"id": row.id, "day": row.day, "time": row.time, "part": row.part,
         "systolic": row.systolic, "diastolic": row.diastolic, "pulse": row.pulse,
         "irregular": row.irregular, "note": row.note} for row in rows]}


@router.delete("/files/{file_id}")
def remove_file(file_id: str, access: Editor, db: Db):
    return imports.remove_file(db, access.person, TABLES, file_id)


@router.delete("/{reading_id}")
def remove_reading(reading_id: int, access: Editor, db: Db):
    return imports.remove_reading(db, access.person, TABLES, reading_id)
