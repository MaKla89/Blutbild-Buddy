"""The check of saved values against their reports: start it, and answer what it has found."""

from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from blutbild_buddy import recheck, tasks
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.api.reports import EntryIn, ValueContent, ask_first, find, typed_in
from blutbild_buddy.models import Check, Report, Result, Task
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/people/{person_id}/recheck")


def _checks(db, person) -> list[tuple[Report, Check | None]]:
    return [(one, db.get(Check, one.id)) for one in recheck.checkable(db, person)]


def _active(db, person) -> Task | None:
    return db.scalar(select(Task).where(
        Task.person_id == person.id, Task.kind == "recheck", Task.state.in_(tasks.ACTIVE)).limit(1))


@router.get("")
def look(access: Viewer, db: Db):
    person, checks = access.person, _checks(db, access.person)
    results = {one.id: one for one in db.scalars(
        select(Result).where(Result.person_id == person.id))}
    task = _active(db, person)
    return {
        "task": tasks.out(task) if task else None,
        "reports": len(checks),
        "due": sum(1 for report, check in checks if not recheck.is_done(check, report)),
        # Stopped in the middle, or with pages that could not be read.
        "unread": [report.id for report, check in checks if check and check.unread
                   and check.reading == report.reading],
        "last": max((check.at for _report, check in checks if check and check.at), default=None),
        "values": sum(check.values for report, check in checks if recheck.is_done(check, report)),
        # What this check cannot look at.
        "in_review": db.scalar(select(func.count()).select_from(Report).where(
            Report.person_id == person.id, Report.state != "done")),
        "without_report": sum(1 for one in results.values() if one.used and not one.report_id),
        "items": [{name: value for name, value in item.items() if name != "printed"}
                  for report, check in checks if check
                  for item in recheck.open_items(check, report, results)],
    }


class StartIn(BaseModel):
    all: bool = False  # also those that were checked before


@router.post("")
def start(body: StartIn, access: Editor, request: Request, db: Db):
    if _active(db, access.person):
        raise Problem(409, "already_running")
    chosen = []
    for report, check in _checks(db, access.person):
        if body.all and check:
            # Answers and open differences stay until the new check has another result.
            check.at, check.work = None, {}
        if not recheck.is_done(check, report):
            chosen.append(report)
    if chosen:
        pages = sum(one.pages or 1 for one in chosen)
        tasks.add(db, "recheck", access.me.account.id, access.person.id,
                  payload={"reports": [one.id for one in chosen], "pages": pages}, total=pages)
    db.commit()
    request.app.state.worker.wake()
    return {"count": len(chosen)}


class AnswerIn(BaseModel):
    report_id: Annotated[str, Field(max_length=16)]
    key: Annotated[str, Field(max_length=80)]
    # keep: what is saved is right, or a "missed" value is none.
    action: Literal["accept", "keep"]
    # A missed value as it really is.
    value: ValueContent | None = None
    confirmed: bool = False


@router.post("/answer")
def answer(body: AnswerIn, access: Editor, request: Request, db: Db):
    person = access.person
    report = find(db, person, body.report_id)
    check = db.get(Check, report.id)
    results = {one.id: one for one in db.scalars(
        select(Result).where(Result.report_id == report.id))}
    item = next((one for one in (recheck.open_items(check, report, results) if check else ())
                 if one["key"] == body.key), None)
    if item is None:
        raise not_found()
    if body.action == "keep":
        recheck.keep(db, check, item)
        db.commit()
        return {"ok": True}
    if item["kind"] == "not_found":
        raise Problem(409, "nothing_to_change")
    knowledge, content = request.app.state.knowledge.knowledge(db), None
    if item["kind"] == "missed":
        if item["undated"] and not (body.value and body.value.date):
            raise Problem(422, "date_missing_first")
        if body.value:
            content = typed_in(knowledge, person, report, "value", EntryIn(value=body.value))
            if not body.confirmed:
                ask_first(db, person, report, knowledge, content)
    recheck.accept(db, person, report, check, item, knowledge, access.me.account.name, content)
    db.commit()
    return {"ok": True}
