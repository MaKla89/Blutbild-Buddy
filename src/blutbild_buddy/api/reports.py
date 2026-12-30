"""Reports: upload, reading, review and import."""

import hashlib
from datetime import date
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from blutbild_buddy import bloodgas, extract, files, home_pages, places, records, review, tasks
from blutbild_buddy.access import Db, Editor, Viewer
from blutbild_buddy.api.fields import Day, Note, Short, Time, file_name
from blutbild_buddy.api.results import FindingIn, finding_fields
from blutbild_buddy.knowledge import names
from blutbild_buddy.models import Check, Entry, Finding, Person, Report, Result, Task
from blutbild_buddy.problems import Problem, not_found

router = APIRouter(prefix="/api/people/{person_id}/reports")
READING = 3  # priority: after questions to the assistant, before batches


def find(db: Session, person: Person, report_id: str) -> Report:
    report = db.get(Report, report_id)
    if report is None or report.person_id != person.id:
        raise not_found()
    return report


def _entries(db: Session, report: Report) -> list[Entry]:
    return list(db.scalars(select(Entry).where(Entry.report_id == report.id)
                           .order_by(Entry.page, Entry.position, Entry.id)))


def _active(db: Session, report: Report) -> Task | None:
    return db.scalar(select(Task).where(Task.report_id == report.id, Task.state.in_(tasks.ACTIVE))
                     .limit(1))


def _task(db: Session, report: Report) -> Task | None:
    return db.scalar(select(Task).where(Task.report_id == report.id)
                     .order_by(Task.created_at.desc(), Task.id).limit(1))


def report_out(report: Report, entries: list[Entry], task: Task | None, results: int,
               marked: int) -> dict:
    """`marked`: how many of the results no person has confirmed."""
    return {
        "id": report.id, "file_name": report.file_name, "kind": report.kind, "size": report.size,
        "pages": report.pages, "state": report.state, "error": report.error, "date": report.date,
        "date_source": report.date_source, "lab": report.lab, "created_at": report.created_at,
        "created_by": report.created_by, "imported_at": report.imported_at,
        "imported_by": report.imported_by, "entries": len(entries),
        "open": review.open_questions(report, entries) if report.state == "review" else 0,
        "results": results,
        # After an AI review, or accepted without checking: what counts, although no person has
        # confirmed it.
        "live": review.is_live(report),
        # The imports of readings from home that the file seems to belong to.
        "home": (report.printed or {}).get("home", []) if report.state == home_pages.STATE else [],
        "by_ai": sum(1 for one in entries if review.by_ai(one) and one.decision != "skip")
        if review.is_live(report) else marked,
        "task": tasks.out(task) if task and task.state in tasks.ACTIVE else None,
    }


@router.get("")
def list_reports(access: Viewer, db: Db):
    reports = list(db.scalars(select(Report).where(Report.person_id == access.person.id)))
    ids = [one.id for one in reports]
    entries, active, counts, marked = {}, {}, {}, {}
    for one in db.scalars(select(Entry).where(Entry.report_id.in_(ids))):
        entries.setdefault(one.report_id, []).append(one)
    for one in db.scalars(select(Task).where(Task.report_id.in_(ids),
                                             Task.state.in_(tasks.ACTIVE))):
        active[one.report_id] = one
    for table in (Result, Finding):
        for report_id, count, by_ai in db.execute(
                select(table.report_id, func.count(), func.count().filter(table.ai.is_(True)))
                .where(table.report_id.in_(ids)).group_by(table.report_id)):
            counts[report_id] = counts.get(report_id, 0) + count
            marked[report_id] = marked.get(report_id, 0) + by_ai
    reports.sort(key=lambda one: (one.date or one.created_at.date(), one.created_at), reverse=True)
    return [report_out(one, entries.get(one.id, []), active.get(one.id), counts.get(one.id, 0),
                       marked.get(one.id, 0)) for one in reports]


@router.post("")
def upload(access: Editor, request: Request, db: Db,
           name: Annotated[str, Query(max_length=400)] = ""):
    """The body is the file itself."""
    stream = request.state.upload
    stream.seek(0)
    kind = files.kind_of(stream.read(1024))
    if kind is None:
        raise Problem(422, "file_unknown")
    stream.seek(0)
    checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    size = stream.seek(0, 2)
    twin = db.scalar(select(Report).where(Report.person_id == access.person.id,
                                          Report.sha256 == checksum))
    if twin is not None:
        raise Problem(409, "report_exists", report=twin.id)
    report = Report(person_id=access.person.id, file_name=file_name(name, f"report.{kind}"),
                    kind=kind, size=size,
                    sha256=checksum, created_by=access.me.account.name)
    db.add(report)
    db.flush()
    folder = request.app.state.database.folder
    try:
        files.save_original(folder, report, stream)
        _read(db, access, report)
        db.commit()
    except OSError as error:
        files.remove(folder, report.id)
        raise Problem(507, "disk_full") from error
    except BaseException:
        files.remove(folder, report.id)
        raise
    request.app.state.worker.wake()
    return {"id": report.id}


def _read(db: Session, access, report: Report) -> None:
    report.state, report.error = "waiting", None
    tasks.add(db, "report", access.me.account.id, access.person.id, report.id, priority=READING)


@router.get("/{report_id}")
def get_report(report_id: str, access: Viewer, request: Request, db: Db):
    report = find(db, access.person, report_id)
    entries = _entries(db, report)
    saved = [one for table in (Result, Finding) for one in db.scalars(
        select(table.ai).where(table.report_id == report.id))]
    empty = _empty_pages(report, entries)
    knowledge = request.app.state.knowledge.knowledge(db)
    return report_out(report, entries, _task(db, report), len(saved),
                      sum(map(bool, saved))) | {
        "head": report.printed, "empty_pages": empty,
        "suggestions": review.count_suggestions(*review.suggestions(
            db, access.person, report, entries, knowledge)) if report.state == "review" else 0,
        "items": [_entry(one) | {"no_range": one.kind == "value" and extract.no_range(
            knowledge, one.content, review.day_of(report, one.content),
            review.profile(access.person))} for one in entries]}


def _empty_pages(report: Report, entries: list[Entry]) -> list[int]:
    if not report.reading or not report.pages:
        return []
    used = {one.page for one in entries}
    return [page for page in range(1, report.pages + 1) if page not in used]


def _entry(one: Entry) -> dict:
    return {"id": one.id, "page": one.page, "kind": one.kind, "printed": one.printed,
            "content": one.content, "questions": one.questions, "decision": one.decision,
            "edited": one.edited, "item_id": one.item_id, "by_hand": not one.reading,
            "ai": one.ai and {name: value for name, value in one.ai.items() if name != "before"},
            "by_ai": review.by_ai(one)}


@router.get("/{report_id}/file")
def get_file(report_id: str, access: Viewer, request: Request, db: Db):
    report = find(db, access.person, report_id)
    file = files.original(request.app.state.database.folder, report)
    if not file.is_file():
        raise Problem(404, "file_missing")
    # A download and never a page of this app: a file from outside could contain anything.
    return FileResponse(file, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(report.file_name)}"})


@router.get("/{report_id}/pages/{page}")
def get_page(report_id: str, page: int, access: Viewer, request: Request, db: Db):
    report = find(db, access.person, report_id)
    file = files.page_file(request.app.state.database.folder, report.id, page)
    if not file.is_file():
        raise not_found()
    return Response(file.read_bytes(), media_type="image/jpeg")


@router.get("/{report_id}/places")
def get_places(report_id: str, access: Viewer, request: Request, db: Db):
    """Where everything stands on the pages that no person has confirmed yet, or that the check
    of saved values has a question about."""
    report = find(db, access.person, report_id)
    items = {name for table in (Result, Finding) for name in db.scalars(select(table.id).where(
        table.report_id == report.id, table.ai.is_(True)))}
    if check := db.get(Check, report.id):
        items |= {name for one in check.found for name in one["results"]}
    entries = list(db.scalars(select(Entry).where(Entry.report_id == report.id)
                              .order_by(Entry.position)))
    return places.find(request.app.state.database.folder, report, entries, items)


def in_review(report: Report) -> None:
    if report.state != "review":
        raise Problem(409, "not_in_review")


class HeadIn(BaseModel):
    date: Day
    date_source: Literal["sample", "report"] = "sample"
    lab: Annotated[Short, StringConstraints(max_length=120)] = ""
    # "This report belongs to this person", although name or date of birth differ.
    confirmed: bool = False
    # For columns of the same day without a time, by the name of the sample.
    times: Annotated[dict[str, Time], Field(max_length=100)] = {}
    # Columns that hold no results of this person, but references.
    no_results: Annotated[list[Annotated[str, StringConstraints(max_length=120)]],
                          Field(max_length=100)] = []
    # Arterial or venous, by the name of the sample.
    blood: Annotated[dict[str, Literal["arterial", "venous"]], Field(max_length=100)] = {}
    # The right day for samples whose own day cannot be right, or is not known.
    days: Annotated[list["RightDay"], Field(max_length=100)] = []


class RightDay(BaseModel):
    id: Annotated[str, StringConstraints(max_length=120)]
    was: date | None = None  # None: the day of the whole column was asked for
    date: Day


@router.put("/{report_id}")
def change_head(report_id: str, body: HeadIn, access: Editor, request: Request, db: Db):
    report = find(db, access.person, report_id)
    in_review(report)
    for day in (body.date, *(one.date for one in body.days)):
        records.check_day(access.person, day)
    moved = report.date != body.date
    review.set_head_day(report, body.date, body.date_source)
    report.lab = body.lab
    days = {(one.id, _iso(one.was)): one.date.isoformat() for one in body.days}
    head = dict(report.printed or {})
    # Whether two reports are of the same sample has its own answer. And no sample
    # is imported with a day that cannot be right.
    head["questions"] = [one | ({"confirmed": True, "by_ai": False} if body.confirmed and (
        one["code"] != "same_sample" and (one["code"] not in ("day_odd", "column_day") or all(
            (each["id"], each["date"] if one["code"] == "day_odd" else None) in days
            or each["id"] in body.no_results for each in one["samples"]))) else {})
        for one in head.get("questions", ())]
    asked = review.undated(report)
    report.printed = head
    changed = set()
    for entry in _entries(db, report):
        sample = entry.printed.get("sample", "")
        if day := days.get((sample, None if sample in asked else entry.content["date"])):
            entry.content = entry.content | {"date": day}
            changed.add(entry.id)
        if sample and sample in body.no_results:
            entry.decision = "skip"
        time = body.times.get(sample)
        if time and entry.kind == "value":
            entry.content = entry.content | {"time": time}
        kind = body.blood.get(sample)
        if kind and entry.kind == "value":
            content = bloodgas.assign(entry.content, kind)
            if content != entry.content:
                entry.content = content
                changed.add(entry.id)
    knowledge = request.app.state.knowledge.knowledge(db)
    if moved or changed:
        # Another day or marker: what is a duplicate, and which range fits, may change.
        db.flush()
        review.check_again(db, access.person, report, [
            one for one in _entries(db, report)
            if one.id in changed or moved and not one.content["date"]], knowledge)
        db.flush()
        review.ask_same_sample(db, access.person, report, knowledge)
    review.go_live(db, access.person, report, knowledge, access.me.account.name)
    db.commit()
    return {"ok": True}


class SameSampleIn(BaseModel):
    report: Annotated[str, StringConstraints(max_length=16)]
    day: date
    other_day: date
    same: bool


@router.put("/{report_id}/same_sample")
def same_sample(report_id: str, body: SameSampleIn, access: Editor, request: Request, db: Db):
    """Two reports with nearly the same values: one sample with two days, or two samples."""
    report = find(db, access.person, report_id)
    in_review(report)
    question = next((one for one in (report.printed or {}).get("questions", ())
                     if one["code"] == "same_sample" and (
                         one["report"], one["day"], one["other_day"]) == (
                         body.report, body.day.isoformat(), body.other_day.isoformat())), None)
    if question is None:
        raise not_found()
    knowledge = request.app.state.knowledge.knowledge(db)
    review.answer_same_sample(db, access.person, report, knowledge, question, body.same,
                              access.me.account.name)
    review.go_live(db, access.person, report, knowledge, access.me.account.name)
    db.commit()
    return {"ok": True}


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


# Another day than the whole report. The fields are named "date" as well.
OwnDay = Day


class ValueContent(BaseModel):
    marker_id: Annotated[str, Field(max_length=60)] | None = None
    name: Annotated[Short, StringConstraints(max_length=100)] = ""
    value: Annotated[Short, StringConstraints(min_length=1)]
    unit: Annotated[Short, StringConstraints(max_length=40)] = ""
    range: Short = ""
    note: Note = ""
    date: OwnDay | None = None
    time: Time | None = None


class FindingContent(FindingIn):
    date: OwnDay | None = None


class EntryIn(BaseModel):
    decision: Literal["use", "skip"] | None = None
    value: ValueContent | None = None
    finding: FindingContent | None = None
    # A person has seen the doubts about what was typed in and wants to keep it.
    confirmed: bool = False


def ask_first(db: Session, person: Person, report: Report, knowledge, content: dict,
               item_id: str | None = None) -> None:
    """Typing errors. What is saved already is a question of its own before the import."""
    doubts = [one for one in extract.check_value(
        knowledge, content, review.day_of(report, content),
        review.known(db, person, report), item_id) if one["code"] in ("decimal_point", "unlikely")]
    if doubts:
        raise Problem(409, "please_confirm", doubts=doubts)


def typed_in(knowledge, person: Person, report: Report, kind: str,
             body: EntryIn) -> dict | None:
    """Checked like something typed in by hand."""
    part = body.value if kind == "value" else body.finding
    if part is None:
        return None
    day = part.date or report.date
    if day is None or day > date.today():
        raise Problem(422, "date_missing_first")
    records.check_day(person, day)
    if kind == "value":
        records.result_fields(knowledge, part.model_dump() | {
            "date": day, "date_source": report.date_source}, strict=False)
        return part.model_dump() | {"date": _iso(part.date)}
    fields = finding_fields(knowledge, FindingIn(**part.model_dump() | {"date": day}))
    return fields | {"date": _iso(part.date), "due": _iso(fields["due"])}


@router.put("/{report_id}/entries/{entry_id}")
def decide(report_id: str, entry_id: str, body: EntryIn, access: Editor, request: Request, db: Db):
    """Confirm as read, correct, leave out, or take the decision back."""
    report = find(db, access.person, report_id)
    in_review(report)
    entry = db.get(Entry, entry_id)
    if entry is None or entry.report_id != report.id:
        raise not_found()
    knowledge = request.app.state.knowledge.knowledge(db)
    content = typed_in(knowledge, access.person, report, entry.kind, body)
    suggested = entry.content.get("marker_id")
    if content is not None and content != entry.content:
        if entry.kind == "value" and not body.confirmed and any(
                content[one] != entry.content.get(one) for one in ("marker_id", "value", "unit")):
            ask_first(db, access.person, report, knowledge, content, entry.item_id)
        entry.content = content
        # A chosen marker or area is an answer, not a correction of the text.
        entry.edited = entry.kind == "value" and any(
            content[one] != text for one, text in review.as_read(entry).items())
        if entry.item_id and not any(
                one["code"] in review.REPLACES for one in entry.questions):
            entry.questions = [*entry.questions, {"code": "correction"}]
    if body.decision is None and content is None and any(
            one["code"] == "fasting" for one in entry.questions):
        # Else the answer would stay, and nothing would ask for it any more.
        entry.content = entry.content | {
            "marker_id": names.NOT_FASTING, "name": entry.printed.get("name", "")}
    if body.decision == "use":
        if any(one["code"] == "fasting" for one in entry.questions) and extract.asks_fasting(
                knowledge, entry.content.get("marker_id"), entry.content["name"]):
            raise Problem(422, "fasting_missing")
        if review.day_of(report, entry.content) is None:
            raise Problem(422, "date_missing_first")
        if entry.kind == "value":
            review.result_fields(knowledge, report, entry)  # refuses what cannot be read
    by = access.me.account.name
    if body.decision is None:
        review.take_back(db, access.person, entry, knowledge, by)
    elif body.decision == "skip" and entry.ai and entry.item_id:
        review.withdraw(db, access.person, [entry], knowledge, by, unwanted=True)
    if entry.ai:
        entry.ai = entry.ai | {"confirmed": True}
    if body.decision is None and content is None and entry.edited:
        # Taken back: as it was read. A chosen marker stays.
        entry.content = entry.content | review.as_read(entry)
        entry.edited = False
    if body.decision is None:
        entry.questions = [one for one in entry.questions if one["code"] != "correction"]
    entry.decision = body.decision
    db.flush()
    review.settle_name(db, access.person, entry, suggested, knowledge, by)
    review.go_live(db, access.person, report, knowledge, by)
    db.commit()
    return _entry(entry)


class MeaningsIn(BaseModel):
    entries: Annotated[list[Annotated[str, StringConstraints(max_length=40)]],
                       Field(min_length=1, max_length=500)]


PROBABLY = ("marker_meant", "marker_likely", "word_meant")


@router.post("/{report_id}/meanings")
def confirm_meanings(report_id: str, body: MeaningsIn, access: Editor, request: Request, db: Db):
    """Confirms at once what these names and words probably mean. Entries with
    any other question stay open."""
    report = find(db, access.person, report_id)
    in_review(report)
    confirmed = []
    for entry in _entries(db, report):
        if entry.id not in body.entries or entry.decision or not entry.questions or any(
                one["code"] not in PROBABLY for one in entry.questions):
            continue
        if review.day_of(report, entry.content) is None:
            raise Problem(422, "date_missing_first")
        entry.decision = "use"
        confirmed.append(entry)
    db.flush()
    knowledge = request.app.state.knowledge.knowledge(db)
    for entry in confirmed:
        review.settle_name(db, access.person, entry, entry.content["marker_id"], knowledge,
                           access.me.account.name)
    review.go_live(db, access.person, report, knowledge, access.me.account.name)
    db.commit()
    return {"count": len(confirmed)}


class FindingsIn(BaseModel):
    use: Annotated[list[Annotated[str, StringConstraints(max_length=40)]],
                   Field(max_length=500)] = []
    skip: Annotated[list[Annotated[str, StringConstraints(max_length=40)]],
                    Field(max_length=500)] = []


@router.post("/{report_id}/findings")
def confirm_findings(report_id: str, body: FindingsIn, access: Editor, request: Request, db: Db):
    """All sentences of a report at once. One with any other question stays open."""
    report = find(db, access.person, report_id)
    in_review(report)
    count = 0
    for entry in _entries(db, report):
        if entry.decision or not review.only_finding(entry) or (
                entry.id not in {*body.use, *body.skip}):
            continue
        if entry.id in body.use and review.day_of(report, entry.content) is None:
            raise Problem(422, "date_missing_first")
        entry.decision = "use" if entry.id in body.use else "skip"
        if entry.ai:
            entry.ai = entry.ai | {"confirmed": True}
        count += 1
    db.flush()
    review.go_live(db, access.person, report, request.app.state.knowledge.knowledge(db),
                   access.me.account.name)
    db.commit()
    return {"count": count}


@router.post("/{report_id}/suggestions")
def accept_suggestions(report_id: str, access: Editor, request: Request, db: Db):
    """Answers every question that has a suggested answer, without a look at each of them."""
    report = find(db, access.person, report_id)
    in_review(report)
    if _active(db, report) is not None:
        raise Problem(409, "already_running")
    count = review.accept_suggestions(
        db, access.person, report, _entries(db, report),
        request.app.state.knowledge.knowledge(db), access.me.account.name)
    db.commit()
    return {"count": count}


def _ai_review(db: Session, access, report: Report) -> None:
    tasks.add(db, "review", access.me.account.id, access.person.id, report.id)


@router.post("/ai_review")
def ai_review_of_all(access: Editor, request: Request, db: Db):
    """The language model answers the questions of all reports that wait for a review."""
    count = 0
    for report in list(db.scalars(select(Report).where(
            Report.person_id == access.person.id, Report.state == "review")
            .order_by(Report.date, Report.created_at))):
        if _active(db, report) is None and review.needs_ai(report, _entries(db, report)):
            _ai_review(db, access, report)
            count += 1
    db.commit()
    request.app.state.worker.wake()
    return {"count": count}


@router.post("/{report_id}/ai_review")
def ai_review(report_id: str, access: Editor, request: Request, db: Db):
    report = find(db, access.person, report_id)
    in_review(report)
    if _active(db, report) is not None:
        raise Problem(409, "already_running")
    _ai_review(db, access, report)
    db.commit()
    request.app.state.worker.wake()
    return {"ok": True}


@router.post("/{report_id}/ai_review/undo")
def undo_ai_review(report_id: str, access: Editor, request: Request, db: Db):
    """Its answers are questions again, and what only counted because of them does not any more."""
    report = find(db, access.person, report_id)
    in_review(report)
    if _active(db, report) is not None:
        raise Problem(409, "already_running")
    count = review.undo_ai(db, access.person, report,
                           request.app.state.knowledge.knowledge(db), access.me.account.name)
    db.commit()
    return {"count": count}


class EntryNew(EntryIn):
    page: Annotated[int, Field(ge=0, le=60)] = 0


@router.post("/{report_id}/entries")
def add_entry(report_id: str, body: EntryNew, access: Editor, request: Request, db: Db):
    """Something that the model overlooked, or a report that nobody could read."""
    report = find(db, access.person, report_id)
    in_review(report)
    knowledge = request.app.state.knowledge.knowledge(db)
    kind = "value" if body.value else "finding"
    content = typed_in(knowledge, access.person, report, kind, body)
    if content is None:
        raise Problem(422, "invalid", fields=["value"])
    if kind == "value" and not body.confirmed:
        ask_first(db, access.person, report, knowledge, content)
    last = db.scalar(select(func.max(Entry.position)).where(Entry.report_id == report.id)) or 0
    entry = Entry(report_id=report.id, reading=0, page=body.page, position=last + 1, kind=kind,
                  printed={}, content=content, questions=[], decision="use")
    db.add(entry)
    db.flush()
    review.go_live(db, access.person, report, knowledge, access.me.account.name)
    db.commit()
    return {"id": entry.id}


@router.delete("/{report_id}/entries/{entry_id}")
def remove_entry(report_id: str, entry_id: str, access: Editor, db: Db):
    """Only for what was added by hand. Everything else can be left out."""
    report = find(db, access.person, report_id)
    in_review(report)
    entry = db.get(Entry, entry_id)
    if entry is None or entry.report_id != report.id or entry.reading or entry.item_id:
        raise not_found()
    db.delete(entry)
    db.commit()
    return {"ok": True}


@router.post("/{report_id}/import")
def take_over(report_id: str, access: Editor, request: Request, db: Db):
    report = find(db, access.person, report_id)
    in_review(report)
    if _active(db, report) is not None:
        raise Problem(409, "already_running")
    knowledge = request.app.state.knowledge.knowledge(db)
    if review.saved_meanwhile(db, access.person, report, knowledge):
        db.commit()  # keeps the new questions
        raise Problem(409, "questions_new")
    count = review.import_report(db, access.person, report, knowledge, access.me.account.name)
    db.commit()
    return {"count": count}


@router.post("/{report_id}/read")
def read_again(report_id: str, access: Editor, request: Request, db: Db,
               as_report: bool = False):
    """`as_report`: a person says that these are no readings from home."""
    report = find(db, access.person, report_id)
    if _active(db, report) is not None:
        raise Problem(409, "already_running")
    if as_report:
        review.treat_as_report(report)
    _read(db, access, report)
    db.commit()
    request.app.state.worker.wake()
    return {"ok": True}


@router.post("/{report_id}/by_hand")
def by_hand(report_id: str, access: Editor, db: Db):
    """Without a language model: type the values in beside the page."""
    report = find(db, access.person, report_id)
    if report.state == "reading":
        raise Problem(409, "already_running")
    for task in db.scalars(select(Task).where(Task.report_id == report.id,
                                              Task.state.in_(tasks.ACTIVE))):
        tasks.stop(db, task)
    review.leave_out_deleted(db, report)
    report.state, report.error = "review", None
    review.treat_as_report(report)
    db.commit()
    return {"ok": True}


class HomeIn(BaseModel):
    table: Literal["pressure", "glucose", "weight"]


@router.post("/{report_id}/home")
def saved_from_home(report_id: str, body: HomeIn, access: Editor, request: Request, db: Db):
    """The import of readings from home has saved this file. It is no report, so it goes away
    as soon as nothing of it is left to import."""
    report = find(db, access.person, report_id)
    if report.state != home_pages.STATE or _active(db, report) is not None:
        raise Problem(409, "not_in_review")
    left = [one for one in report.printed["home"] if one != body.table]
    if left:
        report.printed = report.printed | {"home": left}
        db.commit()
        return {"left": left}
    db.delete(report)
    db.commit()
    files.remove(request.app.state.database.folder, report_id)
    return {"left": []}


@router.post("/{report_id}/stop")
def stop_reading(report_id: str, access: Editor, db: Db):
    report = find(db, access.person, report_id)
    for task in db.scalars(select(Task).where(Task.report_id == report.id,
                                              Task.state.in_(tasks.ACTIVE))):
        tasks.stop(db, task)
    db.commit()
    return {"ok": True}


@router.delete("/{report_id}")
def delete_report(report_id: str, access: Editor, request: Request, db: Db):
    """With its results and findings. The interface says how many."""
    report = find(db, access.person, report_id)
    gone = [review.copy_of(one, kind) for kind, table in records.TABLES.items() if kind != "range"
            for one in db.scalars(select(table).where(table.report_id == report.id))]
    records.forget(db, access.person, report.id)
    db.execute(delete(Report).where(Report.id == report.id))
    # What another report holds as well stays, and belongs to that one now.
    kept = review.hand_over(db, access.person, request.app.state.knowledge.knowledge(db), gone,
                            access.me.account.name)
    db.commit()
    files.remove(request.app.state.database.folder, report_id)
    return {"ok": True, "kept": kept}

