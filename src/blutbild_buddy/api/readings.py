"""Blood pressure and pulse from home: import, averages and single readings."""

import re
from dataclasses import asdict
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import StringConstraints
from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from blutbild_buddy import pressure, pressure_file, records, settings, sheets, tasks
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.models import BloodPressure, ReadingFile
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/people/{person_id}/readings")
SHOWN = 100
PROBLEMS_SHOWN = 30
MOST = 200_000  # per person

# "date,time,systolic,diastolic,,pulse": what every column holds
Columns = Annotated[str | None, Query(max_length=800), StringConstraints(pattern=r"^[a-z,]*$")]
First = Annotated[Literal["day", "month"] | None, Query()]


def _roles(columns: str | None) -> list[str] | None:
    if columns is None:
        return None
    roles = columns.split(",")
    if set(roles) - set(pressure_file.ROLES):
        raise Problem(422, "invalid", fields=["columns"])
    return roles


def _understand(request: Request, db: Session, columns: str | None,
                first: str | None) -> tuple[dict, object]:
    db.commit()  # nothing was changed. Others can save while this large file is read.
    try:
        content = sheets.read_apart(request.state.upload)
    except sheets.SheetProblem as error:
        raise Problem(422, error.code) from error
    found = pressure_file.understand(content, date.today(), _roles(columns),
                                None if first is None else first == "month")
    if found is None:
        raise Problem(422, "sheet_unknown")
    return content, found


@router.post("/preview")
def preview(access: Editor, request: Request, db: Db, columns: Columns = None,
            first: First = None):
    """What would be imported. Saves nothing."""
    content, found = _understand(request, db, columns, first)
    fresh = pressure_file.only_new(found.readings, records.readings(db, access.person))
    head = found.layout.header
    return {
        "kind": content["kind"], "columns": found.layout.roles, "certain": found.layout.certain,
        "usable": found.layout.usable, "order": found.order,
        "headings": found.rows[head] if head >= 0 else [],
        "rows": found.rows[head + 1:head + 5],
        "readings": len(found.readings), "new": len(fresh),
        "first": found.readings[0].day if found.readings else None,
        "last": found.readings[-1].day if found.readings else None,
        "examples": [asdict(one) for one in found.readings[:5]],
        "average": pressure.average(found.readings) if found.readings else None,
        "problems": found.problems[:PROBLEMS_SHOWN], "problem_count": len(found.problems),
        "skipped": found.skipped[:20],
    }


@router.post("/columns")
def ask_model(access: Editor, request: Request, db: Db):
    """The language model works out what an unknown table contains."""
    if not settings.load_model(db).ready:
        raise Problem(409, "not_configured")
    _content, found = _understand(request, db, None, None)
    task = tasks.add(db, "columns", access.me.account.id, access.person.id,
                     payload={"rows": pressure_file.sample(found)}, priority=tasks.SOON)
    db.commit()
    request.app.state.worker.wake()
    return {"task": task.id}


@router.post("")
def import_file(access: Editor, request: Request, db: Db, columns: Columns = None,
                first: First = None, name: Annotated[str, Query(max_length=400)] = ""):
    _content, found = _understand(request, db, columns, first)
    fresh = pressure_file.only_new(found.readings, records.readings(db, access.person))
    if not found.readings:
        raise Problem(422, "sheet_nothing")
    if not fresh:
        raise Problem(409, "readings_known")
    count = db.scalar(select(func.count()).select_from(BloodPressure).where(
        BloodPressure.person_id == access.person.id))
    if count + len(fresh) > MOST:
        raise Problem(409, "sheet_too_long")
    clean = records.clean(re.split(r"[/\\]", name)[-1])[:200] or "readings"
    file = ReadingFile(person_id=access.person.id, name=clean, created_by=access.me.account.name)
    db.add(file)
    db.flush()
    db.execute(insert(BloodPressure), [
        asdict(one) | {"note": records.clean(one.note), "person_id": access.person.id,
                       "file_id": file.id} for one in fresh])
    db.commit()
    return {"id": file.id, "added": len(fresh), "known": len(found.readings) - len(fresh)}


@router.get("")
def summary(access: Viewer, request: Request, db: Db):
    knowledge = request.app.state.knowledge.knowledge(db)
    rows = records.readings(db, access.person)
    limits = pressure.limits(knowledge, records.profile(access.person),
                             records.load(db, access.person)[2], date.today())
    blocks = pressure.averages(rows, pressure.units(knowledge))
    one = BloodPressure
    counts = {file: found for file, *found in db.execute(
        select(one.file_id, func.count(), func.min(one.day), func.max(one.day))
        .where(one.person_id == access.person.id).group_by(one.file_id))}
    files = db.scalars(select(ReadingFile).where(ReadingFile.person_id == access.person.id)
                       .order_by(ReadingFile.created_at.desc(), ReadingFile.id))
    return {
        "count": len(rows), "irregular": sum(one.irregular for one in rows),
        "limits": {name: {"low": used.low, "high": used.high, "source": used.source}
                   for name, used in limits.items()},
        "periods": [pressure.period_out(one) for one in pressure.periods(rows, limits)],
        "blocks": dict(zip(("high", "all"), pressure.above(blocks, limits), strict=True)),
        "charts": pressure.charts(rows),
        "files": [{"id": file.id, "name": file.name, "at": file.created_at, "by": file.created_by,
                   "readings": counts.get(file.id, [0])[0],
                   "first": counts.get(file.id, [0, None, None])[1],
                   "last": counts.get(file.id, [0, None, None])[2]} for file in files],
    }


@router.get("/list")
def list_readings(access: Viewer, db: Db, skip: Annotated[int, Query(ge=0, le=MOST)] = 0):
    """Newest first."""
    one = BloodPressure
    rows = list(db.scalars(select(one).where(one.person_id == access.person.id).order_by(
        one.day.desc(), one.time.is_(None), one.time.desc(), one.part, one.id.desc())
        .offset(skip).limit(SHOWN + 1)))
    return {"more": len(rows) > SHOWN, "readings": [
        {"id": row.id, "day": row.day, "time": row.time, "part": row.part,
         "systolic": row.systolic, "diastolic": row.diastolic, "pulse": row.pulse,
         "irregular": row.irregular, "note": row.note} for row in rows[:SHOWN]]}


@router.delete("/files/{file_id}")
def remove_file(file_id: str, access: Editor, db: Db):
    """With everything that came from it."""
    file = db.get(ReadingFile, file_id)
    if file is None or file.person_id != access.person.id:
        raise not_found()
    db.delete(file)
    db.commit()
    return {"ok": True}


@router.delete("/{reading_id}")
def remove_reading(reading_id: int, access: Editor, db: Db):
    row = db.get(BloodPressure, reading_id)
    if row is None or row.person_id != access.person.id:
        raise not_found()
    db.delete(row)
    db.commit()
    return {"ok": True}
