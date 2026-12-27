"""Marks for risks that were discussed, and the check of saved results."""

from dataclasses import asdict
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from blutbild_buddy import datacheck, records
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.api.results import Day, Note
from blutbild_buddy.models import Dismissal, RiskMark
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/people/{person_id}")


class MarkIn(BaseModel):
    date: Day
    note: Note = ""


@router.put("/risks/{key}/discussed")
def discussed(key: str, body: MarkIn, access: Editor, request: Request, db: Db):
    """The risk stays in the list as long as its rule applies."""
    knowledge = request.app.state.knowledge.knowledge(db)
    risks = records.assessment(db, access.person, knowledge, date.today()).assessment.risks
    if key not in {one.key for one in risks}:
        raise not_found()
    row = db.get(RiskMark, (access.person.id, key))
    if row is None:
        row = RiskMark(person_id=access.person.id, key=key)
        db.add(row)
    row.date, row.note, row.by = body.date, body.note, access.me.account.name
    db.commit()
    return {"ok": True}


@router.delete("/risks/{key}/discussed")
def not_discussed(key: str, access: Editor, db: Db):
    row = db.get(RiskMark, (access.person.id, key))
    if row is None:
        raise not_found()
    db.delete(row)
    db.commit()
    return {"ok": True}


def _suggestions(access, request: Request, db) -> list[datacheck.Suggestion]:
    knowledge = request.app.state.knowledge.knowledge(db)
    found = records.assessment(db, access.person, knowledge, date.today())
    return datacheck.look(knowledge, found.printed, found.assessment)


@router.get("/check")
def check(access: Viewer, request: Request, db: Db):
    dismissed = set(db.scalars(select(Dismissal.key).where(
        Dismissal.person_id == access.person.id)))
    return [asdict(one) | {"dismissed": one.key in dismissed}
            for one in _suggestions(access, request, db)]


class SuggestionIn(BaseModel):
    key: Annotated[str, Field(max_length=120)]


def _find(key: str, access, request: Request, db) -> datacheck.Suggestion:
    found = next((one for one in _suggestions(access, request, db) if one.key == key), None)
    if found is None:
        raise not_found()
    return found


@router.post("/check/accept")
def accept(body: SuggestionIn, access: Editor, request: Request, db: Db):
    one = _find(body.key, access, request, db)
    if not one.change:
        raise Problem(409, "nothing_to_change")
    row = records.get(db, access.person, "result", one.results[0])
    if "used" in one.change:
        fields = one.change
    else:
        text = {"marker_id": row.marker_id, "name": row.name, "value": row.printed["value"],
                "unit": row.printed["unit"], "range": row.printed["range"], "date": row.date,
                "date_source": row.date_source, "note": row.note}
        fields = records.result_fields(
            request.app.state.knowledge.knowledge(db), text | one.change,
            row.printed.get("name"), strict=False)
        fields["corrected"] = row.corrected or "value" in one.change
    records.write(db, access.person, "result", row.id, fields, access.me.account.name)
    db.commit()
    return {"ok": True}


@router.post("/check/dismiss")
def dismiss(body: SuggestionIn, access: Editor, request: Request, db: Db):
    _find(body.key, access, request, db)
    db.merge(Dismissal(person_id=access.person.id, key=body.key))
    db.commit()
    return {"ok": True}


@router.post("/check/show_again")
def show_again(body: SuggestionIn, access: Editor, db: Db):
    row = db.get(Dismissal, (access.person.id, body.key))
    if row is None:
        raise not_found()
    db.delete(row)
    db.commit()
    return {"ok": True}
