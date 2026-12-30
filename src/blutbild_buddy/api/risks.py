"""Marks for risks that were discussed or clarified, and the check of saved results."""

from dataclasses import asdict
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select

from blutbild_buddy import datacheck, records, unknown, weight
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


class ClarifiedIn(BaseModel):
    date: Day
    note: Annotated[Note, StringConstraints(min_length=1)]


@router.put("/risks/{key}/clarified")
def clarify(key: str, body: ClarifiedIn, access: Editor, request: Request, db: Db):
    """Only for the BMI. All others belong to single results, or cannot be clarified."""
    knowledge = request.app.state.knowledge.knowledge(db)
    found = records.assessment(db, access.person, knowledge, date.today())
    risk = next((one for one in (*found.assessment.risks, *found.assessment.settled)
                 if one.key == key), None)
    if risk is None or key != weight.OBESITY:
        raise Problem(409, "nothing_to_clarify")
    about = access.person.bmi_clarified
    if risk.clarified is None or risk.clarified["open_again"]:
        about = weight.to_remember(knowledge, access.person, found.weight_readings)
    # Otherwise only the words change. The weight that it is compared with must not creep up.
    access.person.bmi_clarified = {**about, "date": body.date.isoformat(), "note": body.note,
                                   "by": access.me.account.name}
    db.commit()
    return {"ok": True}


@router.delete("/risks/{key}/clarified")
def not_clarified(key: str, access: Editor, db: Db):
    if key != weight.OBESITY or not access.person.bmi_clarified:
        raise not_found()
    access.person.bmi_clarified = None
    db.commit()
    return {"ok": True}


def _suggestions(access, request: Request, db) -> list[datacheck.Suggestion]:
    knowledge = request.app.state.knowledge.knowledge(db)
    found = records.assessment(db, access.person, knowledge, date.today())
    return datacheck.look(knowledge, found.printed, found.assessment,
                          records.profile(access.person),
                          unknown.last_answers(db, access.person)[0],
                          records.columns(db, access.person))


@router.get("/check")
def check(access: Viewer, request: Request, db: Db):
    dismissed = set(db.scalars(select(Dismissal.key).where(
        Dismissal.person_id == access.person.id)))
    return [asdict(one) | {"dismissed": one.key in dismissed}
            for one in _suggestions(access, request, db)]


class SuggestionIn(BaseModel):
    key: Annotated[str, Field(max_length=120)]
    other: bool = False  # the second answer of a question that has two


def _find(key: str, access, request: Request, db) -> datacheck.Suggestion:
    found = next((one for one in _suggestions(access, request, db) if one.key == key), None)
    if found is None:
        raise not_found()
    return found


@router.post("/check/accept")
def accept(body: SuggestionIn, access: Editor, request: Request, db: Db):
    one = _find(body.key, access, request, db)
    change = one.other if body.other else one.change
    if not change:
        raise Problem(409, "nothing_to_change")
    knowledge = request.app.state.knowledge.knowledge(db)
    for result_id in one.results if one.every else one.results[:1]:
        records.change_result(db, access.person, knowledge, result_id, change,
                              access.me.account.name)
    db.commit()
    return {"ok": True}


@router.post("/check/leave_out_copies")
def leave_out_copies(access: Editor, request: Request, db: Db):
    """All values that are saved twice, without those that somebody wants to keep."""
    kept = set(db.scalars(select(Dismissal.key).where(Dismissal.person_id == access.person.id)))
    copies = [one.results[0] for one in _suggestions(access, request, db)
              if one.kind == "duplicate" and one.change and one.key not in kept]
    for result_id in copies:
        records.write(db, access.person, "result", result_id, {"used": False},
                      access.me.account.name)
    db.commit()
    return {"count": len(copies)}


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
