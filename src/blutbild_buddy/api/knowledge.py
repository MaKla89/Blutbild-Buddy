"""Markers, units and words for everybody; changing them is for admins only."""

import json
from datetime import date

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from blutbild_buddy import activity, records, units
from blutbild_buddy.access import Admin, CurrentMe, Db
from blutbild_buddy.knowledge import checks, store
from blutbild_buddy.knowledge.model import KINDS, Package, dump, number
from blutbild_buddy.models import KnowledgeChange, KnowledgePackage, Person, now
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api")

FAULTS_SHOWN = 50


@router.get("/knowledge")
def catalog(request: Request, me: CurrentMe, db: Db):
    """What the interface needs to show and enter results."""
    knowledge = request.app.state.knowledge.knowledge(db)
    package = knowledge.package
    return {
        "markers": [{"id": one.id, "name": one.name.model_dump(), "spellings": one.spellings,
                     "material": one.material, "area": one.area, "unit": one.unit,
                     "units": one.units, "choices": units.choices(knowledge, one),
                     "family": units.family(one.id), "results": one.results, "judged": one.judged,
                     "related": one.related} for one in package.markers],
        "words": [{"id": one.id, "name": one.name.model_dump()} for one in package.words],
        "units": [one.id for one in package.units],
        "areas": [{"id": one.id, "name": one.name.model_dump(), "core": one.core}
                  for one in package.areas],
        "patterns": [{"id": one.id, "name": one.name.model_dump()} for one in package.patterns],
        "rules": {one.id: one.value for one in package.rules},
    }


def _reviews(entry) -> list:
    parts = [entry, *getattr(entry, "ranges", ()), *getattr(entry, "limits", ()),
             *getattr(entry, "conversions", ())]
    if getattr(entry, "clear_change", None):
        parts.append(entry.clear_change)
    return [part for part in parts if hasattr(part, "review")]


def _state(entry) -> str:
    states = {part.review.state for part in _reviews(entry)}
    return next((one for one in ("rejected", "unchecked") if one in states),
                "checked" if states else "nothing")


def _changes(db: Session) -> dict[tuple[str, str], KnowledgeChange]:
    return {(one.kind, one.entry_id): one for one in store.all_changes(db)}


def _base(package: Package, kind: str, entry_id: str) -> dict | None:
    entry = store.find(package, kind, entry_id)
    return None if entry is None else dump(entry)


def _is_conflict(package: Package, change: KnowledgeChange) -> bool:
    return _base(package, change.kind, change.entry_id) != change.base


@router.get("/admin/knowledge")
def overview(request: Request, me: Admin, db: Db):
    current = request.app.state.knowledge.in_use(db)
    changes = _changes(db)
    row = db.get(KnowledgePackage, 1)
    loaded = row is not None and row.version == current.package.version
    package = current.knowledge.package

    def seen(kind, entry):
        change = changes.get((kind, entry.id))
        name = getattr(entry, "name", None)
        return {
            "id": entry.id, "name": name.model_dump() if name else None, "state": _state(entry),
            "changed": change is not None,
            "conflict": change is not None and _is_conflict(current.package, change),
        }

    return {
        "version": package.version, "date": package.date, "notes": package.notes.model_dump(),
        "loaded_by": row.loaded_by if loaded else None,
        "loaded_at": row.loaded_at if loaded else None,
        "shipped": store.shipped().version,
        "unusable": sorted(entry_id for _kind, entry_id in current.unusable),
        "markers": [seen("markers", one) | {"area": one.area, "unit": one.unit,
                                            "material": one.material, "judged": one.judged,
                                            "ranges": [dump(part) for part in one.ranges]}
                    for one in package.markers],
        "patterns": [seen("patterns", one) for one in package.patterns],
        "effects": [seen("effects", one) | {"results": [dump(part) for part in one.results]}
                    for one in package.effects],
        "areas": [seen("areas", one) for one in package.areas],
        "rules": [seen("rules", one) | {"value": one.value} for one in package.rules],
    }


@router.get("/admin/knowledge/download")
def download(request: Request, me: Admin, db: Db):
    package = request.app.state.knowledge.knowledge(db).package
    if store.all_changes(db):
        package = package.model_copy(update={"version": package.version.split("-")[0] + "-local"})
    name = f"blutbild-knowledge-{package.version}.json"
    return Response(store.as_file(package), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/admin/knowledge/{kind}/{entry_id}")
def get_entry(kind: str, entry_id: str, request: Request, me: Admin, db: Db):
    current = request.app.state.knowledge.in_use(db)
    change = _changes(db).get((kind, entry_id))
    entry = store.find(current.knowledge.package, kind, entry_id) if kind in KINDS else None
    if entry is None and change is None:
        raise not_found()
    return {
        "content": change.content if change else dump(entry),
        "package": _base(current.package, kind, entry_id),
        "changed_by": change.changed_by if change else None,
        "changed_at": change.changed_at if change else None,
        "conflict": change is not None and _is_conflict(current.package, change),
        "used": (kind, entry_id) not in current.unusable,
    }


class EntryIn(BaseModel):
    content: dict
    # When the page saw it changed last. Somebody else may have been faster.
    seen: str | None = None


def _seen(change: KnowledgeChange | None) -> str | None:
    return change.changed_at.isoformat() if change else None


def _faults(faults: list[checks.Fault]) -> Problem:
    return Problem(422, "knowledge_faults", faults=[
        {"code": one.code, "entry": one.entry, "detail": one.detail}
        for one in faults[:FAULTS_SHOWN]])


@router.put("/admin/knowledge/{kind}/{entry_id}")
def change_entry(kind: str, entry_id: str, body: EntryIn, request: Request, me: Admin, db: Db):
    if kind not in KINDS:
        raise not_found()
    current = request.app.state.knowledge.in_use(db)
    change = db.scalar(select(KnowledgeChange).where(
        KnowledgeChange.kind == kind, KnowledgeChange.entry_id == entry_id))
    before = store.find(current.knowledge.package, kind, entry_id)
    if before is None and change is None and kind not in ("markers", "patterns"):
        raise not_found()
    if _normal(body.seen) != _normal(_seen(change)):
        raise Problem(409, "changed_meanwhile")
    try:
        entry = KINDS[kind].model_validate(body.content)
    except ValidationError as error:
        raise _faults([checks.Fault("wrong_field", entry_id, ".".join(map(str, one["loc"])))
                       for one in error.errors(include_input=False, include_url=False)]) from None
    if entry.id != entry_id:
        raise Problem(422, "invalid", fields=["id"])
    # Whoever says that something was checked stands for it with the account name.
    known = [dump(part) for part in _reviews(before)] if before else []
    for part in _reviews(entry):
        if part.review.state == "unchecked":
            part.review = part.review.model_copy(update={"reviewer": "", "date": None})
        elif dump(part) not in known:
            part.review = part.review.model_copy(
                update={"reviewer": me.account.name, "date": date.today()})
    faults = checks.check(store.with_entry(current.knowledge.package, kind, entry))
    if faults:
        raise _faults(faults)
    if dump(entry) == _base(current.package, kind, entry_id):
        if change:
            db.delete(change)
    elif change:
        change.content, change.changed_at = dump(entry), now()
        change.changed_by = me.account.name
    else:
        db.add(KnowledgeChange(kind=kind, entry_id=entry_id, content=dump(entry),
                               base=_base(current.package, kind, entry_id),
                               changed_by=me.account.name))
    activity.record(db, "knowledge_changed", actor=me.account.name, target=entry_id)
    db.commit()
    return {"ok": True}


def _normal(moment: str | None) -> str | None:
    return moment.replace("Z", "+00:00") if moment else None


@router.delete("/admin/knowledge/{kind}/{entry_id}")
def reset_entry(kind: str, entry_id: str, me: Admin, db: Db):
    """Use the entry of the package again."""
    done = db.execute(delete(KnowledgeChange).where(
        KnowledgeChange.kind == kind, KnowledgeChange.entry_id == entry_id))
    if not done.rowcount:
        raise not_found()
    activity.record(db, "knowledge_reset", actor=me.account.name, target=entry_id)
    db.commit()
    return {"ok": True}


@router.post("/admin/knowledge/{kind}/{entry_id}/keep")
def keep_change(kind: str, entry_id: str, request: Request, me: Admin, db: Db):
    """Keep the local change although the package changed the same entry."""
    change = _changes(db).get((kind, entry_id))
    if change is None:
        raise not_found()
    package = request.app.state.knowledge.in_use(db).package
    change.base = _base(package, kind, entry_id)
    db.commit()
    return {"ok": True}


def _uploaded(request: Request) -> Package:
    file = request.state.upload
    file.seek(0)
    package, faults = checks.read_text(file.read())
    if package is None or faults:
        raise _faults(faults)
    if number(package.version) < number(store.shipped().version):
        raise Problem(409, "knowledge_old")
    return package


@router.post("/admin/knowledge/file/preview")
def preview_file(request: Request, me: Admin, db: Db):
    new = _uploaded(request)
    current = request.app.state.knowledge.in_use(db)
    changes = store.all_changes(db)
    after = store.combine(new, changes)
    return {
        "version": new.version, "date": new.date, "notes": new.notes.model_dump(),
        "current": current.package.version,
        "changes": [{"kind": one.kind, "id": one.entry_id, "change": one.change,
                     "fields": one.fields}
                    for one in store.differences(current.package, new)],
        "conflicts": [one.entry_id for one in changes if _is_conflict(new, one)
                      and not _is_conflict(current.package, one)],
        "unusable": sorted(entry_id for _kind, entry_id in after.unusable),
        "status_changes": _status_changes(db, current.knowledge, after.knowledge),
    }


def _status_changes(db: Session, old, new) -> int:
    """How many saved results would get another status. Only the number, not whose."""
    count = 0
    for person in db.scalars(select(Person)):
        results, _findings, ranges = records.load(db, person)
        profile = records.profile(person)
        for one in results:
            own = ranges.get(one.marker_id)
            before, after = (records.judge(package, one, profile, own) for package in (old, new))
            count += (before.status, before.notable, before.act_soon) != (
                after.status, after.notable, after.act_soon)
        db.expunge_all()
    return count


@router.post("/admin/knowledge/file")
def load_file(request: Request, me: Admin, db: Db):
    new = _uploaded(request)
    db.execute(delete(KnowledgePackage))
    db.add(KnowledgePackage(id=1, version=new.version, content=json.loads(store.as_file(new)),
                            loaded_by=me.account.name))
    activity.record(db, "knowledge_loaded", actor=me.account.name, target=new.version)
    db.commit()
    return {"ok": True}


@router.delete("/admin/knowledge/file")
def unload_file(me: Admin, db: Db):
    """Use the package that came with the app."""
    if not db.execute(delete(KnowledgePackage)).rowcount:
        raise not_found()
    activity.record(db, "knowledge_unloaded", actor=me.account.name)
    db.commit()
    return {"ok": True}
