"""Blood pressure and pulse from home: import, averages and single readings."""

from dataclasses import asdict
from datetime import date

from fastapi import APIRouter, Request
from sqlalchemy import delete, exists, func, insert, select, update
from sqlalchemy.orm import Session

from blutbild_buddy import llm_columns, pressure, pressure_file, records, settings, sheets, tasks
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.api import imports
from blutbild_buddy.api.fields import file_name
from blutbild_buddy.models import BloodPressure, Person, ReadingFile, ReadingSource
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/people/{person_id}/readings")

def _understand(request: Request, db: Session, person: Person, columns: str | None,
                first: str | None) -> tuple[str, sheets.Found]:
    content = imports.content(request, db)
    found = pressure_file.understand(
        content, date.today(), imports.roles(columns, pressure_file.ROLES),
        None if first is None else first == "month", person.birth_date)
    if found is None:
        raise Problem(422, "sheet_unknown")
    return content["kind"], found


def _saved(db: Session, person: Person) -> list[BloodPressure]:
    """Also what somebody deleted."""
    return list(db.scalars(select(BloodPressure).where(BloodPressure.person_id == person.id)
                           .order_by(BloodPressure.day, BloodPressure.id)))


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


@router.post("/preview")
def preview(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
            first: imports.First = None, shifted: imports.Again = "skip",
            removed: imports.Again = "skip"):
    """What would be imported. Saves nothing."""
    kind, found = _understand(request, db, access.person, columns, first)
    compared = _compare(_saved(db, access.person), found, shifted)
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
    """The language model works out what an unknown table contains."""
    if not settings.load_model(db).ready:
        raise Problem(409, "not_configured")
    _kind, found = _understand(request, db, access.person, None, None)
    task = tasks.add(db, "columns", access.me.account.id, access.person.id,
                     payload={"rows": llm_columns.sample(found), "kind": "pressure"},
                     priority=tasks.SOON)
    db.commit()
    request.app.state.worker.wake()
    return {"task": task.id}


@router.post("")
def import_file(access: Editor, request: Request, db: Db, columns: imports.Columns = None,
                first: imports.First = None, name: imports.Name = "",
                shifted: imports.Again = "skip", removed: imports.Again = "skip"):
    _kind, found = _understand(request, db, access.person, columns, first)
    saved = _saved(db, access.person)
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
    # belong to their first file. Whichever of the files is removed, they stay.
    same = compared.known + (compared.shifted if shifted == "skip" else [])
    if same:
        db.execute(insert(ReadingSource), [
            {"reading_id": one, "file_id": file.id} for one in {row.id for _one, row in same}])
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
    """With everything that came from it, but not what another file holds as well."""
    file = db.get(ReadingFile, file_id)
    if file is None or file.person_id != access.person.id:
        raise not_found()
    one, source = BloodPressure, ReadingSource
    db.execute(update(one).where(one.file_id == file.id, exists().where(
        source.reading_id == one.id)).values(file_id=select(func.min(source.file_id)).where(
            source.reading_id == one.id).scalar_subquery()),
        execution_options={"synchronize_session": False})
    db.execute(delete(source).where(exists().where(
        one.id == source.reading_id, one.file_id == source.file_id)),
        execution_options={"synchronize_session": False})
    db.delete(file)
    db.commit()
    return {"ok": True}


@router.delete("/{reading_id}")
def remove_reading(reading_id: int, access: Editor, db: Db):
    """It does not count any more. The next import of the same readings leaves it out."""
    row = db.get(BloodPressure, reading_id)
    if row is None or row.person_id != access.person.id or row.removed:
        raise not_found()
    row.removed, row.note = True, ""
    db.commit()
    return {"ok": True}
