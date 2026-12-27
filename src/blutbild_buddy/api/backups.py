"""Backups. A file holds the results of everybody, so reading or using one needs the password."""

from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from blutbild_buddy import backup
from blutbild_buddy.access import Admin, Db
from blutbild_buddy.api.session import Password, confirm_password
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/admin/backups")


def _find(request: Request, name: str) -> Path:
    """Only what is in the folder: the name never becomes part of a path."""
    for one in backup.saved(request.app.state.database.folder):
        if one.name == name:
            return one
    raise not_found()


class ConfirmIn(BaseModel):
    password: Password


@router.get("")
def list_backups(me: Admin, request: Request):
    found = []
    for one in backup.saved(request.app.state.database.folder):
        try:
            found.append(backup.describe(one))
        except FileNotFoundError:
            continue  # deleted in this moment
    # Newest first. Within the same second, the name of the file knows better.
    found.sort(key=lambda one: (datetime.fromisoformat(one["created"]), one["name"]), reverse=True)
    return {"backups": found, "job": request.app.state.maintenance.job}


@router.post("")
def save(me: Admin, request: Request):
    request.app.state.maintenance.save(me.account.name)
    return {"ok": True}


@router.post("/upload")
def upload(me: Admin, request: Request, db: Db):
    """The body is the file itself."""
    actor = me.account.name
    db.rollback()  # copying a large file takes long
    try:
        file = backup.take_in(request.app.state.database.folder, request.state.upload)
    except backup.BackupError as error:
        raise Problem(507 if error.code == "disk_full" else 422, error.code) from error
    request.app.state.maintenance.note_done("backup_uploaded", actor)
    return {"name": file.name}


@router.post("/{name}/restore")
def restore(name: str, body: ConfirmIn, me: Admin, request: Request, db: Db):
    actor = me.account.name
    confirm_password(request, me, db, body.password)
    request.app.state.maintenance.restore(_find(request, name), actor)
    return {"ok": True}


@router.post("/{name}/download")
def allow_download(name: str, body: ConfirmIn, me: Admin, request: Request, db: Db):
    actor, sign_in = me.account.name, me.sign_in.id
    confirm_password(request, me, db, body.password)
    _find(request, name)
    maintenance = request.app.state.maintenance
    maintenance.note("backup_downloaded", actor)
    return {"ticket": maintenance.ticket(name, sign_in)}


@router.get("/{name}/file")
def download(name: str, me: Admin, request: Request, db: Db,
             ticket: Annotated[str, Query(max_length=100)] = ""):
    if not request.app.state.maintenance.admits(ticket, name, me.sign_in.id):
        raise not_found()
    db.rollback()  # a slow device must not hold on to an old state of the database
    return FileResponse(_find(request, name), filename=name, media_type="application/zip")


@router.delete("/{name}")
def delete(name: str, me: Admin, request: Request, db: Db):
    actor = me.account.name
    db.rollback()
    _find(request, name).unlink(missing_ok=True)
    request.app.state.maintenance.note_done("backup_deleted", actor)
    return {"ok": True}
