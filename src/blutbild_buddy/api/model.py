"""Admins set up the language model and see all background tasks."""

from dataclasses import replace
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from blutbild_buddy import activity, efforts, llm, settings, tasks
from blutbild_buddy.access import Admin, Db
from blutbild_buddy.models import Account, Task
from blutbild_buddy.problems import Problem

router = APIRouter(prefix="/api/admin")
RECENT = 50


def _last(db: Session, kind: str) -> dict | None:
    task = db.scalar(select(Task).where(Task.kind == kind).order_by(
        Task.created_at.desc()).limit(1))
    return tasks.out(task) if task else None


@router.get("/model")
def get_model(me: Admin, db: Db):
    now = settings.load_model(db)
    return {
        "program": now.program, "url": now.url, "has_key": bool(now.key), "model": now.model,
        "text_model": now.text_model, "context": now.context,
        "context_found": now.context_found, "effort": now.effort,
        "silence_minutes": now.silence_minutes,
        "read_twice": now.read_twice, "tested": now.tested, "answers": now.answers,
        "cloud": settings.is_cloud(now.url), "cloud_confirmed": now.cloud_confirmed,
        "test": _last(db, "test"), "comparison": _last(db, "compare"),
    }


Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


class ModelIn(BaseModel):
    program: Literal["basalt", "llama_cpp", "ollama", "lm_studio", "vllm", "other"] = "other"
    url: Annotated[Short, Field(pattern=r"^$|^(https?://)?[^\s/?#@]+(/[^\s?#@]*)?$")] = ""
    # None: keep the saved one. Empty: none.
    key: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500,
                                          pattern=r"^[\x21-\x7e]*$")] | None = None
    model: Short = ""
    text_model: Short = ""
    context: Literal[0] | Annotated[int, Field(ge=2048, le=10_000_000)] = 0
    effort: Literal["", *efforts.HIGHEST_FIRST] = ""
    silence_minutes: Annotated[int, Field(ge=1, le=120)] = 10
    read_twice: bool = False
    cloud_confirmed: bool = False


@router.put("/model")
def save_model(body: ModelIn, me: Admin, request: Request, db: Db):
    old = settings.load_model(db)
    folder = request.app.state.database.folder
    fields = body.model_dump(exclude={"url", "key", "cloud_confirmed"})
    new = settings.with_url(replace(old, **fields), body.url)
    moved = new.url != old.url
    if body.key is not None:
        new = replace(new, key=settings.encrypt(folder, body.key))
    elif moved and old.url:
        # The key belongs to the old address. It must not be sent somewhere else.
        new = replace(new, key="")
    if settings.is_cloud(new.url) and not body.cloud_confirmed:
        raise Problem(409, "cloud_unconfirmed")
    new = replace(new, cloud_confirmed=settings.is_cloud(new.url))
    if moved or new.model != old.model:
        new = replace(new, tested=False, answers="schema")
    if moved or (new.model, new.text_model) != (old.model, old.text_model):
        new = replace(new, context_found=0)
    settings.save_model(db, folder, new)
    activity.record(db, "model_changed", actor=me.account.name)
    tasks.try_now(db)
    db.commit()
    request.app.state.worker.wake()
    return {"ok": True}


@router.get("/model/list")
def list_models(me: Admin, request: Request, db: Db):
    """What the saved server offers. `efforts` is None if it does not say them."""
    now = settings.load_model(db)
    db.rollback()  # the server may take some seconds
    if not now.url or (settings.is_cloud(now.url) and not now.cloud_confirmed):
        raise Problem(409, "not_configured")
    client = llm.Client(now.url, settings.decrypt(request.app.state.database.folder, now.key),
                        silence=10)
    try:
        names = client.models()
        said = client.efforts()
    except llm.ModelError as error:
        raise Problem(502, "model_list", reason=error.code) from error
    return [{"id": name, "efforts": said[name].levels if name in said else None,
             "default_effort": said[name].default if name in said else ""} for name in names]


def _start(db: Session, request: Request, me, kind: str, payload: dict, total=None) -> dict:
    if not settings.load_model(db).ready:
        raise Problem(409, "not_configured")
    for old in db.scalars(select(Task).where(Task.kind == kind, Task.state.in_(tasks.ACTIVE))):
        tasks.stop(db, old)
    task = tasks.add(db, kind, me.account.id, payload=payload, priority=tasks.SOON, total=total)
    db.commit()
    request.app.state.worker.wake()
    return {"task": task.id}


@router.post("/model/test")
def test_model(me: Admin, request: Request, db: Db):
    return _start(db, request, me, "test", {})


class CompareIn(BaseModel):
    models: Annotated[list[Annotated[Short, StringConstraints(min_length=1)]],
                      Field(min_length=1, max_length=10)]


@router.post("/model/compare")
def compare_models(body: CompareIn, me: Admin, request: Request, db: Db):
    models = list(dict.fromkeys(body.models))
    return _start(db, request, me, "compare", {"models": models}, len(models))


@router.get("/tasks")
def all_tasks(me: Admin, db: Db):
    """What the server is doing, and for whom. Not for which person."""
    rows = db.execute(select(Task, Account.name).join(Account, Account.id == Task.account_id)
                      .order_by(Task.finished_at.is_not(None), Task.created_at.desc())
                      .limit(RECENT))
    hidden = {"person_id": None, "report_id": None, "outcome": None, "items": None}
    return [tasks.out(task) | hidden | {"account": name} for task, name in rows]
