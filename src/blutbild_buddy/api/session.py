"""First launch, signing in and out, and links that work once."""

import re
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from blutbild_buddy import __version__, activity, units
from blutbild_buddy.access import COOKIE, LONGEST, CurrentMe, Db, Me, Public
from blutbild_buddy.models import Account, Link, SignIn, now
from blutbild_buddy.problems import Problem, not_found
from blutbild_buddy.security import (
    MAX_PASSWORD,
    hash_password,
    name_key,
    new_token,
    password_problem,
    token_hash,
)

router = APIRouter(prefix="/api")

PRINTABLE = r"^[^\x00-\x1f\x7f]+$"
Name = Annotated[str, StringConstraints(
    strip_whitespace=True, min_length=1, max_length=60, pattern=PRINTABLE)]
Password = Annotated[str, Field(max_length=MAX_PASSWORD * 2)]
Token = Annotated[str, Field(max_length=100)]


def is_https(request: Request) -> bool:
    """Also behind a proxy. Whoever fakes the header only locks out themselves."""
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    return (forwarded or request.url.scheme) == "https"


def device_name(user_agent: str) -> str:
    """A short name such as 'Firefox, Windows' instead of the whole text."""
    browsers = (("Edg", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("FxiOS", "Firefox"),
                ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))
    systems = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
               ("Windows", "Windows"), ("Mac OS", "Mac"), ("CrOS", "ChromeOS"), ("Linux", "Linux"))
    found = [next((label for sign, label in signs if sign in user_agent), None)
             for signs in (browsers, systems)]
    return ", ".join(filter(None, found))


def start_session(db: Session, request: Request, response: Response, account: Account) -> None:
    token = new_token()
    moment = now()
    db.execute(delete(SignIn).where(SignIn.created_at < moment - LONGEST))
    db.add(SignIn(token_hash=token_hash(token), account_id=account.id,
                  device=device_name(request.headers.get("user-agent", ""))))
    account.last_sign_in_at = moment
    response.set_cookie(
        COOKIE, token, max_age=int(LONGEST.total_seconds()), path="/",
        httponly=True, samesite="strict", secure=is_https(request),
    )


def check_new_password(password: str, name: str) -> None:
    problem = password_problem(password, name)
    if problem:
        raise Problem(400, problem)


def add_account(db: Session, name: str, password_hash: str, is_admin: bool) -> Account:
    account = Account(name=name, name_key=name_key(name), password_hash=password_hash,
                      is_admin=is_admin)
    db.add(account)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise Problem(409, "name_taken") from None
    return account


def has_accounts(db: Session) -> bool:
    return db.scalar(select(func.count()).select_from(Account)) > 0


@router.get("/health", dependencies=[Public])
def health(db: Db):
    db.scalar(select(func.count()).select_from(Account))
    return {"ok": True}


class SetupIn(BaseModel):
    code: Annotated[str, Field(max_length=40)]
    name: Name
    password: Password


@router.get("/start", dependencies=[Public])
def start(db: Db):
    """What the interface needs before anyone is signed in."""
    return {"setup": not has_accounts(db)}


@router.post("/setup", dependencies=[Public])
def setup(body: SetupIn, request: Request, response: Response):
    state = request.app.state
    given = re.sub(r"[^A-Z0-9]", "", body.code.upper())
    expected = (state.setup_code or "").replace("-", "")
    # Slowed down like a password, so that the code cannot be guessed.
    if not state.passwords.run("\0setup", lambda: bool(expected) and given == expected):
        raise Problem(400, "setup_code_wrong")
    check_new_password(body.password, body.name)
    hashed = hash_password(body.password)
    with state.database.write() as db:
        if has_accounts(db):
            raise not_found()
        account = add_account(db, body.name, hashed, is_admin=True)
        start_session(db, request, response, account)
        activity.record(db, "setup", actor=account.name)
        db.commit()
    state.setup_code = None
    return {"ok": True}


class SignInIn(BaseModel):
    name: Annotated[str, Field(max_length=200)]
    password: Password


@router.post("/sign-in", dependencies=[Public])
def sign_in(body: SignInIn, request: Request, response: Response):
    state = request.app.state
    key = name_key(body.name)
    # The check takes long, so no transaction is open meanwhile.
    with state.database.read() as db:
        found = db.scalar(select(Account).where(Account.name_key == key))
    if not state.passwords.verify(key, found.password_hash if found else None, body.password):
        if found and state.passwords.failures(key) == state.passwords.FREE_ATTEMPTS:
            with state.database.write() as db:
                activity.record(db, "sign_in_failed", target=found.name)
                db.commit()
        raise Problem(400, "sign_in_wrong")
    with state.database.write() as db:
        account = db.get(Account, found.id)
        if account is None or account.password_hash != found.password_hash:
            raise Problem(400, "sign_in_wrong")
        if account.blocked_at is not None:
            raise Problem(400, "account_blocked")
        start_session(db, request, response, account)
        db.commit()
    return {"ok": True}


@router.post("/sign-out")
def sign_out(me: CurrentMe, db: Db, response: Response):
    db.delete(me.sign_in)
    db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


class TokenIn(BaseModel):
    token: Token


class UseLinkIn(TokenIn):
    password: Password


def find_link(db: Session, token: str) -> Link:
    link = db.scalar(select(Link).where(Link.token_hash == token_hash(token)))
    if link is None or link.expires_at <= now():
        raise Problem(404, "link_invalid")
    return link


@router.post("/links/check", dependencies=[Public])
def check_link(body: TokenIn, db: Db):
    link = find_link(db, body.token)
    return {"kind": link.kind, "name": link.name}


@router.post("/links/use", dependencies=[Public])
def use_link(body: UseLinkIn, request: Request, response: Response):
    database = request.app.state.database
    with database.read() as db:
        name = find_link(db, body.token).name
    check_new_password(body.password, name)
    hashed = hash_password(body.password)
    with database.write() as db:
        link = find_link(db, body.token)  # again: it works only once
        if link.kind == "invite":
            account = add_account(db, link.name, hashed, is_admin=link.is_admin)
            activity.record(db, "invitation_used", actor=account.name)
            db.delete(link)
        else:
            account = db.get(Account, link.account_id)
            if account.blocked_at is not None:
                raise Problem(404, "link_invalid")
            set_password(db, account, hashed)
            activity.record(db, "reset_used", actor=account.name)
        start_session(db, request, response, account)
        db.commit()
    return {"ok": True}


def set_password(db: Session, account: Account, hashed: str, keep: str | None = None) -> None:
    """Set the password, sign out every device except `keep`, and end open reset links."""
    account.password_hash = hashed
    account.password_changed_at = now()
    db.execute(delete(SignIn).where(SignIn.account_id == account.id, SignIn.id != (keep or "")))
    db.execute(delete(Link).where(Link.account_id == account.id))


@router.get("/me")
def me(me: CurrentMe):
    account = me.account
    return {
        "id": account.id, "name": account.name, "is_admin": account.is_admin,
        "language": account.language, "theme": account.theme,
        "units": account.units or {},
        "password_changed_at": account.password_changed_at,
        "reset_notice_at": account.reset_notice_at, "version": __version__,
    }


class MeIn(BaseModel):
    name: Name | None = None
    language: Literal["de", "en"] | None = None
    theme: Literal["dark", "light"] | None = None


@router.patch("/me")
def change_me(body: MeIn, me: CurrentMe, db: Db):
    changes = body.model_dump(exclude_unset=True)
    account = me.account
    if "name" in changes:
        if body.name is None:
            raise Problem(422, "invalid", fields=["name"])
        old = account.name
        account.name, account.name_key = body.name, name_key(body.name)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise Problem(409, "name_taken") from None
        if old != account.name:
            activity.record(db, "renamed", actor=old, target=account.name)
    for field in ("language", "theme"):
        if field in changes:
            setattr(account, field, changes[field])
    db.commit()
    return {"ok": True}


class UnitIn(BaseModel):
    marker_id: Annotated[str, Field(max_length=60)]
    unit: Annotated[str, Field(max_length=40)] | None  # None: as printed


@router.put("/me/units")
def choose_unit(body: UnitIn, request: Request, me: CurrentMe, db: Db):
    """The unit in which this account sees a marker, and those that are compared with it."""
    knowledge = request.app.state.knowledge.knowledge(db)
    marker = knowledge.markers.get(body.marker_id)
    if marker is None:
        raise Problem(422, "invalid", fields=["marker_id"])
    if body.unit is not None and body.unit not in units.choices(knowledge, marker):
        raise Problem(422, "invalid", fields=["unit"])
    group = units.family(marker.id)
    rest = {key: unit for key, unit in (me.account.units or {}).items() if key not in group}
    me.account.units = rest | ({} if body.unit is None else dict.fromkeys(group, body.unit))
    db.commit()
    return {"ok": True}


@router.post("/me/notice-seen")
def notice_seen(me: CurrentMe, db: Db):
    me.account.reset_notice_at = None
    db.commit()
    return {"ok": True}


class PasswordIn(BaseModel):
    current: Password
    new: Password


def confirm_password(request: Request, me: Me, db: Db, password: str) -> None:
    """Ends the transaction of the request, because the check takes long."""
    key, stored = me.account.name_key, me.account.password_hash
    db.rollback()
    if not request.app.state.passwords.verify(key, stored, password):
        raise Problem(400, "password_wrong")


@router.post("/me/password")
def change_password(body: PasswordIn, request: Request, me: CurrentMe, db: Db):
    account_id, sign_in_id = me.account.id, me.sign_in.id
    stored, name = me.account.password_hash, me.account.name
    confirm_password(request, me, db, body.current)
    check_new_password(body.new, name)
    hashed = hash_password(body.new)
    with request.app.state.database.write() as fresh:
        account = fresh.get(Account, account_id)
        if account is None or account.password_hash != stored:
            raise Problem(400, "password_wrong")
        set_password(fresh, account, hashed, keep=sign_in_id)
        activity.record(fresh, "password_changed", actor=account.name)
        fresh.commit()
    return {"ok": True}


@router.get("/me/devices")
def devices(me: CurrentMe, db: Db):
    rows = db.scalars(select(SignIn).where(SignIn.account_id == me.account.id)
                      .order_by(SignIn.last_used_at.desc()))
    return [{"id": row.id, "device": row.device, "last_used_at": row.last_used_at,
             "current": row.id == me.sign_in.id} for row in rows]


@router.delete("/me/devices/{device_id}")
def sign_out_device(device_id: str, me: CurrentMe, db: Db):
    done = db.execute(delete(SignIn).where(SignIn.id == device_id,
                                           SignIn.account_id == me.account.id))
    if done.rowcount == 0:
        raise not_found()
    db.commit()
    return {"ok": True}


def new_link(db: Session, kind: str, name: str, days: int, *, is_admin: bool = False,
             account_id: str | None = None) -> str:
    token = new_token()
    db.execute(delete(Link).where(Link.expires_at <= now()))
    if account_id:
        db.execute(delete(Link).where(Link.account_id == account_id))
    db.add(Link(token_hash=token_hash(token), kind=kind, name=name, is_admin=is_admin,
                account_id=account_id, expires_at=now() + timedelta(days=days)))
    return token
