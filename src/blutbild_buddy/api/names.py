"""Names of markers that the medical knowledge does not contain."""

import difflib
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StringConstraints

from blutbild_buddy import extract, records, settings, tasks, unknown
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.api.results import Short
from blutbild_buddy.knowledge.lookup import name_key
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/people/{person_id}/names")

ALIKE = 0.85  # "CA 19-9 Antigen" and "CA 19.9-Antigen"


def _unknown(knowledge, db, person) -> list[unknown.Name]:
    return unknown.unknown(knowledge, records.load(db, person)[0])


@router.get("")
def list_names(access: Viewer, request: Request, db: Db):
    knowledge = request.app.state.knowledge.knowledge(db)
    answers, asked_at = unknown.last_answers(db, access.person)
    found = _unknown(knowledge, db, access.person)

    def answer(one: unknown.Name) -> dict | None:
        """Compared with the newest range. Another name may have been put to this one since."""
        said, newest = answers.get(one.key), one.results[-1]
        if said is None or said["unit"] != newest.unit or (newest.low, newest.high) == (None, None):
            return said
        return said | {"far": (said["low"], said["high"]) != (None, None) and unknown.is_far(
            newest.low, newest.high, said["low"], said["high"])}

    return {
        "asked_at": asked_at,
        "names": [{"key": one.key, "spellings": one.spellings, "count": len(one.results),
                   "newest": one.results[-1].id, "kind": one.results[-1].kind,
                   "low": one.results[-1].low, "high": one.results[-1].high,
                   "answer": answer(one)} | one.row() for one in found],
    }


def _ask(request: Request, db, access, rows: list[dict], start: int, every: bool) -> str:
    if not settings.load_model(db).ready:
        raise Problem(409, "not_configured")
    task = tasks.add(db, "names", access.me.account.id, access.person.id,
                     payload={"rows": rows, "start": start, "all": every}, priority=tasks.SOON)
    db.commit()
    request.app.state.worker.wake()
    return task.id


@router.post("/ask")
def ask_model(access: Editor, request: Request, db: Db):
    """The language model looks at all unknown names. It changes nothing."""
    found = _unknown(request.app.state.knowledge.knowledge(db), db, access.person)
    if not found:
        raise Problem(409, "names_known")
    rows = [one.row() for one in found[-unknown.MOST:]]
    return {"task": _ask(request, db, access, rows, 0, True)}


class LookIn(BaseModel):
    marker_id: Annotated[str, Field(max_length=60)] | None = None
    name: Annotated[Short, StringConstraints(max_length=100)] = ""
    value: Short = ""
    unit: Annotated[Short, StringConstraints(max_length=40)] = ""
    range: Short = ""


def _fields(knowledge, body: LookIn) -> dict:
    return records.read_result(knowledge, body.marker_id, body.value, body.unit, body.range)


@router.post("/look")
def look(body: LookIn, access: Editor, request: Request, db: Db):
    """While somebody types in a value: what fixed rules say about the name and the range."""
    knowledge = request.app.state.knowledge.knowledge(db)
    answer = {"marker": None, "same": None, "usual": None, "far": False}
    fields = _fields(knowledge, body)
    marker = knowledge.markers.get(body.marker_id or "")
    if marker is not None:
        today, profile = date.today(), records.profile(access.person)
        usual = unknown.usual_range(knowledge, marker, fields["unit"], profile, today)
        if usual is not None and fields["kind"] == "number":
            answer["usual"] = {"low": usual.low, "high": usual.high, "unit": usual.unit}
            answer["far"] = unknown.printed_is_far(
                knowledge, marker, fields["low"], fields["high"], fields["unit"], profile, today)
        return answer
    if not body.name:
        return answer
    found, doubt = extract.find_marker(knowledge, body.name, "unknown")
    if found and extract.fits_class(knowledge, found, body.name, body.model_dump()):
        return answer | {"marker": found if doubt in (None, "marker_likely") else None}
    own = {one.key: one for one in _unknown(knowledge, db, access.person)}
    key = name_key(body.name)
    close = [key] if key in own else difflib.get_close_matches(key, own, 1, ALIKE)
    row = body.model_dump()
    if close and own[close[0]].name != body.name and (
            key in own or unknown.can_be_same(knowledge, row, own[close[0]].row())):
        answer["same"] = own[close[0]].name
    return answer


@router.post("/look/ask")
def look_with_model(body: LookIn, access: Editor, request: Request, db: Db):
    if not body.name:
        raise Problem(422, "invalid", fields=["name"])
    knowledge = request.app.state.knowledge.knowledge(db)
    fields = _fields(knowledge, body)
    rows = [one.row() for one in _unknown(knowledge, db, access.person)
            if one.key != name_key(body.name)][-unknown.MOST:]
    row = {"name": body.name, "unit": fields["unit"] or "", "value": body.value,
           "range": body.range}
    return {"task": _ask(request, db, access, [*rows, row], len(rows), False)}


class AssignIn(BaseModel):
    key: Annotated[str, Field(min_length=1, max_length=100)]
    marker_id: Annotated[str, Field(max_length=60)]


@router.post("/assign")
def assign(body: AssignIn, access: Editor, request: Request, db: Db):
    """All results with this name belong to a known marker."""
    knowledge = request.app.state.knowledge.knowledge(db)
    name = next((one for one in _unknown(knowledge, db, access.person)
                 if one.key == body.key), None)
    if name is None:
        raise not_found()
    for one in name.results:
        records.change_result(db, access.person, knowledge, one.id,
                              {"marker_id": body.marker_id}, access.me.account.name)
    db.commit()
    return {"count": len(name.results)}
