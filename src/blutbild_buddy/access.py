"""Who may do what. Every address of the server uses exactly one of these rules.

tests/test_access.py goes through all addresses and fails if one has no rule.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from blutbild_buddy.models import Account, Person, Share, SignIn, now
from blutbild_buddy.problems import Problem, not_allowed, not_found
from blutbild_buddy.security import token_hash

COOKIE = "bb_session"
IDLE = timedelta(days=30)
LONGEST = timedelta(days=180)
# "Last used" is written at most this often, to spare the disk.
TOUCH = timedelta(minutes=30)


def _session(request: Request) -> Iterator[Session]:
    database = request.app.state.database
    changes = request.method not in ("GET", "HEAD")
    with database.write() if changes else database.read() as session:
        yield session


Db = Annotated[Session, Depends(_session)]


def public() -> None:
    """Open to everyone who can reach the server."""


@dataclass(frozen=True)
class Me:
    account: Account
    sign_in: SignIn


def _find(db: Session, token: str | None) -> Me | None:
    row = db.execute(
        select(SignIn, Account)
        .join(Account, Account.id == SignIn.account_id)
        .where(SignIn.token_hash == token_hash(token))
    ).first() if token else None
    if row is None:
        return None
    sign_in, account = row
    moment = now()
    if (
        account.blocked_at is not None
        or moment - sign_in.last_used_at > IDLE
        or moment - sign_in.created_at > LONGEST
    ):
        return None
    return Me(account, sign_in)


def is_signed_in(db: Session, token: str | None, as_admin: bool = False) -> bool:
    me = _find(db, token)
    return me is not None and (me.account.is_admin or not as_admin)


def signed_in(request: Request, db: Db) -> Me:
    me = _find(db, request.cookies.get(COOKIE))
    if me is None:
        raise Problem(401, "signed_out")
    if now() - me.sign_in.last_used_at > TOUCH:
        request.state.touch = me.sign_in.id
    return me


CurrentMe = Annotated[Me, Depends(signed_in)]


def admin(me: CurrentMe) -> Me:
    if not me.account.is_admin:
        raise not_found()
    return me


@dataclass(frozen=True)
class Access:
    me: Me
    person: Person
    role: str  # owner, edit, view


def role_for(person: Person, account_id: str) -> str | None:
    if person.owner_id == account_id:
        return "owner"
    return next((share.role for share in person.shares if share.account_id == account_id), None)


def _person(db: Session, me: Me, person_id: str, allowed: tuple[str, ...]) -> Access:
    person = db.scalar(
        select(Person)
        .where(Person.id == person_id)
        .options(joinedload(Person.owner), selectinload(Person.shares).joinedload(Share.account))
    ) if len(person_id) <= 16 else None
    role = role_for(person, me.account.id) if person else None
    # Being an admin gives no access to anyone's results.
    if person is None or role is None:
        raise not_found()
    if role not in allowed:
        raise not_allowed()
    return Access(me, person, role)


def can_view(person_id: str, me: CurrentMe, db: Db) -> Access:
    return _person(db, me, person_id, ("owner", "edit", "view"))


def can_edit(person_id: str, me: CurrentMe, db: Db) -> Access:
    return _person(db, me, person_id, ("owner", "edit"))


def owner(person_id: str, me: CurrentMe, db: Db) -> Access:
    return _person(db, me, person_id, ("owner",))


RULES = (public, signed_in, admin, can_view, can_edit, owner)

Public = Depends(public)
Admin = Annotated[Me, Depends(admin)]
Viewer = Annotated[Access, Depends(can_view)]
Editor = Annotated[Access, Depends(can_edit)]
Owner = Annotated[Access, Depends(owner)]
