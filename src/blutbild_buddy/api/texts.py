"""Texts by the language model, the assistant, and the user's own tasks."""

from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import AfterValidator, BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from blutbild_buddy import home_files, records, settings, tasks, texts, topic
from blutbild_buddy.access import CurrentMe, Db, Editor, Viewer
from blutbild_buddy.models import Conversation, Message, Person, Share, Task, now
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api")
Language = Literal["de", "en"]


def _out(one, current: str | None) -> dict:
    """`current` are the facts that the text would be written from now."""
    return {"kind": one.kind, "key": one.key, "content": one.content, "model": one.model,
            "created_at": one.created_at,
            "outdated": current is None or texts.basis(current) != one.basis}


def _start(db: Session, request: Request, me, person_id: str | None, items: list, language: str):
    """One text comes before batches. What is being written already is left out."""
    if not settings.load_model(db).ready:
        raise Problem(409, "not_configured")
    where = Task.person_id.is_(None) if person_id is None else Task.person_id == person_id
    busy = {tuple(item) for task in db.scalars(select(Task).where(
        where, Task.kind == "texts", Task.state.in_(tasks.ACTIVE)))
        if task.payload.get("language") == language for item in task.payload.get("items", ())}
    items = [list(one) for one in items if tuple(one) not in busy]
    if not items:
        raise Problem(409, "nothing_to_write")
    single = len(items) == 1
    task = tasks.add(db, "texts", me.account.id, person_id,
                     payload={"items": items, "language": language},
                     priority=tasks.SOON if single else tasks.LATER, total=len(items))
    db.commit()
    request.app.state.worker.wake()
    return {"task": task.id, "count": len(items)}


@router.get("/people/{person_id}/texts")
def person_texts(access: Viewer, request: Request, db: Db, language: Language = "en"):
    knowledge = request.app.state.knowledge.knowledge(db)
    about = texts.facts_of(db, access.person, knowledge, language)
    saved = texts.saved(db, access.person.id, language)
    wanted = about.everything(texts.KINDS)
    found = [_out(one, about.about(*key)) for key, one in saved.items()]
    current = {(one["kind"], one["key"]) for one in found if not one["outdated"]}
    # Old texts about something that is gone are not shown any more. Nor is an old warning about
    # what a doctor has clarified since.
    settled = {("risk", one.key) for one in about.assessment.settled}
    shown = (set(wanted) - settled) | current
    return {"texts": [one for one in found if (one["kind"], one["key"]) in shown & set(wanted)],
            "missing": [{"kind": kind, "key": key} for kind, key in wanted
                        if (kind, key) not in current]}


class WriteIn(BaseModel):
    language: Language
    kinds: Annotated[list[Literal["interpretation", "area", "risk", "overall", "holistic"]],
                     Field(min_length=1, max_length=5)]
    key: Annotated[str, Field(max_length=80)] | None = None  # just this one
    only_needed: bool = True


@router.post("/people/{person_id}/texts")
def write_person_texts(body: WriteIn, access: Editor, request: Request, db: Db):
    about = texts.facts_of(db, access.person, request.app.state.knowledge.knowledge(db),
                           body.language)
    items = about.everything(body.kinds)
    if body.key is not None:
        items = [one for one in items if one[1] == body.key]
        if not items:
            raise not_found()
    elif body.only_needed:
        saved = texts.saved(db, access.person.id, body.language)
        items = [one for one in items if one not in saved
                 or saved[one].basis != texts.basis(about.about(*one))]
    return _start(db, request, access.me, access.person.id, items, body.language)


@router.get("/explanations")
def explanations(request: Request, me: CurrentMe, db: Db, language: Language = "en"):
    """Shared by everybody. They contain nothing about any person."""
    knowledge = request.app.state.knowledge.knowledge(db)
    return [_out(one, texts.marker_facts(knowledge, key, language))
            for (_kind, key), one in texts.saved(db, None, language).items()
            if key in knowledge.markers]


class ExplainIn(BaseModel):
    language: Language
    markers: Annotated[list[Annotated[str, Field(max_length=60)]],
                       Field(min_length=1, max_length=2000)]
    only_needed: bool = True


@router.post("/explanations")
def write_explanations(body: ExplainIn, request: Request, me: CurrentMe, db: Db):
    """Everybody can write a missing one. Changing what others read is for admins."""
    knowledge = request.app.state.knowledge.knowledge(db)
    saved = texts.saved(db, None, body.language)
    items = []
    for marker_id in dict.fromkeys(body.markers):
        if marker_id not in knowledge.markers:
            raise Problem(422, "invalid", fields=["markers"])
        old = saved.get(("explanation", marker_id))
        if old is not None and not me.account.is_admin:
            continue
        facts = texts.marker_facts(knowledge, marker_id, body.language)
        if old is None or not body.only_needed or old.basis != texts.basis(facts):
            items.append(("explanation", marker_id))
    return _start(db, request, me, None, items, body.language)


# The assistant

Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
                     AfterValidator(lambda one: records.clean(one) or one)]


class AskIn(BaseModel):
    text: Question
    language: Language


class AboutIn(BaseModel):
    kind: Literal["risk", "holistic"]
    key: Annotated[str, Field(max_length=80)] = ""


class ConversationIn(AskIn):
    areas: Annotated[list[Annotated[str, Field(max_length=60)]], Field(max_length=50)] = []
    about: AboutIn | None = None  # where the person began it. It then knows all areas


def _conversation(db: Session, access, conversation_id: str) -> Conversation:
    """Only the account that wrote it, not even the owner of the person."""
    found = db.get(Conversation, conversation_id)
    if found is None or (found.person_id, found.account_id) != (
            access.person.id, access.me.account.id):
        raise not_found()
    return found


def _about(one: Conversation) -> dict | None:
    return one.topic and {"kind": one.topic["kind"], "key": one.topic["key"]}


def _ask(db: Session, request: Request, access, conversation: Conversation, body: AskIn) -> None:
    if not settings.load_model(db).ready:
        raise Problem(409, "not_configured")
    db.add(Message(conversation_id=conversation.id, role="user", text=body.text))
    db.flush()
    _answer(db, access, conversation, body.language)
    conversation.updated_at = now()


def _answer(db: Session, access, conversation: Conversation, language: str) -> None:
    message = Message(conversation_id=conversation.id, role="assistant")
    db.add(message)
    db.flush()
    task = tasks.add(db, "question", access.me.account.id, access.person.id,
                     payload={"message": message.id, "language": language}, priority=tasks.SOON)
    message.task_id = task.id


@router.get("/people/{person_id}/conversations")
def list_conversations(access: Viewer, db: Db):
    rows = db.scalars(select(Conversation).where(
        Conversation.person_id == access.person.id,
        Conversation.account_id == access.me.account.id).order_by(Conversation.updated_at.desc()))
    return [{"id": one.id, "title": one.title, "areas": one.areas, "about": _about(one),
             "updated_at": one.updated_at}
            for one in rows]


@router.post("/people/{person_id}/conversations")
def start_conversation(body: ConversationIn, access: Viewer, request: Request, db: Db):
    knowledge = request.app.state.knowledge.knowledge(db)
    if not set(body.areas) <= set(knowledge.areas):
        raise Problem(422, "invalid", fields=["areas"])
    began = None
    if body.about:
        if body.areas:
            raise Problem(422, "invalid", fields=["areas"])
        began = topic.begin(db, texts.facts_of(db, access.person, knowledge, body.language),
                            body.about.kind, body.about.key)
        if began is None:
            raise not_found()
    title = " ".join(body.text.split())
    conversation = Conversation(account_id=access.me.account.id, person_id=access.person.id,
                                title=title if len(title) <= 80 else title[:79] + "…",
                                areas=body.areas, topic=began)
    db.add(conversation)
    db.flush()
    _ask(db, request, access, conversation, body)
    db.commit()
    request.app.state.worker.wake()
    return {"id": conversation.id}


@router.get("/people/{person_id}/conversations/{conversation_id}")
def get_conversation(conversation_id: str, access: Viewer, db: Db):
    conversation = _conversation(db, access, conversation_id)
    messages = list(db.scalars(select(Message).where(
        Message.conversation_id == conversation.id).order_by(Message.id)))
    active = {one.id: one for one in db.scalars(select(Task).where(
        Task.id.in_([one.task_id for one in messages if one.task_id and not one.text])))}

    def out(one: Message) -> dict:
        task = active.get(one.task_id)
        return {"id": one.id, "role": one.role, "text": one.text, "sources": one.sources or [],
                "suggestions": (one.suggestions or []) if access.role != "view" else [],
                "forgotten": one.forgotten,
                "created_at": one.created_at,
                "state": "done" if one.text else task.state if task else "failed",
                "error": task.error if task else None, "task_id": one.task_id}

    return {"id": conversation.id, "title": conversation.title, "areas": conversation.areas,
            "about": _about(conversation),
            "messages": [out(one) for one in messages]}


@router.post("/people/{person_id}/conversations/{conversation_id}")
def ask(conversation_id: str, body: AskIn, access: Viewer, request: Request, db: Db):
    conversation = _conversation(db, access, conversation_id)
    _drop_unanswered(db, conversation, "still_writing")
    _ask(db, request, access, conversation, body)
    db.commit()
    request.app.state.worker.wake()
    return {"ok": True}


def _drop_unanswered(db: Session, conversation: Conversation, refusal: str) -> Message | None:
    """An empty answer of an earlier attempt. The question before it stays."""
    last = db.scalar(select(Message).where(Message.conversation_id == conversation.id)
                     .order_by(Message.id.desc()).limit(1))
    if last is None or last.role != "assistant" or last.text:
        return None
    task = db.get(Task, last.task_id) if last.task_id else None
    if task is not None and task.state in tasks.ACTIVE:
        raise Problem(409, refusal)
    db.delete(last)
    return last


class AgainIn(BaseModel):
    language: Language


@router.post("/people/{person_id}/conversations/{conversation_id}/again")
def ask_again(conversation_id: str, body: AgainIn, access: Viewer, request: Request, db: Db):
    conversation = _conversation(db, access, conversation_id)
    if _drop_unanswered(db, conversation, "still_writing") is None:
        raise Problem(409, "nothing_to_write")
    db.flush()
    _answer(db, access, conversation, body.language)
    db.commit()
    request.app.state.worker.wake()
    return {"ok": True}


class DecidedIn(BaseModel):
    state: Literal["done", "declined"]
    # Those that the person has chosen, if there were several.
    results: Annotated[list[Annotated[str, Field(max_length=16)]], Field(max_length=300)] = []


@router.put("/people/{person_id}/conversations/{conversation_id}/messages/{message_id}"
            "/suggestions/{number}")
def decide(conversation_id: str, message_id: int, number: int, body: DecidedIn, access: Editor,
           db: Db):
    """Only remembers it below the answer. The change itself is made like on the normal pages."""
    conversation = _conversation(db, access, conversation_id)
    message = db.get(Message, message_id)
    if message is None or message.conversation_id != conversation.id:
        raise not_found()
    all_of_them = list(message.suggestions or ())
    if not 0 <= number < len(all_of_them) or all_of_them[number]["state"] != "open":
        raise not_found()
    one = all_of_them[number]
    if not set(body.results) <= set(one.get("results", ())):
        raise Problem(422, "invalid", fields=["results"])
    all_of_them[number] = one | {"state": body.state, "chosen": body.results}
    message.suggestions = all_of_them
    db.commit()
    return {"ok": True}


@router.delete("/people/{person_id}/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, access: Viewer, db: Db):
    conversation = _conversation(db, access, conversation_id)
    for message in db.scalars(select(Message).where(Message.conversation_id == conversation.id)):
        task = db.get(Task, message.task_id) if message.task_id else None
        if (task is not None and task.state in tasks.ACTIVE
                and task.payload.get("message") == message.id
                and (task.account_id, task.person_id)
                == (conversation.account_id, conversation.person_id)):
            tasks.stop(db, task)
    db.delete(conversation)
    db.commit()
    return {"ok": True}


# Tasks

RECENT = 20


@router.get("/tasks")
def my_tasks(me: CurrentMe, db: Db):
    """Only about people that the account can still see. The outcome names their results."""
    shared = select(Share.person_id).where(Share.account_id == me.account.id)
    names = {one.id: one.name for one in db.scalars(select(Person).where(
        (Person.owner_id == me.account.id) | Person.id.in_(shared)))}
    rows = list(db.scalars(select(Task).where(
        Task.account_id == me.account.id, Task.person_id.is_(None) | Task.person_id.in_(names))
        .order_by(Task.finished_at.is_not(None), Task.created_at.desc()).limit(RECENT)))
    return {"tasks": [tasks.out(one, names.get(one.person_id)) for one in rows],
            "model": settings.load_model(db).ready}


@router.post("/tasks/try")
def try_now(me: CurrentMe, request: Request, db: Db):
    """Look for the language model at once, without retrying anybody else's work."""
    people = db.scalars(select(Person.id).where(
        (Person.owner_id == me.account.id) | Person.id.in_(
            select(Share.person_id).where(Share.account_id == me.account.id)))).all()
    tasks.try_now(db, me.account.id, people)
    db.commit()
    request.app.state.worker.wake()
    return {"ok": True}


@router.post("/tasks/{task_id}/stop")
def stop_task(task_id: str, me: CurrentMe, request: Request, db: Db):
    task = db.get(Task, task_id)
    if task is None or (task.account_id != me.account.id and not me.account.is_admin):
        raise not_found()
    tasks.stop(db, task)
    db.commit()
    home_files.tidy(db, request.app.state.database.folder)
    return {"ok": True}
