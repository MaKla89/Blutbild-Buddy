"""People, their profile, and who may see them."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from blutbild_buddy import activity, files, home_files, tasks
from blutbild_buddy.access import CurrentMe, Db, Editor, Owner, Viewer, role_for
from blutbild_buddy.api.session import PRINTABLE
from blutbild_buddy.models import Account, Person, Report, Share
from blutbild_buddy.problems import Problem, not_found
from blutbild_buddy.security import name_key

router = APIRouter(prefix="/api/people")

PersonName = Annotated[str, StringConstraints(
    strip_whitespace=True, min_length=1, max_length=80, pattern=PRINTABLE)]


class PersonIn(BaseModel):
    name: PersonName
    birth_date: date | None = None
    sex: Literal["female", "male", "diverse"] | None = None
    height_cm: Annotated[float, Field(ge=20, le=280, allow_inf_nan=False)] | None = None
    # The weight is kept in the home weight series. An older value stays in the profile
    # as an undated fallback until the first entry of the series exists.
    context: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ""


class PersonChange(PersonIn):
    name: PersonName = ""


def as_seen_by(person: Person, role: str) -> dict:
    seen = {
        "id": person.id, "name": person.name, "birth_date": person.birth_date, "sex": person.sex,
        "height_cm": person.height_cm, "weight_kg": person.weight_kg, "context": person.context,
        "role": role, "owner": person.owner.name,
    }
    if role == "owner":
        seen["shares"] = [{"account_id": share.account_id, "name": share.account.name,
                           "role": share.role} for share in person.shares]
    return seen


def check_birth_date(value: date | None) -> None:
    if value is not None and not date(1880, 1, 1) <= value <= date.today():
        raise Problem(422, "invalid", fields=["birth_date"])


@router.get("")
def list_people(me: CurrentMe, db: Db):
    mine = me.account.id
    shared = select(Share.person_id).where(Share.account_id == mine)
    people = db.scalars(
        select(Person).where(or_(Person.owner_id == mine, Person.id.in_(shared)))
        .options(joinedload(Person.owner), selectinload(Person.shares).joinedload(Share.account))
    )
    seen = [as_seen_by(person, role_for(person, mine)) for person in people]
    return sorted(seen, key=lambda one: (one["role"] != "owner", one["name"].casefold(), one["id"]))


@router.post("")
def add_person(body: PersonIn, me: CurrentMe, db: Db):
    check_birth_date(body.birth_date)
    person = Person(owner_id=me.account.id, **body.model_dump())
    db.add(person)
    activity.record(db, "person_added", actor=me.account.name)
    db.commit()
    return {"id": person.id}


@router.get("/{person_id}")
def get_person(access: Viewer):
    return as_seen_by(access.person, access.role)


@router.patch("/{person_id}")
def change_person(body: PersonChange, access: Editor, db: Db):
    changes = body.model_dump(exclude_unset=True)
    check_birth_date(changes.get("birth_date"))
    for field, value in changes.items():
        setattr(access.person, field, value)
    db.commit()
    return as_seen_by(access.person, access.role)


class ConfirmIn(BaseModel):
    name: Annotated[str, Field(max_length=200)]


@router.post("/{person_id}/delete")
def delete_person(body: ConfirmIn, access: Owner, request: Request, db: Db):
    """Delete the person and everything about them. The name has to be typed in."""
    if name_key(body.name) != name_key(access.person.name):
        raise Problem(400, "name_differs")
    reports = list(db.scalars(select(Report.id).where(Report.person_id == access.person.id)))
    db.delete(access.person)
    activity.record(db, "person_deleted", actor=access.me.account.name)
    db.commit()
    for report_id in reports:
        files.remove(request.app.state.database.folder, report_id)
    home_files.tidy(db, request.app.state.database.folder)
    return {"ok": True}


def find_account(db: Session, name: str, own_id: str) -> Account:
    account = db.scalar(select(Account).where(Account.name_key == name_key(name),
                                              Account.blocked_at.is_(None)))
    if account is None:
        raise Problem(400, "account_unknown")
    if account.id == own_id:
        raise Problem(400, "account_own")
    return account


class ShareIn(BaseModel):
    name: Annotated[str, Field(max_length=200)]
    role: Literal["view", "edit"]


@router.post("/{person_id}/shares")
def share(body: ShareIn, access: Owner, db: Db):
    account = find_account(db, body.name, access.me.account.id)
    if any(one.account_id == account.id for one in access.person.shares):
        raise Problem(409, "already_shared")
    db.add(Share(person_id=access.person.id, account_id=account.id, role=body.role))
    activity.record(db, "shared", actor=access.me.account.name, target=account.name)
    db.commit()
    return {"ok": True}


class RoleIn(BaseModel):
    role: Literal["view", "edit"]


def find_share(access, account_id: str) -> Share:
    found = next((one for one in access.person.shares if one.account_id == account_id), None)
    if found is None:
        raise not_found()
    return found


@router.patch("/{person_id}/shares/{account_id}")
def change_share(account_id: str, body: RoleIn, access: Owner, request: Request, db: Db):
    find_share(access, account_id).role = body.role
    if body.role == "view":
        tasks.stop_for(db, account_id, access.person.id, tasks.EDITING)
    db.commit()
    home_files.tidy(db, request.app.state.database.folder)
    return {"ok": True}


@router.delete("/{person_id}/shares/{account_id}")
def end_share(account_id: str, access: Owner, request: Request, db: Db):
    found = find_share(access, account_id)
    target = found.account.name
    db.delete(found)
    tasks.stop_for(db, account_id, access.person.id)
    activity.record(db, "share_ended", actor=access.me.account.name, target=target)
    db.commit()
    home_files.tidy(db, request.app.state.database.folder)
    return {"ok": True}


@router.post("/{person_id}/leave")
def leave(access: Viewer, request: Request, db: Db):
    """Give up access that somebody else shared."""
    if access.role == "owner":
        raise Problem(400, "owner_cannot_leave")
    db.delete(find_share(access, access.me.account.id))
    tasks.stop_for(db, access.me.account.id, access.person.id)
    activity.record(db, "share_ended", actor=access.me.account.name, target=access.me.account.name)
    db.commit()
    home_files.tidy(db, request.app.state.database.folder)
    return {"ok": True}


class TransferIn(BaseModel):
    name: Annotated[str, Field(max_length=200)]
    keep: Literal["view", "edit"] | None = None


@router.post("/{person_id}/transfer")
def transfer(body: TransferIn, access: Owner, request: Request, db: Db):
    """Make another account the owner. The old owner keeps only what `keep` says."""
    account = find_account(db, body.name, access.me.account.id)
    person = access.person
    for one in list(person.shares):
        if one.account_id == account.id:
            person.shares.remove(one)
    person.owner_id = account.id
    if body.keep:
        db.add(Share(person_id=person.id, account_id=access.me.account.id, role=body.keep))
    if body.keep != "edit":
        tasks.stop_for(db, access.me.account.id, person.id,
                       tasks.EDITING if body.keep else None)
    activity.record(db, "transferred", actor=access.me.account.name, target=account.name)
    db.commit()
    home_files.tidy(db, request.app.state.database.folder)
    return {"ok": True}
