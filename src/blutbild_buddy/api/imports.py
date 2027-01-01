"""What the imports of blood pressure, blood glucose and weight from home have in common."""

from dataclasses import asdict, dataclass
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy import exists, func, insert, select, update
from sqlalchemy.orm import Session

from blutbild_buddy import (
    files as stored,
)
from blutbild_buddy import (
    glucose_file,
    home_files,
    llm_columns,
    llm_readings,
    pressure_file,
    reading,
    records,
    settings,
    sheets,
    tasks,
    value_tables,
    weight_file,
)
from blutbild_buddy.access import Access, Db, Editor
from blutbild_buddy.api.fields import Day, Note, Short, Time, file_name
from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.knowledge.model import Marker
from blutbild_buddy.models import Person, Task
from blutbild_buddy.problems import Problem, not_found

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
Unit = Annotated[str, Query(max_length=40)]  # for values without one
Skip = Annotated[int, Query(ge=0, le=MOST)]


class Copied(BaseModel):
    """Readings that the language model has copied and a person has checked, as a table with
    headings. The same rules read it as every other table."""

    rows: Annotated[list[Annotated[list[Annotated[str, StringConstraints(max_length=200)]],
                                   Field(max_length=10)]],
                    Field(max_length=llm_readings.MOST_READINGS + 1)]


@dataclass(frozen=True)
class Tables:
    """Where one kind of reading is saved: the readings, their files, and other files that hold
    the same reading."""

    reading: type
    file: type
    source: type


def content(request: Request, db: Session) -> dict:
    """The table in the uploaded file."""
    db.commit()  # nothing was changed. Others can save while this large file is read.
    if request.headers.get("content-type") == "application/json":
        request.state.upload.seek(0)
        try:
            copied = Copied.model_validate_json(request.state.upload.read())
        except ValidationError as error:
            raise Problem(422, "invalid", fields=["rows"]) from error
        return {"kind": "copied", "sheets": [{"name": "", "rows": copied.rows}]}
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
    found = glucose_file.understand(table, date.today(), knowledge, default_unit="mg/dl")
    if found and found.layout.certain and found.readings:
        return {"kind": "glucose"}
    found = weight_file.understand(table, date.today(), knowledge, default_unit="kg")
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
        "problems": found.problems[:None if kind == "copied" else PROBLEMS_SHOWN],
        "problem_count": len(found.problems),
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


def saved(db: Session, person: Person, table) -> list:
    """Also readings that somebody deleted, so that an import does not bring them back."""
    return list(db.scalars(select(table).where(table.person_id == person.id)
                           .order_by(table.day, table.id)))


def ask_model(request: Request, db: Session, access: Access, kind: str, understand) -> dict:
    """The language model works out what the columns of an unknown table contain."""
    if not settings.load_model(db).ready:
        raise Problem(409, "not_configured")
    _kind, found = understand(request, db, access.person)
    task = tasks.add(db, "columns", access.me.account.id, access.person.id,
                     payload={"rows": llm_columns.sample(found), "kind": kind},
                     priority=tasks.SOON)
    db.commit()
    request.app.state.worker.wake()
    return {"task": task.id}


def remove_file(db: Session, person: Person, tables: Tables, file_id: str) -> dict:
    """With everything that came from it, but not what another file holds as well."""
    file = db.get(tables.file, file_id)
    if file is None or file.person_id != person.id:
        raise not_found()
    one, source = tables.reading, tables.source
    others = source.reading_id == one.id, source.file_id != file.id
    db.execute(update(one).where(one.file_id == file.id, exists().where(*others)).values(
        file_id=select(func.min(source.file_id)).where(*others).scalar_subquery()),
        execution_options={"synchronize_session": False})
    db.delete(file)  # and with it what belongs to it, see models.py
    db.commit()
    return {"ok": True}


def remove_reading(db: Session, person: Person, tables: Tables, reading_id: int) -> dict:
    """It does not count any more. The next import of the same readings leaves it out."""
    row = db.get(tables.reading, reading_id)
    if row is None or row.person_id != person.id or row.removed:
        raise not_found()
    row.removed, row.note = True, ""
    db.commit()
    return {"ok": True}


def newest(db: Session, person: Person, table, skip: int, *order) -> tuple[list, bool]:
    """(some single readings, whether there are more)."""
    rows = list(db.scalars(select(table).where(
        table.person_id == person.id, table.removed.is_(False)).order_by(
        table.day.desc(), table.time.is_(None), table.time.desc(), *order, table.id.desc())
        .offset(skip).limit(SHOWN + 1)))
    return rows[:SHOWN], len(rows) > SHOWN


# Readings with one value: blood glucose and weight


class ValueIn(BaseModel):
    """One reading that a person types in."""

    day: Day
    time: Time | None = None
    value: Annotated[Short, StringConstraints(min_length=1)]
    unit: Annotated[Short, StringConstraints(max_length=40)] = ""
    note: Annotated[Note, StringConstraints(max_length=200)] = ""


def add_value(db: Session, person: Person, knowledge: Knowledge, kind: value_tables.Kind,
              tables: Tables, marker: Marker, body: ValueIn, **more):
    records.check_day(person, body.day)
    parsed = reading.value(body.value, knowledge, body.unit or None)
    if parsed.kind != "number" or parsed.value is None or parsed.sign:
        raise Problem(422, "value_unreadable", fields=["value"])
    unit = reading.unit_of(body.unit or parsed.rest, knowledge, marker)
    if unit is None or unit not in marker.units:
        raise Problem(422, "unit_missing", fields=["unit"])
    if body.unit and parsed.rest and reading.unit_of(
            parsed.rest, knowledge, marker) not in (None, unit):
        raise Problem(422, "invalid", fields=["unit"])
    if not kind.possible(knowledge, marker, parsed.value, unit):
        raise Problem(422, "odd", fields=["value"])
    typed = tables.reading(day=body.day, time=body.time, value=parsed.value, unit=unit, **more)
    # Without a time, two equal readings of one day can both be real. The ones that count first.
    _fresh, known = value_tables.compare([typed], sorted(
        db.scalars(select(tables.reading).where(
            tables.reading.person_id == person.id, tables.reading.day == body.day)),
        key=lambda one: one.removed)) if body.time else ((), ())
    row = known[0][1] if known else typed
    if known and not row.removed:
        raise Problem(409, "reading_known")
    if known:  # it was deleted before, and a person wants it back
        row.removed, row.note = False, body.note
    else:
        row.person_id, row.note = person.id, body.note
        db.add(row)
    db.commit()
    return row


def value_table(request: Request, db: Session) -> dict:
    """Unlike blood pressure, these readings are not looked for in the text of a PDF."""
    found = content(request, db)
    if found["kind"] == "pdf":
        raise Problem(422, "sheet_unknown")
    return found


def preview_values(db: Session, person: Person, tables: Tables, kind: str, found: sheets.Found,
                   removed: str) -> dict:
    """What an import would contain."""
    fresh, known = value_tables.compare(found.readings, saved(db, person, tables.reading))
    gone = sum(row.removed for _one, row in known)
    return seen(kind, found) | {
        "new": len(fresh) + (gone if removed == "keep" else 0), "removed": gone,
        "examples": [asdict(one) for one in found.readings[:5]],
    }


def save_values(db: Session, access: Access, tables: Tables, found: sheets.Found, name: str,
                removed: str) -> dict:
    person = access.person
    fresh, known = value_tables.compare(found.readings, saved(db, person, tables.reading))
    # A deleted reading only comes back if a person asks for it in the preview.
    back = [(one, row) for one, row in known if row.removed] if removed == "keep" else []
    check(db, person, tables.reading, found, len(fresh), len(back))
    file = tables.file(person_id=person.id, name=name, created_by=access.me.account.name)
    db.add(file)
    db.flush()
    for one, row in back:
        row.removed, row.note = False, records.clean(one.note)
    if fresh:
        db.execute(insert(tables.reading), [
            asdict(one) | {"note": records.clean(one.note), "person_id": person.id,
                           "file_id": file.id} for one in fresh])
    # The other readings stand in this file as well. Whichever file is removed, they stay until
    # their last one is removed. What a person typed in belongs to no file.
    sources = [{"reading_id": row.id, "file_id": file.id}
               for _one, row in known if row.file_id is not None]
    if sources:
        db.execute(insert(tables.source), sources)
    db.commit()
    added = len(fresh) + len(back)
    return {"id": file.id, "added": added, "known": len(found.readings) - added}


# Readings that the language model copies, if a person asks for it


@router.post("/copy")
def copy(access: Editor, request: Request, db: Db,
         table: Annotated[Literal["pressure", "glucose", "weight"], Query()], name: Name = "",
         report: Annotated[str, Query(max_length=16)] = ""):
    """The language model copies the readings of a file. Nothing is saved as a reading.
    `report`: the file was uploaded there first, and leaves the reports once it is saved."""
    if not settings.load_model(db).ready:
        raise Problem(409, "not_configured")
    db.commit()  # others can save while this file is read
    upload, folder = request.state.upload, request.app.state.database.folder
    upload.seek(0)
    kind, lines = stored.kind_of(upload.read(1024)), None
    if kind in (None, "pdf"):
        try:
            lines = sheets.read_apart(upload, "lines")["lines"]
        except sheets.SheetProblem as error:
            if error.code != "sheet_no_text":
                raise Problem(422, error.code) from error
            # A scanned PDF is read like a photo.
    if lines and (sum(map(len, lines)) > llm_readings.MOST_TEXT
                  or max(map(len, lines)) > llm_readings.MOST_LINE):
        raise Problem(422, "text_too_long")
    task = tasks.add(db, home_files.KIND, access.me.account.id, access.person.id,
                     payload={"table": table, "name": file_name(name, table), "report": report},
                     priority=tasks.SOON)
    task.outcome = {"table": table}  # so that the right page shows it while it is running
    home_files.tidy(db, folder)
    try:
        target = home_files.create(folder, task.id)
        if lines is None:
            upload.seek(0)
            stored.write(target / f"original.{kind}", upload.read())
        else:
            home_files.save(target / "lines.json", lines)
        db.commit()
    except Exception as error:
        home_files.remove(folder, task.id)
        if isinstance(error, OSError):
            raise Problem(507, "disk_full") from error
        raise
    request.app.state.worker.wake()
    return {"task": task.id}


def _copied(db: Session, access: Access, task_id: str) -> Task:
    """Only for the account that asked."""
    task = db.get(Task, task_id)
    if (task is None or task.kind != home_files.KIND or task.person_id != access.person.id
            or task.account_id != access.me.account.id):
        raise not_found()
    return task


@router.get("/copy/{task_id}")
def copied(task_id: str, access: Editor, request: Request, db: Db):
    """What the language model has copied, for the person who checks it."""
    task = _copied(db, access, task_id)
    folder = home_files.folder_of(request.app.state.database.folder, task.id)
    found = home_files.load(folder / "result.json") if task.state == "done" else None
    if found is None:
        raise not_found()
    return found


@router.get("/copy/{task_id}/pages/{page}")
def copied_page(task_id: str, page: int, access: Editor, request: Request, db: Db):
    task = _copied(db, access, task_id)
    file = home_files.folder_of(request.app.state.database.folder, task.id) / f"{page}.jpg"
    if not file.is_file():
        raise not_found()
    return Response(file.read_bytes(), media_type="image/jpeg")


@router.delete("/copy/{task_id}")
def forget(task_id: str, access: Editor, request: Request, db: Db):
    """The readings are saved or not wanted. A running task is stopped."""
    task = _copied(db, access, task_id)
    if task.state in tasks.ACTIVE:
        tasks.stop(db, task)
    else:
        db.delete(task)
    db.commit()
    home_files.tidy(db, request.app.state.database.folder)
    return {"ok": True}
