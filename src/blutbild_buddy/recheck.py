"""The check of saved values: every page of a finished report is read again and compared.

The model is not told what is saved. Fixed rules compare both, and where they differ, the model
looks at this one row once more. What is left is shown to a person. Nothing changes by itself.
"""

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from blutbild_buddy import aireview, extract, pdfrows, reading, records, review
from blutbild_buddy.knowledge.lookup import Knowledge, name_key
from blutbild_buddy.models import Check, Entry, Person, Report, Result, now

RULES = 1  # after a change here that finds more, reports count as "not checked" again
TEXTS = ("value", "unit", "range")


@dataclass(eq=False)
class Saved:
    """One value of the report as it is saved now, or that somebody left out or deleted."""

    entry: Entry
    result: Result | None  # None: it does not count, but it is not missing either

    @property
    def page(self) -> int:
        return self.entry.page

    @property
    def name(self) -> str:
        return self.entry.printed.get("name") or self.entry.content["name"]

    @property
    def texts(self) -> dict:
        """As printed on the page, or as it was corrected since."""
        if self.result is None:
            return texts_of(self.entry.printed or self.entry.content)
        saved, printed = texts_of(self.result.printed), self.entry.printed
        meant = printed.get("meant") or {}  # "négatif" is saved as "negative"
        return {one: printed.get(one, "") if meant.get(one) == text else text
                for one, text in saved.items()}

    @property
    def marker(self) -> str | None:
        return self.result.marker_id if self.result else self.entry.content.get("marker_id")


@dataclass
class Doubt:
    """Something that differs, before the model has looked at it once more."""

    kind: str  # differs, missed, not_found, day
    key: str  # of the question
    entry: Entry  # where the model shall look
    around: list[Entry]  # all rows that were read together with it
    saved: Saved | None = None
    read: dict | None = None  # the new reading
    settled: bool = False  # the text of the PDF says the same as the new reading
    undated: bool = False
    day: date | None = None
    was: date | None = None
    results: tuple[str, ...] = ()  # for a day: all values of this sample

    def question(self, headings: dict) -> aireview.Question | None:
        if self.settled or not self.entry.page or not self.entry.printed.get("name"):
            return None
        return aireview.cell(self.entry, self.around, headings, self.key, self.kind == "day")


def texts_of(printed: dict) -> dict:
    return {one: printed.get(one) or "" for one in TEXTS}


def checkable(db: Session, person: Person) -> list[Report]:
    """Finished reports, newest first. The others wait for their own review."""
    return sorted(db.scalars(select(Report).where(
        Report.person_id == person.id, Report.state == "done")),
        key=lambda one: (one.date or one.created_at.date(), one.created_at), reverse=True)


def is_done(check: Check | None, report: Report) -> bool:
    return check is not None and check.at is not None and (check.reading, check.rules) == (
        report.reading, RULES)


def saved_values(db: Session, report: Report) -> list[Saved]:
    results = {one.id: one for one in db.scalars(
        select(Result).where(Result.report_id == report.id))}
    found = []
    for entry in db.scalars(select(Entry).where(
            Entry.report_id == report.id, Entry.kind == "value").order_by(Entry.position)):
        result = results.pop(entry.item_id, None)
        found.append(Saved(entry, result if result is not None and result.used else None))
    for one in results.values():  # its line is gone, for example after "read again"
        if one.page:
            found.append(Saved(Entry(
                id=one.id, page=one.page, position=len(found), reading=1, kind="value",
                printed=one.printed, questions=[],
                content={"marker_id": one.marker_id, "name": one.name}),
                one if one.used else None))
    return found


# What the text of a PDF says about a page, without the model


def text_agrees(knowledge: Knowledge, saved: list[Saved], lines: list[pdfrows.Line]) -> bool:
    """Every value of the page stands in the text, in its row and column, and no row of a known
    test is left over. `saved` are all values of this page."""
    if not lines:
        return False
    rows, columns, places = [], {}, {}
    for place, one in enumerate(saved):
        printed, texts = one.entry.printed, one.texts
        index = columns.setdefault(_column(one.entry), len(columns) + 1)
        same = (one.name, printed.get("heading", ""), texts["unit"], texts["range"])
        cell = extract.Cell.model_construct(column=index, text=texts["value"])
        if rows and rows[-1][0] == same and all(
                each.column != index for each in rows[-1][1].values):
            rows[-1][1].values.append(cell)
        else:
            rows.append((same, extract.Row.model_construct(
                name=same[0], heading=same[1], unit=same[2], range=same[3], values=[cell])))
        places[place] = len(rows) - 1, index
    headers = {columns[_column(one.entry)]: one.entry.printed.get("column", "") for one in saved}
    page = extract.Page.model_construct(rows=[row for _same, row in rows], columns=[
        extract.Column.model_construct(index=index, header=header, role="result")
        for index, header in headers.items()])
    proven = pdfrows.compare(page, lines).proven
    if any(places[place] not in proven for place, one in enumerate(saved) if one.result):
        return False
    known = {name_key(name) for one in saved
             for name in (one.name, one.entry.printed.get("heading", ""))}
    return not any(_is_test(knowledge, name) for name in pdfrows.names_with_values(lines)
                   if not any(name_key(name) in one for one in known))


def _is_test(knowledge: Knowledge, name: str) -> bool:
    return any(found and certain for found, certain in (
        knowledge.recognize(name, material) for material in ("blood", "urine")))


# Comparing with the new reading


def _column(entry: Entry) -> str:
    """Older versions of the app did not save the name of the sample."""
    if "sample" in entry.printed:
        return name_key(entry.printed["sample"])
    header = entry.printed.get("column", "")
    return name_key(f"1 {header}") if header else ""


def _pairs(knowledge: Knowledge, saved: list[Saved], fresh: list[Entry],
           days: dict[int, date | None]) -> list[tuple[Saved | None, Entry | None]]:
    """Which new line is which saved value, on one page. The clearest ones first."""
    one_column = min(len({_column(one.entry) for one in saved}),
                     len({_column(one) for one in fresh})) <= 1

    def name(one: Saved, new: Entry) -> bool:
        return name_key(one.name) == name_key(new.printed["name"])

    def column(one: Saved, new: Entry) -> bool:
        return _column(one.entry) == _column(new)

    def row(one: Saved, new: Entry) -> bool:
        return aireview.same_row(knowledge, one.marker, one.texts, texts_of(new.printed))

    def unit(one: Saved, new: Entry) -> bool:
        return aireview.same_unit(knowledge, one.texts["unit"], new.printed["unit"], one.marker)

    def day(one: Saved, new: Entry) -> bool:
        return one.result is not None and one.result.date == days[id(new)]

    rounds = (
        lambda one, new: name(one, new) and column(one, new) and row(one, new),
        lambda one, new: name(one, new) and column(one, new) and unit(one, new),
        lambda one, new: name(one, new) and column(one, new),
        lambda one, new: name(one, new) and row(one, new),
        lambda one, new: name(one, new) and day(one, new),
        lambda one, new: bool(one.marker) and one.marker == new.content["marker_id"]
        and unit(one, new) and (column(one, new) or day(one, new)),
        # The name was read differently, but everything else is the same.
        lambda one, new: column(one, new) and bool(one.texts["range"]) and row(one, new),
        lambda one, new: one_column and name(one, new),
    )
    left, open_ones, found = list(saved), list(fresh), []
    for fits in rounds:
        for new in list(open_ones):
            hit = next((one for one in left if fits(one, new)), None)
            if hit:
                found.append((hit, new))
                left.remove(hit)
                open_ones.remove(new)
    return [*found, *((one, None) for one in left), *((None, one) for one in open_ones)]


def compare(knowledge: Knowledge, person: Person, report: Report, saved: list[Saved],
            pages: list[tuple[int, extract.Page, None, str]], known: extract.Known,
            lines: dict[int, list]) -> list[Doubt]:
    """`pages` are those that the model has read again."""
    if not pages:
        return []
    head, found = extract.entries(knowledge, pages, known, None, lines)
    american = extract.month_first(pages, known)
    fresh = [Entry(id=f"new{place}", report_id=report.id, reading=1, position=place, **one)
             for place, one in enumerate(found) if one["kind"] == "value"]
    asked = {one["code"]: {each["id"] for each in one["samples"]}
             for one in head["questions"] if one["code"] in ("column_day", "column_role")}
    undated = asked.get("column_day", set())
    # The day of the whole report only says something if it is the day of the sample.
    head_day = date.fromisoformat(head["date"]) if head["date"] and (
        head["date_source"] == "sample") else None

    def day_of(new: Entry) -> date | None:
        if new.printed.get("sample") in undated and new.printed["sample"]:
            return None
        return date.fromisoformat(new.content["date"]) if new.content["date"] else head_day

    days = {id(new): day_of(new) for new in fresh}
    doubts, moved = [], defaultdict(list)
    somewhere = [one for one in saved if not one.page]  # typed in without a page
    for number, *_rest in pages:
        mine = [one for one in saved if one.page == number]
        news = [one for one in fresh if one.page == number]
        for one, new in _pairs(knowledge, [*mine, *somewhere], news, days):
            if one in somewhere and new is not None:
                somewhere.remove(one)
            if new is None:
                if one.result and one.page:
                    doubts.append(Doubt("not_found", f"saved:{one.entry.id}", one.entry,
                                        [each.entry for each in mine], one))
                continue
            texts = texts_of(new.printed)
            proven = bool(new.printed.get("proven"))
            if one is None:
                if not _is_note(new) and not _is_reference(new, asked) and not _elsewhere(new) and (
                        reading.value(texts["value"], knowledge, texts["unit"] or None).kind
                        != "none"):
                    doubts.append(Doubt(
                        "missed", f"new:{number}:{new.position}", new, news, None, texts, proven,
                        bool(new.printed["sample"]) and new.printed["sample"] in undated))
                continue
            if one.result is None:
                continue
            if not aireview.same_row(knowledge, one.marker, one.texts, texts):
                doubts.append(Doubt("differs", f"new:{number}:{new.position}", new, news, one,
                                    texts, proven))
            day = days[id(new)]
            if day and day != one.result.date and american is not None and (
                    records.possible_day(day, person.birth_date)):
                moved[one.result.date, day].append((one, new, news))
    for (was, day), members in moved.items():
        one, new, news = members[0]
        doubts.append(Doubt("day", f"day:{new.page}:{new.position}", new, news, one, day=day,
                            was=was, results=tuple(each.result.id for each, *_new in members)))
    return doubts


def _is_note(new: Entry) -> bool:
    return new.decision == "skip" and not new.questions


def _is_reference(new: Entry, asked: dict[str, set]) -> bool:
    return bool(new.printed["sample"]) and new.printed["sample"] in asked.get("column_role", ())


def _elsewhere(new: Entry) -> bool:
    """Saved from another report, or read twice on this page."""
    return any(one["code"] == "duplicate" and one["same"] for one in new.questions)


# What is left after the second look


def _vote(knowledge: Knowledge, marker: str | None, saved: dict, read: dict,
          third: dict | None) -> tuple[dict, bool]:
    """(the row as two of three say, whether that is so for all of its parts)"""
    def agree(part: str, left: dict, right: dict) -> bool:
        if part == "unit":
            return aireview.same_unit(knowledge, left["unit"], right["unit"], marker)
        same = aireview.same_value if part == "value" else aireview.same_range
        return same(knowledge, left[part], right[part], left["unit"])

    row, sure = {}, True
    for part in TEXTS:
        if agree(part, saved, read) or third and agree(part, saved, third):
            row[part] = saved[part]
        else:
            row[part] = read[part]
            sure = sure and third is not None and agree(part, read, third)
    return row, sure


def _short(*parts) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:24]


def value_key(result_id: str, texts: dict) -> str:
    """A person has compared this value with the report."""
    return f"value:{result_id}:{_short(texts)}"


def judge(knowledge: Knowledge, doubt: Doubt, answer: dict | None) -> dict | None:
    """What a person gets to see. None: there is nothing left to say."""
    third = texts_of(answer) if answer and answer["clear"] and answer["value"] else None
    entry, one = doubt.entry, doubt.saved
    found = {"kind": doubt.kind, "page": entry.page, "column": entry.printed.get("column", ""),
             "name": entry.printed.get("name") or entry.content["name"],
             "marker": one.marker if one else entry.content["marker_id"]}
    if doubt.kind == "day":
        if not answer or not answer["clear"] or reading.day_order(answer["date"]) == "either" or (
                reading.day(answer["date"]) != doubt.day):
            return None  # the day was read differently only once
        days = {"was": doubt.was.isoformat(), "day": doubt.day.isoformat()}
        return found | days | {"key": f"day:{_short(*days.values())}", "sure": True,
                               "results": list(doubt.results)}
    if doubt.kind == "missed":
        if not doubt.settled and answer and not answer["value"]:
            return None  # the row is not there
        sure = doubt.settled or third is not None and aireview.same_row(
            knowledge, entry.content["marker_id"], doubt.read, third)
        key = _short(entry.page, name_key(found["name"]), _column(entry), doubt.read["value"])
        return found | {
            "key": f"missed:{key}", "sure": sure, "read": doubt.read,
            "other": None if sure else third, "results": [],
            "undated": doubt.undated, "content": entry.content, "printed": entry.printed}
    saved = texts_of(one.result.printed)
    found |= {"key": value_key(one.result.id, saved), "results": [one.result.id], "saved": saved}
    if doubt.kind == "not_found":
        if third is None:
            return found | {"sure": False, "read": None, "other": None}
        if aireview.same_row(knowledge, one.marker, one.texts, third):
            return None
        return found | {"kind": "differs", "sure": False, "read": third, "other": None}
    row, sure = (doubt.read, True) if doubt.settled else _vote(
        knowledge, one.marker, one.texts, doubt.read, third)
    if aireview.same_row(knowledge, one.marker, one.texts, row):
        return None
    # A part that agrees stays as it is saved.
    row = {part: saved[part] if row[part] == one.texts[part] else row[part] for part in TEXTS}
    return found | {"sure": sure, "read": row, "other": None if sure else third}


# What was found


def write_down(db: Session, report: Report, found: list[dict], values: int, unread: list[int],
               model: str) -> None:
    """Replaces what the last check has found. Unread pages: the check is not finished."""
    check = db.get(Check, report.id)
    check.found, check.values, check.model = found, values, model
    check.reading, check.rules = report.reading, RULES
    check.unread, check.at = unread, None if unread else now()
    if not unread:
        check.work = {}
    db.flush()


def open_items(check: Check, report: Report, results: dict[str, Result]) -> list[dict]:
    """Without what a person has answered, and what was changed in the meantime."""
    if report.state != "done" or check.reading != report.reading:
        return []
    found = []
    for one in check.found:
        if one["key"] in check.kept:
            continue
        mine = [results[name] for name in one["results"] if name in results
                and results[name].used]
        if one["kind"] == "day":
            mine = [each for each in mine if each.date.isoformat() == one["was"]]
        elif one["kind"] != "missed":
            mine = [each for each in mine if texts_of(each.printed) == one["saved"]]
        if mine or one["kind"] == "missed":
            found.append(one | {"report_id": report.id, "results": [each.id for each in mine]})
    return found


def _keep(check: Check, *keys: str) -> None:
    check.kept = [*check.kept, *(one for one in keys if one not in check.kept)]


def keep(db: Session, check: Check, item: dict) -> None:
    """What is saved is right. A person has compared it, so it is confirmed as well."""
    _keep(check, item["key"])
    if item["kind"] in ("differs", "not_found"):
        for name in item["results"]:
            review.confirm_saved(db, db.get(Result, name))


def accept(db: Session, person: Person, report: Report, check: Check, item: dict,
           knowledge: Knowledge, by: str, content: dict | None = None) -> None:
    """`content`: a missed value as a person has corrected it."""
    if item["kind"] == "missed":
        _add(db, person, report, item, knowledge, by, content or item["content"])
        _keep(check, item["key"])
        return
    for name in item["results"]:
        change = {"date": date.fromisoformat(item["day"]), "date_source": "sample"} if (
            item["kind"] == "day") else item["read"]
        result, seen = db.get(Result, name), item["kind"] != "day"
        was_ai = result.ai
        records.change_result(db, person, knowledge, name, change, by, seen)
        if seen:
            review.confirm_saved(db, result, was_ai)
            _keep(check, value_key(name, texts_of(result.printed)))


def _add(db: Session, person: Person, report: Report, item: dict, knowledge: Knowledge, by: str,
         content: dict) -> None:
    last = max(db.scalars(select(Entry.position).where(Entry.report_id == report.id)), default=0)
    entry = Entry(report_id=report.id, reading=report.reading, page=item["page"],
                  position=last + 1, kind="value", printed=item["printed"], content=content,
                  questions=[], decision="use")
    entry.edited = any(content[one] != text for one, text in review.as_read(entry).items())
    fields = review.result_fields(knowledge, report, entry)
    db.add(entry)
    saved = records.write(db, person, "result", None, fields | {
        "report_id": report.id, "corrected": entry.edited}, by)
    entry.item_id = saved.id
    db.flush()
