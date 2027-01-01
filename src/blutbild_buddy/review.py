"""From a reading to saved results: comparing with an older reading, and the import."""

from collections import defaultdict
from datetime import date, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from blutbild_buddy import extract, home_pages, meaning, reading, records
from blutbild_buddy.assess import Profile, judge
from blutbild_buddy.knowledge import names
from blutbild_buddy.knowledge.lookup import Knowledge, name_key
from blutbild_buddy.models import (
    Dismissal,
    Entry,
    Finding,
    Person,
    Report,
    Result,
    Setting,
    now,
)
from blutbild_buddy.problems import Problem

# Questions about the columns, which come up with every reading.
COLUMNS = ("same_values", "day_odd", "column_day")
# What is known about a report as a whole before it was read.
NOT_READ = {"person": "", "birth_date": None, "questions": []}
SAVED = {"value": Result, "finding": Finding}
# The import changes a result that was saved before: read differently, or corrected in the review.
REPLACES = ("differs_from_saved", "correction")
# Questions about what a name means. One answer is enough for the same name.
NAMES = ("marker_unknown", "marker_unclear", "marker_meant", "marker_likely")
# Questions about the page itself. Another date does not answer them.
KEPT = ("readings_differ", "not_in_text", "not_in_row", "columns", *NAMES, "word_meant",
        "differs_from_saved", "correction", "new_in_report", "not_read_again", "hard_to_read")


def known(db: Session, person: Person, report: Report) -> extract.Known:
    results = db.scalars(select(Result).where(Result.person_id == person.id).order_by(Result.date))
    others = db.scalars(select(Report).where(
        Report.person_id == person.id, Report.id != report.id, Report.imported_at.is_not(None)))
    people = {name_key(one.printed["person"]) for one in others
             if one.printed and one.printed.get("person")}
    answers = tuple(
        (one.printed.get("name", ""), one.content["marker_id"], one.content["name"])
        for one in db.scalars(select(Entry).join(Report, Report.id == Entry.report_id).where(
            Report.person_id == person.id, Report.id != report.id, Report.state == "review",
            Entry.kind == "value", Entry.decision == "use").order_by(Report.created_at))
        if _asks_for_name(one) and not by_ai(one))
    return extract.Known(
        person.name, person.birth_date, person.sex,
        tuple(one for one in results if one.report_id != report.id), frozenset(people), answers)


def _asks_for_name(entry: Entry) -> bool:
    return any(one["code"] in NAMES for one in entry.questions)


def _row(entry: Entry) -> extract.Row:
    """As the model copied it, with what was corrected since."""
    content = entry.content
    return extract.Row(name=entry.printed.get("name") or content["name"], unit=content["unit"],
                       material=entry.printed.get("material"), range=content["range"],
                       values=[extract.Cell(column=1, text=content["value"])])


def _same(entry: Entry, new: dict) -> bool:
    if entry.kind != new["kind"] or entry.page != new["page"]:
        return False
    parts = ("quote",) if new["kind"] == "finding" else ("name", "column")
    return all(name_key(entry.printed.get(one, "")) == name_key(new["printed"].get(one, ""))
               for one in parts)


def _equal(entry: Entry, new: dict) -> bool:
    return all("".join(str(entry.printed.get(one, "")).split()) == "".join(
        str(new["printed"].get(one, "")).split()) for one in ("value", "unit", "range"))


def _again(entry: Entry, new: dict, day: date | None) -> bool:
    """The same value, although the heading of its column or the name was read differently.
    Without this, it would be saved a second time."""
    if entry.kind != "value" or new["kind"] != "value":
        return False
    then, now_read = entry.content, new["content"]
    if any("".join(str(entry.printed.get(one, "")).split()) != "".join(
            str(new["printed"].get(one, "")).split()) for one in ("value", "unit")):
        return False
    same_marker = then["marker_id"] and then["marker_id"] == now_read["marker_id"]
    return bool(
        (same_marker or name_key(entry.printed.get("name", "")) == name_key(
            new["printed"].get("name", "")))
        and (then["date"] or day and day.isoformat()) == (
            now_read["date"] or day and day.isoformat())
        and not extract.other_sample(then.get("time"), now_read.get("time")))


def _matches(old: list[Entry], found: list[dict], day: date | None) -> list[Entry | None]:
    """For every new entry the older one that it replaces. The clearest ones first."""
    left, matches = list(old), [None] * len(found)
    for fits in (_same, lambda one, new: one.page == new["page"] and _again(one, new, day),
                 lambda one, new: _again(one, new, day)):
        for place, new in enumerate(found):
            if matches[place] is None and (
                    before := next((one for one in left if fits(one, new)), None)):
                matches[place] = before
                left.remove(before)
    return matches


def save_reading(db: Session, person: Person, report: Report, head: dict, found: list[dict],
                 knowledge: Knowledge) -> None:
    """Replace the entries. What was decided before stays, if it was read the same way."""
    old = list(db.scalars(select(Entry).where(Entry.report_id == report.id)
                          .order_by(Entry.position)))
    days = _days_of_columns(head, old)
    report.reading += 1
    if report.imported_at is None:
        report.date = date.fromisoformat(head["date"]) if head["date"] else None
        report.date_source, report.lab = head["date_source"], head["lab"]
        report.printed = head | (
            {"is_report": True} if (report.printed or {}).get("is_report") else {})
    else:
        # The person and the date were confirmed. What is new are columns that look wrong.
        report.printed = (report.printed or {}) | {"columns": head["columns"], "questions": [
            *(one for one in (report.printed or {}).get("questions", ())
              if one["code"] not in COLUMNS),
            *(one for one in head["questions"] if one["code"] in COLUMNS)]}
    matches, dated = _matches(old, found, report.date), []
    for position, (new, before) in enumerate(zip(found, matches, strict=True)):
        entry = Entry(report_id=report.id, reading=report.reading, position=position, **new)
        questions = new["questions"]
        if before is not None:
            old.remove(before)
            db.delete(before)  # the new entry takes its place
            entry.item_id, entry.ai = before.item_id, before.ai
            # Not decided yet: a newer version of the app may know more now.
            # Neither is a copy of a value that is saved: that value may be gone by now.
            if _equal(before, new) and not is_copy(before) and (
                    before.edited or before.decision or before.item_id):
                # What was decided before the app knew times gets the one that is printed.
                entry.content = {"time": new["content"].get("time")} | before.content
                if not reading.sample_time(entry.content["time"]) and new["content"].get("time"):
                    entry.content = entry.content | {"time": new["content"]["time"]}
                entry.edited = before.edited
                entry.decision, questions = before.decision, before.questions
                if entry.decision is None and before.item_id:
                    entry.decision = "use"
            else:
                entry.ai = None  # the AI has answered about something else
            if entry.decision is None and before.item_id and not _equal(before, new):
                # What a person had corrected is what is saved, and not what was read then.
                saved = before.printed | ({one: before.content[one] for one in (
                    "value", "unit", "range")} if before.edited else {})
                questions = [{"code": "differs_from_saved", "saved": saved}, *questions]
        elif report.imported_at is not None and new["kind"] == "value":
            questions = questions or [{"code": "new_in_report"}]
        entry.questions = questions
        if entry.decision is None and _already_there(questions):
            entry.decision = "skip"
        if entry.decision is None and (day := days.get(entry.printed.get("sample"))):
            entry.content = entry.content | {"date": day}
            dated.append(entry)
        db.add(entry)
    for entry in old:
        if entry.item_id is None and not entry.edited:
            db.delete(entry)
            continue
        # Saved or typed in before, but not found this time. It stays until somebody decides.
        entry.position += len(found)
        if entry.item_id and entry.decision != "skip" and entry.reading:
            entry.decision, entry.questions = None, [{"code": "not_read_again"}]
    db.flush()
    leave_out_deleted(db, report)
    _only_open_columns(db, report, set(days))
    check_again(db, person, report, dated, knowledge)
    report.state, report.error = "review", None


def is_surely_report(db: Session, report: Report) -> bool:
    """A person said so, or something of it is saved already. Then nobody is asked again whether
    it holds readings from home."""
    return report.imported_at is not None or is_live(report) or bool(
        (report.printed or {}).get("is_report")) or db.scalar(select(Entry.id).where(
            Entry.report_id == report.id, Entry.item_id.is_not(None)).limit(1)) is not None


def ask_about_home(report: Report, kinds: list[str]) -> None:
    """It seems to hold readings from home, for these imports. A person decides."""
    report.state, report.error = home_pages.STATE, None
    report.printed = (report.printed or NOT_READ) | {"home": kinds}


def treat_as_report(report: Report) -> None:
    printed = {name: one for name, one in (report.printed or NOT_READ).items() if name != "home"}
    report.printed = printed | {"is_report": True}


def _days_of_columns(head: dict, old: list[Entry]) -> dict[str, str]:
    """What a person said about columns without a day, when the report was read before."""
    asked = {each["id"] for one in head["questions"] if one["code"] == "column_day"
             for each in one["samples"]}
    found = defaultdict(set)
    for entry in old:
        if entry.kind == "value" and entry.printed.get("sample") in asked and (
                entry.decision != "skip" or is_copy(entry)):
            found[entry.printed["sample"]].add(entry.content["date"])
    return {sample: next(iter(days)) for sample, days in found.items()
            if len(days) == 1 and None not in days}


def _only_open_columns(db: Session, report: Report, known_days: set[str]) -> None:
    """The day of a column is not asked for again if it is known from the last reading, or if
    all its values were decided before."""
    left = {entry.printed.get("sample") for entry in db.scalars(select(Entry).where(
        Entry.report_id == report.id, Entry.decision.is_(None)))} - known_days
    head = dict(report.printed or {})
    questions = [one | {"samples": [each for each in one["samples"] if each["id"] in left]}
                 if one["code"] == "column_day" else one for one in head.get("questions", ())]
    head["questions"] = [one for one in questions if one["code"] != "column_day" or one["samples"]]
    report.printed = head


def undated(report: Report) -> set[str]:
    """The samples whose day the review still asks for."""
    return {each["id"] for one in (report.printed or {}).get("questions", ())
            if one["code"] == "column_day" and not one.get("confirmed") for each in one["samples"]}


def sure_day(report: Report, entry: Entry) -> date | None:
    """The day of an entry, unless it stands in a column whose day is not known yet."""
    return None if entry.printed.get("sample") in undated(report) else day_of(
        report, entry.content)


def leave_out_deleted(db: Session, report: Report) -> None:
    """What somebody deleted after the import does not come back by itself."""
    for entry in db.scalars(select(Entry).where(
            Entry.report_id == report.id, Entry.item_id.is_not(None))):
        if db.get(SAVED[entry.kind], entry.item_id) is None:
            entry.item_id, entry.decision = None, "skip"


def saved_meanwhile(db: Session, person: Person, report: Report, knowledge: Knowledge) -> bool:
    """Two reports with the same values can be read before one of them is imported.
    True if somebody has to look at a value again."""
    around, asks, waiting = known(db, person, report), False, undated(report)
    quotes = {(one.date, name_key(one.quote)) for one in db.scalars(select(Finding).where(
        Finding.person_id == person.id, Finding.report_id != report.id)) if one.quote}
    for entry in db.scalars(select(Entry).where(
            Entry.report_id == report.id, Entry.item_id.is_(None))):
        if entry.decision == "skip" or entry.printed.get("sample") in waiting or any(
                one["code"] == "duplicate" and not one.get("here") for one in entry.questions):
            continue
        day = day_of(report, entry.content)
        if entry.kind == "finding":
            if (day, name_key(entry.content["quote"])) in quotes:
                entry.questions = [*entry.questions, {"code": "duplicate", "same": True}]
                entry.decision = "skip"
            continue
        found = [one for one in extract.check_value(knowledge, entry.content, day, around)
                 if one["code"] == "duplicate"]
        if found:
            entry.questions = [*entry.questions, *found]
            entry.decision = "skip" if found[0]["same"] else None
            asks = asks or entry.decision is None
    db.flush()
    return ask_same_sample(db, person, report, knowledge) or asks


def proven(entry: Entry, content: dict | None = None) -> bool:
    """The text of the PDF has this value in its row, nobody has changed it since, and nothing
    is open about the name. `content`: what it would be changed to."""
    return bool(entry.printed.get("proven")) and not _asks_for_name(entry) and all(
        (content or entry.content)[one] == text for one, text in as_read(entry).items())


def is_copy(entry: Entry) -> bool:
    """Left out because the same value was saved from somewhere else."""
    return entry.decision == "skip" and entry.item_id is None and any(
        one["code"] == "duplicate" and one["same"] and not one.get("here")
        for one in entry.questions)


def check_again(db: Session, person: Person, report: Report, entries: list[Entry],
                knowledge: Knowledge) -> None:
    """The day, the marker or the saved values are others now: what is a duplicate, and which
    range fits, may have changed. What a person decided stays."""
    around = known(db, person, report)
    for entry in entries:
        copy = is_copy(entry)
        if entry.decision is not None and not copy:
            continue
        if entry.kind == "finding":
            if copy:
                entry.decision, entry.questions = None, [
                    one for one in entry.questions if one["code"] != "duplicate"]
            continue  # the import compares the sentences
        questions = [one for one in entry.questions if one["code"] in KEPT
                     or one["code"] == "duplicate" and one.get("here")
                     or one["code"] == "range_odd" and one.get("same")]
        seen = {one["code"] for one in questions}
        questions += [one for one in extract.check_value(
            knowledge, entry.content, sure_day(report, entry), around, entry.item_id,
            proven(entry))
            if one["code"] not in {*KEPT, *seen}]
        entry.questions = questions
        entry.decision = "skip" if _already_there(questions) else None


def settle_name(db: Session, person: Person, entry: Entry, before: str | None,
                knowledge: Knowledge, by: str = "") -> int:
    """A person said what a name means. The same name is not asked about again, here and in
    the other reports that are not imported yet. `before` is the marker that was suggested.
    Everything else that is unclear about those values stays a question."""
    printed = entry.printed.get("name", "")
    if (entry.kind != "value" or entry.decision != "use" or not _asks_for_name(entry)
            or by_ai(entry) or names.is_generic(printed)):
        return 0
    marker, name = entry.content["marker_id"], entry.content["name"]
    if extract.asks_fasting(knowledge, marker, printed):
        marker, name = names.NOT_FASTING, printed  # each blood sample has its own question
    material = entry.printed.get("material")
    same = defaultdict(list)
    for other, report in db.execute(select(Entry, Report).join(
            Report, Report.id == Entry.report_id).where(
            Report.person_id == person.id, Report.state == "review", Entry.kind == "value",
            Entry.id != entry.id)):
        if other.item_id and not by_ai(other):
            continue
        theirs, thing = other.content["marker_id"], other.printed.get("material")
        if not _asks_for_name(other) or name_key(other.printed.get("name", "")) != (
                name_key(printed)) or thing != material and not (
                {thing, material} & {"", None, "unknown", "other"}):
            continue
        if other.decision is None or by_ai(other):
            # What a person says counts more than the answer of the AI.
            if theirs not in (None, before, marker):
                continue  # something else was suggested there, for example because of the unit
        elif other.decision != "use" or theirs != before or before == marker or any(
                one["code"] not in NAMES for one in other.questions):
            continue  # else the first answer was corrected, and this one had followed it
        if marker and not (meaning.fits(knowledge, marker, _row(other)) and extract.fits_class(
                knowledge, marker, printed, other.content)):
            continue
        same[report].append(other)
    count = 0
    for report, others in same.items():
        asked = {one.id: [each for each in one.questions if each["code"] in NAMES]
                 for one in others}
        for one in others:
            one.content = one.content | {"marker_id": marker, "name": name}
            one.questions = [each for each in one.questions if each["code"] not in NAMES]
            one.decision = None
            if one.ai:
                one.ai = one.ai | {"confirmed": True}
        check_again(db, person, report, others, knowledge)
        _twice_here(db, report, others)
        for one in others:
            if not one.questions and day_of(report, one.content):
                # Shown as answered, so that it can be changed.
                one.questions, one.decision = asked[one.id], "use"
                if one.item_id:
                    one.questions = [*one.questions, {"code": "correction"}]
        withdraw(db, person, [one for one in others if one.item_id and one.decision is None
                              and one.questions], knowledge, by)
        count += len(others)
        db.flush()
        go_live(db, person, report, knowledge, by)
    db.flush()
    return count


def by_ai(entry: Entry) -> bool:
    """Answered by the AI review or with "accept all suggestions", or let through by them, and
    not confirmed by a person."""
    return bool(entry.ai) and entry.ai["state"] != "unsure" and not entry.ai.get("confirmed")


def accepted(entry: Entry) -> bool:
    """Taken over with "accept all suggestions". No person has looked at it, so it keeps its
    mark, also when the review is finished."""
    return by_ai(entry) and bool(entry.ai.get("accepted"))


def needs_ai(report: Report, entries: list[Entry]) -> bool:
    """For the AI review of all reports. A single one can be asked about again."""
    return not is_live(report) and bool(entries)


def is_live(report: Report) -> bool:
    """An AI review was started for it. What is answered counts, although the review is open."""
    return bool((report.printed or {}).get("ai"))


def head_open(report: Report) -> bool:
    """Whether a question about the whole report is open. One about the day of a column only
    holds back the values of this column."""
    return report.date is None or any(
        one["code"] not in ("date_missing", "column_day") and not one.get("confirmed")
        for one in (report.printed or {}).get("questions", ()))


def _act_soon(knowledge: Knowledge, person: Person, fields: dict) -> bool:
    return judge(knowledge, SimpleNamespace(**fields), profile(person)).act_soon


def go_live(db: Session, person: Person, report: Report, knowledge: Knowledge, by: str) -> int:
    """After an AI review: saves everything that is answered or was read without doubt, and
    follows every later answer. Nothing while the person or the day of the report is unclear."""
    if not is_live(report) or report.state != "review" or head_open(report):
        return 0
    saved_meanwhile(db, person, report, knowledge)
    if head_open(report):
        return 0  # perhaps the same sample as in another report
    count, head, waiting = 0, dict(report.printed), undated(report)
    moved = head.pop("moved_from", None)
    report.printed = head
    for entry in list(db.scalars(select(Entry).where(Entry.report_id == report.id)
                                 .order_by(Entry.position))):
        if entry.questions and entry.decision is None or entry.printed.get("sample") in waiting:
            continue
        mine = entry.decision is None or by_ai(entry)  # no person has looked at it
        if mine and entry.item_id is None and entry.decision != "skip" and entry.kind == "value":
            try:
                fields = result_fields(knowledge, report, entry)
            except Problem:
                entry.questions = [*entry.questions, {"code": "hard_to_read", "unreadable": True}]
                entry.decision = None
                continue
            if _act_soon(knowledge, person, fields):
                entry.questions = [*entry.questions, {"code": "urgent"}]
                entry.decision = None
                continue
        if entry.item_id is None and entry.decision != "skip" and entry.ai is None:
            entry.ai = {"state": "fine"} | ({} if mine else {"confirmed": True})
        count += _save(db, person, report, entry, knowledge, by, moved, mine)
    if count and report.imported_at is None:
        report.imported_at, report.imported_by = now(), by
    db.flush()
    return count


def withdraw(db: Session, person: Person, entries: list[Entry], knowledge: Knowledge,
             by: str, unwanted: bool = False) -> None:
    """Takes back what counts only because of an AI review. `unwanted`: a person left it out,
    so a copy in another report must not count instead."""
    gone = []
    for entry in entries:
        saved = db.get(SAVED[entry.kind], entry.item_id) if entry.item_id else None
        entry.item_id = None
        if saved is not None:
            if unwanted and entry.kind == "value":
                saved.used = False
            gone.append(copy_of(saved, "result" if entry.kind == "value" else "finding"))
            db.delete(saved)
    db.flush()
    if gone:
        hand_over(db, person, knowledge, gone, by)


def take_back(db: Session, person: Person, entry: Entry, knowledge: Knowledge, by: str) -> None:
    """The answer about one entry is open again, so its value does not count any more."""
    if entry.ai and entry.item_id and entry.questions:
        withdraw(db, person, [entry], knowledge, by)
    if entry.ai and "before" in entry.ai:
        entry.content, entry.edited = entry.ai["before"], False


def confirm_saved(db: Session, saved: Result | Finding, was_ai: bool | None = False) -> None:
    """A person has confirmed or changed it among the results. `was_ai`: only the AI had read it,
    and the change has taken the mark away, so that undoing the change brings it back."""
    if saved.ai or was_ai:
        saved.ai = None
        for entry in db.scalars(select(Entry).where(Entry.item_id == saved.id)):
            entry.ai = (entry.ai or {"state": "fine"}) | {"confirmed": True}
        db.flush()


def undo_ai(db: Session, person: Person, report: Report, knowledge: Knowledge, by: str) -> int:
    """Everything as before the AI review, except what a person has confirmed since."""
    entries = list(db.scalars(select(Entry).where(Entry.report_id == report.id)))
    # What was confirmed or corrected among the results is not the answer of the AI any more.
    mine = [one for one in entries if by_ai(one) and _is_ai(db, one)]
    withdraw(db, person, mine, knowledge, by)
    for entry in mine:
        if entry.ai["state"] == "answered":
            entry.content = entry.ai.get("before", entry.content)
            entry.decision, entry.edited = None, False
    for entry in entries:
        entry.ai = None
    head = dict(report.printed or {})
    head.pop("ai", None)
    head["questions"] = [{name: value for name, value in one.items()
                          if name not in ("confirmed", "by_ai")} if one.get("by_ai") else one
                         for one in head.get("questions", ())]
    report.printed = head
    if not any(one.item_id for one in entries):
        report.imported_at = report.imported_by = None
    db.flush()
    return len(mine)


def _is_ai(db: Session, entry: Entry) -> bool:
    saved = db.get(SAVED[entry.kind], entry.item_id) if entry.item_id else None
    return saved is None or bool(saved.ai)


def _twice_here(db: Session, report: Report, entries: list[Entry]) -> None:
    """Now that the marker is known: is it already in this report, for the same sample?"""
    every = list(db.scalars(select(Entry).where(
        Entry.report_id == report.id, Entry.kind == "value").order_by(Entry.position)))
    for entry in entries:
        content = entry.content
        first = next((one for one in every if one.id != entry.id and one.decision != "skip"
                      and one.position < entry.position and content["marker_id"]
                      and all(one.content[name] == content[name]
                              for name in ("marker_id", "date", "unit"))
                      and one.printed.get("sample", "") == entry.printed.get("sample", "")
                      and not extract.other_sample(one.content.get("time"), content.get("time"))),
                     None)
        if first and all(one["code"] != "duplicate" for one in entry.questions):
            entry.questions = [*entry.questions, {
                "code": "duplicate", "same": content["value"] == first.content["value"],
                "here": True, "text": first.content["value"], "unit": first.content["unit"]}]


RULES, RULES_NOW = "review_rules", 3


def use_new_rules(db: Session, knowledge: Knowledge) -> bool:
    """Reports that an older version of the app has read wait with questions that this one does
    not ask any more. Done once, at the first start. What was answered stays."""
    row = db.get(Setting, RULES)
    if row is not None and row.value.get("number", 0) >= RULES_NOW:
        return False
    for report in list(db.scalars(select(Report).where(Report.state == "review")
                                  .order_by(Report.created_at))):
        person = db.get(Person, report.person_id)
        entries = list(db.scalars(select(Entry).where(Entry.report_id == report.id)
                                  .order_by(Entry.position)))
        _ask_for_columns(db, report, entries)
        check_again(db, person, report, entries, knowledge)
        for entry in entries:
            settle_name(db, person, entry, entry.content.get("marker_id"), knowledge)
    db.merge(Setting(key=RULES, value={"number": RULES_NOW}))
    db.flush()
    return True


def _ask_for_columns(db: Session, report: Report, entries: list[Entry]) -> None:
    """Up to version 2.6 the day of a column was asked for with every single value."""
    def asks(entry: Entry) -> bool:
        return any(one["code"] == "columns" for one in entry.questions)

    waiting, dated = defaultdict(list), []
    for entry in entries:
        if entry.kind == "value" and entry.decision is None and entry.reading and asks(entry):
            waiting[entry.printed.get("sample", "")].append(entry)
        elif entry.kind == "value" and entry.reading and not asks(entry):
            dated.append(day_of(report, entry.content))
    if not waiting:
        return
    headings = {sample: mine[0].printed.get("column", "") for sample, mine in waiting.items()}
    if any(not sample and extract.is_earlier(headings[sample]) for sample in waiting):
        return  # no name for this column. The old questions stay
    new = [one for one, heading in headings.items() if not extract.is_earlier(heading)]
    days = {day_of(report, one.content) for sample in new for one in waiting[sample]}
    others = [reading.day(one["header"]) for page in (report.printed or {}).get(
        "columns", {}).values() for one in page if one["role"] == "result"]
    if len(new) == 1 and len(days) == 1 and None not in days and (
            report.date_source == "sample") and all(
            one is None or one < min(days) for one in [*dated, *others]):
        settled = waiting.pop(new[0])
    elif "" in waiting:
        return
    else:
        settled = []
    for entry in [*settled, *(one for mine in waiting.values() for one in mine)]:
        # Values of two columns were called duplicates, because both had the same day.
        entry.questions = [one for one in entry.questions if one["code"] != "columns" and not (
            one["code"] == "duplicate" and one.get("here"))]
    if waiting:
        head = dict(report.printed or {})
        head["questions"] = [*head.get("questions", ()), {"code": "column_day", "samples": [
            {"id": sample, "header": headings[sample], "date": None, "examples": [
                f"{one.printed['name']}: {one.printed['value']}" for one in mine[:3]]}
            for sample, mine in waiting.items()]}]
        report.printed = head
    db.flush()
    _twice_here(db, report, [*settled, *(one for mine in waiting.values() for one in mine)])


# Questions that "accept all suggestions" answers: with the value that the app suggests, or as
# read. All others have no suggested answer, or a mistake would be serious.
GOOD_ENOUGH = {"decimal_point", "unlikely", "readings_differ", "not_in_text", "not_in_row",
               "hard_to_read", "unit_unknown", "unit_unusual", "range_odd", "words", "titer",
               "marker_unknown", "marker_meant", "marker_likely", "word_meant", "finding",
               "new_in_report", "not_read_again", "duplicate"}


def _suggested(entry: Entry, knowledge: Knowledge, person: Person, report: Report,
               around: extract.Known) -> tuple[str, dict] | None:
    """(decision, content) that the review suggests for an open entry. None: a person decides."""
    codes = {one["code"]: one for one in entry.questions}
    if not codes.keys() <= GOOD_ENOUGH or day_of(report, entry.content) is None or (
            entry.item_id and codes.keys() != {"not_read_again"}):
        return None
    if entry.kind == "finding":
        return "use", entry.content
    if "marker_unknown" in codes and (codes["marker_unknown"].get("similar") or names.is_generic(
            entry.printed.get("name", ""))):
        return None  # there is something to choose from, or the name means nothing alone
    # The same one that the interface fills in.
    suggestion = None if entry.edited else next(
        (one["suggest"] for one in entry.questions if one.get("suggest")), None)
    if "not_in_row" in codes and not suggestion:
        return None  # it stands in another column, and nobody knows what belongs here
    if "duplicate" in codes:
        # The same value once is enough. Between two different ones, a person decides.
        return ("skip", entry.content) if codes["duplicate"]["same"] and not suggestion else None
    content = entry.content | (suggestion or {})
    if suggestion and any(
            one["code"] in ("decimal_point", "unlikely") or one["code"] == "duplicate"
            and not one["same"] for one in extract.check_value(
                knowledge, content, sure_day(report, entry), around)):
        return None
    try:
        fields = records.result_fields(knowledge, content | {
            "date": day_of(report, content), "date_source": report.date_source},
            entry.printed.get("name") or None, strict=False)
    except Problem:
        return None  # not readable
    return None if _act_soon(knowledge, person, fields) else ("use", content)


def suggestions(db: Session, person: Person, report: Report, entries: list[Entry],
                knowledge: Knowledge) -> tuple[bool, list[tuple[Entry, str, dict]]]:
    """What "accept all suggestions" would do: (whether it takes the numbers that differ from
    the text of the PDF as read, the answers for the entries)."""
    head = [one for one in (report.printed or {}).get("questions", ())
            if one["code"] != "date_missing" and not one.get("confirmed")]
    # Not if whole rows seem to have slipped. And the form about the report has one answer.
    compared = bool(head) and report.date is not None and all(
        one["code"] == "text_differs" and not one.get("rows") for one in head)
    waiting = [one for one in entries if one.questions and one.decision is None]
    around = known(db, person, report) if waiting else None
    return compared, [(one, *answer) for one in waiting if (
        answer := _suggested(one, knowledge, person, report, around))]


def count_suggestions(compared: bool, answers: list[tuple[Entry, str, dict]]) -> int:
    """As many questions as the review counts for them."""
    sentences = sum(1 for one, *_answer in answers if only_finding(one))
    return compared + len(answers) - sentences + bool(sentences)


def accept_suggestions(db: Session, person: Person, report: Report, entries: list[Entry],
                       knowledge: Knowledge, by: str) -> int:
    """The shortcut for somebody who does not want to check every answer. Only for this report:
    other reports with the same names keep their questions."""
    compared, answers = suggestions(db, person, report, entries, knowledge)
    count = count_suggestions(compared, answers)
    if compared:
        head = dict(report.printed)
        head["questions"] = [one | {"confirmed": True, "by_ai": True, "accepted": True}
                             if one["code"] == "text_differs" else one
                             for one in head["questions"]]
        report.printed = head
        pages = {one["page"] for one in head["questions"] if one["code"] == "text_differs"}
        for entry in entries:  # nobody has compared the other values of these pages either
            if entry.kind == "value" and entry.page in pages and not entry.questions and (
                    entry.decision is None and entry.item_id is None):
                entry.ai = {"state": "fine", "accepted": True}
    for entry, decision, content in answers:
        # What was saved before was confirmed then, and what is left out needs no mark.
        if entry.item_id is None and decision == "use":
            entry.ai = {"state": "answered", "accepted": True, "before": entry.content}
        if content != entry.content:
            entry.content = content
            entry.edited = any(content[one] != text for one, text in as_read(entry).items())
        entry.decision = decision
    db.flush()
    go_live(db, person, report, knowledge, by)
    return count


def _by_day(rows, day_of_row) -> dict:
    found = defaultdict(list)
    for one in rows:
        found[day_of_row(one)].append(one)
    return found


def same_samples(db: Session, person: Person, report: Report, knowledge: Knowledge) -> list[dict]:
    """Imported reports with nearly the same values, but another day. Asked about once."""
    own = defaultdict(list)
    for entry in db.scalars(select(Entry).where(
            Entry.report_id == report.id, Entry.kind == "value", Entry.item_id.is_(None))):
        day = sure_day(report, entry)
        if entry.decision == "skip" or day is None:
            continue
        try:
            own[day].append(SimpleNamespace(**result_fields(knowledge, report, entry)))
        except Problem:
            continue  # not readable. There is a question about it
    if not own:
        return []
    others = _by_day(db.scalars(select(Result).where(
        Result.person_id == person.id, Result.used, Result.report_id.is_not(None),
        Result.report_id != report.id)), lambda one: (one.report_id, one.date))
    answered = set(db.scalars(select(Dismissal.key).where(Dismissal.person_id == person.id)))
    found = []
    for day, mine in own.items():
        for (other, other_day), theirs in others.items():
            if day == other_day or abs(day - other_day) > timedelta(extract.SAMPLE_DAYS) or (
                    extract.sample_key(report.id, day, other, other_day) in answered):
                continue
            same = extract.same_sample(knowledge, mine, theirs)
            if same:
                # The day of a sample is better than the one on which a report was printed.
                better = report.date_source == "sample" and all(
                    one.date_source == "report" for _own, one in same)
                found.append({"code": "same_sample", "report": other, "day": day.isoformat(),
                              "other_day": other_day.isoformat(), "count": len(same),
                              "use": (day if better else other_day).isoformat()})
    return found


def ask_same_sample(db: Session, person: Person, report: Report, knowledge: Knowledge) -> bool:
    """True if there is a new question."""
    head = dict(report.printed or {})
    before = [one for one in head.get("questions", ()) if one["code"] == "same_sample"]
    found = same_samples(db, person, report, knowledge)
    head["questions"] = [one for one in head.get("questions", ())
                         if one["code"] != "same_sample"] + found
    report.printed = head
    return any(one not in before for one in found)


def answer_same_sample(db: Session, person: Person, report: Report, knowledge: Knowledge,
                       question: dict, same: bool, by: str) -> None:
    day, other_day, use = (date.fromisoformat(question[one])
                           for one in ("day", "other_day", "use"))
    if not same:
        db.merge(Dismissal(person_id=person.id, key=extract.sample_key(
            report.id, day, question["report"], other_day)))
    else:
        if use == day:
            _move_saved(db, person, question["report"], other_day, day, by)
        else:
            entries = list(db.scalars(select(Entry).where(Entry.report_id == report.id)))
            if report.date == day:
                other = db.get(Report, question["report"])
                set_head_day(report, use, other.date_source if other else "sample")
            _move_entries(entries, day, use)
        db.flush()
        check_again(db, person, report, list(db.scalars(select(Entry).where(
            Entry.report_id == report.id))), knowledge)
    db.flush()
    ask_same_sample(db, person, report, knowledge)


def _move_entries(entries: list[Entry], old: date, new: date) -> None:
    for entry in entries:
        if entry.content.get("date") == old.isoformat():
            entry.content = entry.content | {"date": new.isoformat()}


def _move_saved(db: Session, person: Person, report_id: str, old: date, new: date,
                by: str) -> None:
    """The day of a sample that was imported before was wrong."""
    for kind, table in SAVED.items():
        for one in list(db.scalars(select(table).where(
                table.person_id == person.id, table.report_id == report_id, table.date == old))):
            records.write(db, person, "result" if kind == "value" else "finding", one.id,
                          {"date": new} | ({"date_source": "sample"} if kind == "value" else {}),
                          by)
    report = db.get(Report, report_id)
    if report is not None and report.date == old:
        report.date, report.date_source = new, "sample"
    _move_entries(list(db.scalars(select(Entry).where(Entry.report_id == report_id))), old, new)


def set_head_day(report: Report, day: date, source: str) -> None:
    """Remembers the day before, because the import also moves what was saved with it."""
    if report.imported_at is not None and report.date and (
            day, source) != (report.date, report.date_source):
        report.printed = {"moved_from": report.date.isoformat()} | (report.printed or {})
    report.date, report.date_source = day, source


def hand_over(db: Session, person: Person, knowledge: Knowledge, gone: list, by: str) -> int:
    """Values were deleted. Another report or a hidden copy can hold them as well, and was only
    left out because of them. Those count now. `gone` are copies of the deleted rows."""
    db.expire_all()
    results = [one for one in gone if hasattr(one, "marker_id")]
    quotes = {(one.date, name_key(one.quote)) for one in gone
              if not hasattr(one, "marker_id") and one.quote}
    rows = list(db.scalars(select(Result).where(Result.person_id == person.id)
                           .order_by(Result.created_at, Result.id)))
    count = 0

    def alike(one, other) -> bool:
        return (one.date == other.date and (one.marker_id or name_key(one.name)) == (
            other.marker_id or name_key(other.name))
            and not extract.other_sample(one.time, other.time))

    def equal(one, other) -> bool:
        return extract.same_value(knowledge, knowledge.markers.get(one.marker_id or ""), one, other)

    def covered(one) -> bool:
        return any(other.used and other is not one and alike(one, other) and equal(one, other)
                   for other in rows)

    lost = [one for one in results if one.used]
    hidden = [one for one in rows if not one.used]
    for one in hidden:
        same = [other for other in lost if alike(one, other) and equal(one, other)]
        if same and not covered(one):
            # What a doctor said about the value goes for its copy as well.
            said = next((each.clarified for each in (one, *same) if each.clarified), None)
            records.write(db, person, "result", one.id, {"used": True, "clarified": said}, by)
            count += 1
    # The same sample with another day: see `same_sample`.
    before = _by_day(lost, lambda one: (one.report_id, one.date))
    for (report_id, day), copies in _by_day(
            [one for one in hidden if one.report_id and not one.used],
            lambda one: (one.report_id, one.date)).items():
        for (other, other_day), theirs in before.items():
            if other and other != report_id and 0 < abs((day - other_day).days) <= (
                    extract.SAMPLE_DAYS):
                for one, _other in extract.same_sample(knowledge, copies, theirs):
                    if not one.used and not covered(one):
                        records.write(db, person, "result", one.id, {"used": True}, by)
                        count += 1

    left = defaultdict(list)
    for entry, report in db.execute(select(Entry, Report).join(
            Report, Report.id == Entry.report_id).where(
            Report.person_id == person.id, Entry.decision == "skip", Entry.item_id.is_(None))):
        if is_copy(entry):
            left[report].append(entry)
    for report, entries in left.items():
        if report.imported_at is None:
            if report.state == "review":
                check_again(db, person, report, entries, knowledge)
            continue
        for entry in entries:
            if entry.kind == "finding":
                key = day_of(report, entry.content), name_key(entry.content["quote"])
                if key not in quotes:
                    continue
                quotes.remove(key)
                saved = Finding(person_id=person.id, report_id=report.id,
                                **finding_fields(report, entry))
            else:
                try:
                    fields = result_fields(knowledge, report, entry)
                except Problem:
                    continue
                saved = Result(person_id=person.id, report_id=report.id, **fields,
                               corrected=entry.edited, used=True)
                if names.fasting_open(saved):
                    twin = next((one for one in results if one.marker_id in names.GLUCOSE
                                 and one.date == saved.date and equal(saved, one)), None)
                    if twin:  # somebody has said for that one whether it was fasting
                        saved.marker_id, saved.name = twin.marker_id, twin.name
                source = [one for one in results if alike(saved, one)]
                if not source or covered(saved):
                    continue
                # Somebody did not want to use this value. That still counts.
                source.sort(key=lambda one: not equal(saved, one))  # noqa: B023
                saved.used = source[0].used
                if equal(saved, source[0]):
                    saved.clarified = source[0].clarified
                rows.append(saved)
            db.add(saved)
            db.flush()
            entry.item_id, entry.decision, entry.questions = saved.id, "use", []
            saved.ai = any(one.ai for one in gone) or None
            count += 1
    db.flush()
    return count


def copy_of(row, kind: str) -> SimpleNamespace:
    """What `hand_over` needs of a row that is about to be deleted."""
    return SimpleNamespace(**{name: getattr(row, name) for name in records.FIELDS[kind]})


def _already_there(questions: list[dict]) -> bool:
    """The same value of the same day was saved before. That needs no question."""
    return bool(questions) and all(
        one["code"] == "duplicate" and one["same"] for one in questions)


def open_questions(report: Report, entries: list[Entry]) -> int:
    head = sum(1 for one in (report.printed or {}).get("questions", ())
               if one["code"] != "date_missing" and not one.get("confirmed"))
    asked = [one for one in entries if one.questions and one.decision is None]
    sentences = sum(1 for one in asked if only_finding(one))
    return head + (report.date is None) + len(asked) - sentences + bool(sentences)


def only_finding(entry: Entry) -> bool:
    """A sentence with nothing unclear about it. All of a report are confirmed in one list."""
    return bool(entry.questions) and all(one["code"] == "finding" for one in entry.questions)


def day_of(report: Report, content: dict) -> date | None:
    return date.fromisoformat(content["date"]) if content["date"] else report.date


def result_fields(knowledge: Knowledge, report: Report, entry: Entry) -> dict:
    fields = records.result_fields(knowledge, entry.content | {
        "date": day_of(report, entry.content), "date_source": report.date_source},
        entry.printed.get("name") or None, strict=False)
    return fields | {"page": entry.page or None}


def finding_fields(report: Report, entry: Entry) -> dict:
    content = entry.content
    return {name: content[name] for name in ("title", "quote", "area", "follow_up", "note")} | {
        "date": day_of(report, content), "page": entry.page or None,
        "due": date.fromisoformat(content["due"]) if content["due"] else None}


def import_report(db: Session, person: Person, report: Report, knowledge: Knowledge,
                  by: str) -> int:
    """Confirmed entries become results and findings. All or nothing."""
    entries = list(db.scalars(select(Entry).where(Entry.report_id == report.id)
                              .order_by(Entry.position)))
    if report.state != "review":
        raise Problem(409, "not_in_review")
    if open_questions(report, entries):
        raise Problem(409, "questions_open")
    head, count = dict(report.printed or {}), 0
    moved = head.pop("moved_from", None)
    head.pop("ai", None)
    report.printed = head
    for entry in entries:
        unseen = accepted(entry)
        count += _save(db, person, report, entry, knowledge, by, moved, unseen)
        # The person has finished the review, so everything is confirmed that was not just accepted.
        if entry.ai and not unseen:
            entry.ai = entry.ai | {"confirmed": True}
    report.state, report.imported_at, report.imported_by = "done", now(), by
    db.flush()
    return count


def _save(db: Session, person: Person, report: Report, entry: Entry, knowledge: Knowledge,
          by: str, moved: str | None = None, ai: bool = False) -> int:
    """One answered entry becomes a result or a finding, or changes the one it became before."""
    kind, count = "result" if entry.kind == "value" else "finding", 0
    saved = db.get(SAVED[entry.kind], entry.item_id) if entry.item_id else None
    if saved is not None and moved and not entry.content["date"] and (
            saved.date.isoformat() == moved):  # else somebody corrected it by hand
        records.write(db, person, kind, saved.id, {"date": report.date} | (
            {"date_source": report.date_source} if kind == "result" else {}), by)
        count += 1
    if entry.decision == "skip":
        if saved is not None and kind == "result":
            records.write(db, person, kind, saved.id, {"used": False, "ai": None}, by)
        elif saved is not None:
            # A finding has no "not used". It is deleted, which can be undone.
            records.write(db, person, kind, saved.id, None, by)
            entry.item_id = None
        return count
    if entry.kind == "value":
        fields = result_fields(knowledge, report, entry) | {"corrected": entry.edited}
    else:
        fields = finding_fields(report, entry)
    if saved is None:
        saved = SAVED[entry.kind](person_id=person.id, report_id=report.id, ai=ai or None, **fields)
        db.add(saved)
        db.flush()
        entry.item_id = saved.id
        return count + 1
    if any(one["code"] in REPLACES for one in entry.questions):
        records.write(db, person, kind, saved.id, fields | ({} if ai else {"ai": None}), by)
        # Done. Another import must not replace what is changed later.
        entry.questions = [one for one in entry.questions if one["code"] not in REPLACES]
        count += 1
    elif kind == "result" and entry.content.get("time") and not reading.sample_time(saved.time):
        records.write(db, person, kind, saved.id, {"time": entry.content["time"]}, by)
    if not ai:
        saved.ai = None
    return count


def as_read(entry: Entry) -> dict:
    """The texts as printed, or what the words of another language mean."""
    return {one: entry.printed.get(one, "") for one in ("value", "unit", "range")} | (
        entry.printed.get("meant") or {})


def profile(person: Person) -> Profile:
    return Profile(person.birth_date, person.sex)
