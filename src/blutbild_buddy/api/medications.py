"""Medication: what is taken since when, in which dose, and why it changed.

The list itself comes with the results, because most pages need both.
"""

from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import AfterValidator, BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

from blutbild_buddy import medication
from blutbild_buddy.access import Db, Editor
from blutbild_buddy.api.fields import Day
from blutbild_buddy.api.results import check_seen, step_out
from blutbild_buddy.models import Medication, MedicationStep
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/people/{person_id}/medications")

# On one line, because each medication is one line in what the language model gets.
OneLine = AfterValidator(lambda text: " ".join(text.split()))
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
                 OneLine]
Substance = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100), OneLine]


class StepIn(BaseModel):
    day: Day
    precision: Literal["day", "month", "year"] = "day"
    # 0: not taken any more. None: the dose is not known.
    amount: Annotated[float, Field(ge=0, le=10_000_000, allow_inf_nan=False)] | None = None
    unit: Literal[tuple(medication.UNITS)] | None = None
    frequency: Literal[tuple(medication.FREQUENCIES)] | None = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300), OneLine] = ""


class StepChange(StepIn):
    seen: dict | None = None  # see `check_seen`


class NameIn(BaseModel):
    name: Name
    substance: Substance = ""


class NameChange(NameIn):
    seen: dict | None = None  # see `check_seen`


class MedicationIn(NameIn):
    first: StepIn


def _fields(access, body: StepIn) -> dict:
    day = medication.first_day(body.day, body.precision)
    born = access.person.birth_date
    if born and medication.last_day(day, body.precision) < born:
        raise Problem(422, "before_birth", fields=["day"])
    if body.amount and body.unit is None:
        raise Problem(422, "unit_missing", fields=["unit"])
    fields = body.model_dump(exclude={"seen"}) | {"day": day}
    if not body.amount:
        fields["unit"] = None
    if body.amount == 0:
        fields["frequency"] = None
    return fields


def _find(db: Session, access, medication_id: str) -> Medication:
    row = db.get(Medication, medication_id)
    if row is None or row.person_id != access.person.id:
        raise not_found()
    return row


def _find_step(db: Session, access, medication_id: str, step_id: int) -> MedicationStep:
    row = db.get(MedicationStep, step_id)
    if row is None or row.medication_id != _find(db, access, medication_id).id:
        raise not_found()
    return row


def _check(db: Session, access, medication_id: str, without: int | None = None,
           fields: dict | None = None) -> None:
    """The course as it would be afterwards."""
    steps = [step for one in medication.load(db, access.person) if one.id == medication_id
             for step in one.steps if step.id != without]
    if fields:
        steps.append(medication.Step(0, **fields))
    if code := medication.fault(steps):
        raise Problem(409, code, fields=["day"])


@router.post("")
def add(body: MedicationIn, access: Editor, db: Db):
    fields = _fields(access, body.first)
    if body.first.amount == 0:
        raise Problem(409, "medication_not_taken", fields=["amount"])
    row = Medication(person_id=access.person.id, name=body.name, substance=body.substance)
    db.add(row)
    db.flush()
    db.add(MedicationStep(medication_id=row.id, **fields))
    db.commit()
    return {"id": row.id}


@router.put("/{medication_id}")
def rename(medication_id: str, body: NameChange, access: Editor, db: Db):
    row = _find(db, access, medication_id)
    check_seen(body, {"name": row.name, "substance": row.substance}, "name", "substance")
    row.name, row.substance = body.name, body.substance
    db.commit()
    return {"ok": True}


@router.delete("/{medication_id}")
def remove(medication_id: str, access: Editor, db: Db):
    """With its whole course. For something that was never taken, not for the end of it."""
    db.delete(_find(db, access, medication_id))
    db.commit()
    return {"ok": True}


@router.post("/{medication_id}/steps")
def add_step(medication_id: str, body: StepIn, access: Editor, db: Db):
    row, fields = _find(db, access, medication_id), _fields(access, body)
    _check(db, access, row.id, fields=fields)
    step = MedicationStep(medication_id=row.id, **fields)
    db.add(step)
    db.commit()
    return {"id": step.id}


@router.put("/{medication_id}/steps/{step_id}")
def change_step(medication_id: str, step_id: int, body: StepChange, access: Editor, db: Db):
    row, fields = _find_step(db, access, medication_id, step_id), _fields(access, body)
    now = step_out(row) | {"day": row.day.isoformat()}
    check_seen(body, now, *(name for name in now if name != "id"))
    _check(db, access, medication_id, row.id, fields)
    for name, value in fields.items():
        setattr(row, name, value)
    db.commit()
    return {"ok": True}


@router.delete("/{medication_id}/steps/{step_id}")
def remove_step(medication_id: str, step_id: int, access: Editor, db: Db):
    row = _find_step(db, access, medication_id, step_id)
    own = next(one for one in medication.load(db, access.person) if one.id == medication_id)
    if len(own.steps) == 1:
        raise Problem(409, "medication_last_step")
    _check(db, access, medication_id, row.id)
    db.delete(row)
    db.commit()
    return {"ok": True}
