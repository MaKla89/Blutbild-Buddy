"""What admins do with accounts. Nothing here shows anyone's people or results."""

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from blutbild_buddy import activity, home_files, tasks
from blutbild_buddy.access import Admin, Db
from blutbild_buddy.api.session import Name, new_link
from blutbild_buddy.models import Account, Activity, Link, Person, SignIn, now
from blutbild_buddy.problems import Problem, not_found
from blutbild_buddy.security import name_key

router = APIRouter(prefix="/api/admin")

INVITE_DAYS = 7
RESET_DAYS = 1


@router.get("/accounts")
def list_accounts(me: Admin, db: Db):
    accounts = db.scalars(select(Account).order_by(Account.name_key))
    links = db.scalars(select(Link).where(Link.kind == "invite", Link.expires_at > now())
                       .order_by(Link.created_at))
    return {
        "accounts": [{"id": one.id, "name": one.name, "is_admin": one.is_admin,
                      "blocked": one.blocked_at is not None, "own": one.id == me.account.id,
                      "last_sign_in_at": one.last_sign_in_at} for one in accounts],
        "invitations": [{"id": link.id, "name": link.name, "is_admin": link.is_admin,
                         "expires_at": link.expires_at} for link in links],
    }


class InviteIn(BaseModel):
    name: Name
    is_admin: bool = False


@router.post("/invitations")
def invite(body: InviteIn, me: Admin, db: Db):
    key = name_key(body.name)
    waiting = db.scalars(select(Link).where(Link.kind == "invite", Link.expires_at > now()))
    if db.scalar(select(Account.id).where(Account.name_key == key)) or any(
            name_key(link.name) == key for link in waiting):
        raise Problem(409, "name_taken")
    token = new_link(db, "invite", body.name, INVITE_DAYS, is_admin=body.is_admin)
    activity.record(db, "invited", actor=me.account.name, target=body.name)
    db.commit()
    return {"token": token, "days": INVITE_DAYS}


@router.delete("/invitations/{link_id}")
def withdraw(link_id: str, me: Admin, db: Db):
    link = db.get(Link, link_id)
    if link is None or link.kind != "invite":
        raise not_found()
    activity.record(db, "invitation_withdrawn", actor=me.account.name, target=link.name)
    db.delete(link)
    db.commit()
    return {"ok": True}


def _other(db: Session, me, account_id: str) -> Account:
    """Another account than the own one, so that an admin always remains."""
    account = db.get(Account, account_id)
    if account is None:
        raise not_found()
    if account.id == me.account.id:
        raise Problem(400, "own_account")
    return account


def _keep_one_admin(db: Session) -> None:
    db.flush()
    if not db.scalar(select(func.count()).select_from(Account)
                     .where(Account.is_admin, Account.blocked_at.is_(None))):
        raise Problem(400, "last_admin")


class RoleIn(BaseModel):
    role: Literal["user", "admin"]


@router.put("/accounts/{account_id}/role")
def set_role(account_id: str, body: RoleIn, me: Admin, db: Db):
    account = _other(db, me, account_id)
    account.is_admin = body.role == "admin"
    if not account.is_admin:
        tasks.stop_for(db, account.id, None, tasks.FOR_ADMINS)
    _keep_one_admin(db)
    activity.record(db, "made_admin" if account.is_admin else "made_user",
                    actor=me.account.name, target=account.name)
    db.commit()
    return {"ok": True}


class BlockIn(BaseModel):
    blocked: bool


@router.put("/accounts/{account_id}/blocked")
def set_blocked(account_id: str, body: BlockIn, me: Admin, request: Request, db: Db):
    account = _other(db, me, account_id)
    account.blocked_at = now() if body.blocked else None
    if body.blocked:
        db.execute(delete(SignIn).where(SignIn.account_id == account.id))
        db.execute(delete(Link).where(Link.account_id == account.id))
        tasks.stop_all(db, account.id)
    _keep_one_admin(db)
    activity.record(db, "blocked" if body.blocked else "unblocked",
                    actor=me.account.name, target=account.name)
    db.commit()
    home_files.tidy(db, request.app.state.database.folder)
    return {"ok": True}


@router.post("/accounts/{account_id}/reset")
def reset_password(account_id: str, me: Admin, db: Db):
    """A link for a new password. The old one works until the link is used."""
    account = _other(db, me, account_id)
    if account.blocked_at is not None:
        raise Problem(400, "account_blocked")
    token = new_link(db, "reset", account.name, RESET_DAYS, account_id=account.id)
    account.reset_notice_at = now()
    activity.record(db, "reset_link", actor=me.account.name, target=account.name)
    db.commit()
    return {"token": token, "days": RESET_DAYS}


@router.delete("/accounts/{account_id}")
def delete_account(account_id: str, me: Admin, request: Request, db: Db):
    account = _other(db, me, account_id)
    if db.scalar(select(Person.id).where(Person.owner_id == account.id).limit(1)):
        raise Problem(400, "owns_people")
    name = account.name
    tasks.end_all(db, account.id)
    db.delete(account)
    _keep_one_admin(db)
    activity.record(db, "account_deleted", actor=me.account.name, target=name)
    db.commit()
    home_files.tidy(db, request.app.state.database.folder)
    return {"ok": True}


@router.get("/activity")
def list_activity(me: Admin, db: Db, request: Request, before: int | None = None):
    query = select(Activity).order_by(Activity.id.desc()).limit(51)
    if before is not None:
        query = query.where(Activity.id < before)
    rows = list(db.scalars(query))
    return {"entries": [{"id": one.id, "at": one.at, "actor": one.actor, "action": one.action,
                         "target": one.target} for one in rows[:50]], "more": len(rows) > 50}
