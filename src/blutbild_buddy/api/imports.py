"""What the imports of blood pressure, blood glucose and weight from home have in common."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from blutbild_buddy import glucose_file, pressure_file, sheets, weight_file
from blutbild_buddy.access import Db, Editor
from blutbild_buddy.models import Person
from blutbild_buddy.problems import Problem

router = APIRouter(prefix="/api/people/{person_id}/tables")

SHOWN = 100
PROBLEMS_SHOWN = 30
MOST = 200_000  # per person

# "date,time,systolic,diastolic,,pulse": what every column holds
Columns = Annotated[str | None, Query(max_length=800), StringConstraints(pattern=r"^[a-z_,]*$")]
First = Annotated[Literal["day", "month"] | None, Query()]
# Readings that somebody deleted here before, or that are saved with a time some hours apart
Again = Annotated[Literal["skip", "keep"], Query()]
Name = Annotated[str, Query(max_length=400)]
Skip = Annotated[int, Query(ge=0, le=MOST)]


def content(request: Request, db: Session) -> dict:
    """The table in the uploaded file."""
    db.commit()  # nothing was changed. Others can save while this large file is read.
    try:
        return sheets.read_apart(request.state.upload)
    except sheets.SheetProblem as error:
        raise Problem(422, error.code) from error


@router.post("")
def kind_of(access: Editor, request: Request, db: Db):
    """Which import a table belongs to that was chosen with "Upload report". Saves nothing."""
    table = content(request, db)
    headings, numbers = pressure_file.recognized(table)
    if headings or table["kind"] == "pdf":
        return {"kind": "pressure"}
    if glucose_file.named(table):
        return {"kind": "glucose"}
    if weight_file.named(table):
        return {"kind": "weight"}
    if numbers:
        return {"kind": "pressure"}
    knowledge = request.app.state.knowledge.knowledge(db)
    # Only "Date" and "Value". The unit may be missing, the preview asks for it.
    found = glucose_file.understand(
        table, date.today(), knowledge=knowledge, default_unit="mg/dl")
    if found and found.layout.certain and found.readings:
        return {"kind": "glucose"}
    found = weight_file.understand(
        table, date.today(), knowledge=knowledge, default_unit="kg")
    if found and found.layout.certain and found.readings:
        return {"kind": "weight"}
    # The language model can only find the columns if it knows what the table is about.
    return {"kind": "weight" if weight_file.mentioned(table) else "pressure"}


def roles(columns: str | None, known: tuple[str, ...]) -> list[str] | None:
    if columns is None:
        return None
    chosen = columns.split(",")
    if set(chosen) - set(known):
        raise Problem(422, "invalid", fields=["columns"])
    return chosen


def seen(kind: str, found: sheets.Found) -> dict:
    """How the file was understood, for the preview."""
    head = found.layout.header
    return {
        "kind": kind, "columns": found.layout.roles, "certain": found.layout.certain,
        "usable": found.layout.usable, "order": found.order,
        "headings": found.rows[head] if head >= 0 else [],
        "rows": found.rows[head + 1:head + 5],
        "readings": len(found.readings),
        "first": found.readings[0].day if found.readings else None,
        "last": found.readings[-1].day if found.readings else None,
        "problems": found.problems[:PROBLEMS_SHOWN], "problem_count": len(found.problems),
        "skipped": found.skipped[:20],
    }


def check(db: Session, person: Person, table, found: sheets.Found, fresh: int, back: int) -> None:
    """Refuses an import that would save nothing, or too much."""
    if not found.readings:
        raise Problem(422, "sheet_nothing")
    if not fresh and not back:
        raise Problem(409, "readings_known")
    count = db.scalar(select(func.count()).select_from(table).where(table.person_id == person.id))
    if count + fresh > MOST:
        raise Problem(409, "sheet_too_long")


def files(db: Session, person: Person, table, file_table) -> list[dict]:
    """The imported files, the newest first, and what is left of each."""
    counts: dict[str, tuple[int, date | None, date | None]] = {
        file: tuple(found) for file, *found in db.execute(
            select(table.file_id, func.count(), func.min(table.day), func.max(table.day))
            .where(table.person_id == person.id, table.removed.is_(False),
                   table.file_id.is_not(None)).group_by(table.file_id))}
    found = []
    for one in db.scalars(select(file_table).where(file_table.person_id == person.id)
                          .order_by(file_table.created_at.desc(), file_table.id)):
        readings, first, last = counts.get(one.id, (0, None, None))
        found.append({"id": one.id, "name": one.name, "at": one.created_at, "by": one.created_by,
                      "readings": readings, "first": first, "last": last})
    return found


def newest(db: Session, person: Person, table, skip: int, *order) -> tuple[list, bool]:
    """(some single readings, whether there are more)."""
    rows = list(db.scalars(select(table).where(
        table.person_id == person.id, table.removed.is_(False)).order_by(
        table.day.desc(), table.time.is_(None), table.time.desc(), *order, table.id.desc())
        .offset(skip).limit(SHOWN + 1)))
    return rows[:SHOWN], len(rows) > SHOWN
