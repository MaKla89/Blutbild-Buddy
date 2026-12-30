"""Tables with one measured value in each row, such as blood glucose and weight from home.

Fixed rules read the known headings and every number. Unknown columns are named by the language
model or a person in the preview, and nothing is saved before the import is confirmed. What is
different for each kind of table is in glucose_file.py and weight_file.py.
"""

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from blutbild_buddy import reading
from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.knowledge.model import Marker
from blutbild_buddy.sheets import Found, cell, padded, refused, width

_UNIT = re.compile(r"\beinheit(en)?\b|\bunits?\b", re.IGNORECASE)


@dataclass(frozen=True)
class Kind:
    """What is different for blood glucose and for weight."""

    roles: tuple[str, ...]
    role_of: Callable[[str], str | None]  # what a heading says about its column
    name: re.Pattern  # what a heading calls the measured value
    unit: re.Pattern  # a unit in a heading
    reading: type
    possible: Callable[[Knowledge, Marker, float, str], bool]


@dataclass
class Layout:
    header: int  # the row with the headings, -1 without one
    roles: list[str]
    certain: bool = False

    @property
    def usable(self) -> bool:
        return "date" in self.roles and "value" in self.roles


def headings(value: str, **more: str) -> list[tuple[str, re.Pattern]]:
    """The roles of columns, and what their headings are called. The first one counts."""
    return [(role, re.compile(text, re.IGNORECASE)) for role, text in (
        ("time", r"\btime of day\b|\btageszeit\b"),
        ("date", r"time ?stamp|zeitstempel|\bdat(e|um|a|o)\b|\btag\b|\bday\b"
                 r"|\bjour\b|\bgiorno\b|\bd[ií]a\b|fecha"),
        ("time", r"\buhrzeit\b|\bzeit\b|\btime\b|\bheure\b|\bhora\b|\bora\b|\btijd\b"),
        ("value", value),
        ("unit", _UNIT.pattern),
        *more.items(),
        ("note", r"\bnot[aei]|\bnotiz\b|bemerk|kommentar|comment|remark"),
    )]


def names_value(kind: Kind, heading: str) -> bool:
    """Whether a heading names what was measured, and not only its unit."""
    return bool(kind.name.search(heading)) and (
        bool(kind.unit.search(heading)) or not _UNIT.search(heading))


def _roles(kind: Kind, row: list[str]) -> list[str | None]:
    """A column that names what was measured is better than one that is only called "Value"."""
    roles = [kind.role_of(one) if one else None for one in row]
    named = [role == "value" and bool(kind.name.search(one))
             for role, one in zip(roles, row, strict=True)]
    if any(named):
        roles = [None if role == "value" and not sure else role
                 for role, sure in zip(roles, named, strict=True)]
    return roles


def layout(kind: Kind, rows: list[list[str]]) -> Layout:
    """What the headings say. Without known headings, the preview asks for the columns."""
    columns, best = width(rows), None
    for index, row in enumerate(rows[:40]):
        roles = _roles(kind, padded(row, columns))
        known = {one for one in roles if one}
        if {"date", "value"} <= known and (best is None or len(known) > best[1]):
            best = (index, len(known), roles)
    if best:
        index, _count, roles = best
        return Layout(index, roles, True)
    return Layout(-1, [None] * columns)


def named(kind: Kind, content: dict) -> bool:
    """Whether the headings of a table say what was measured, and when."""
    for rows in (one["rows"] for one in content["sheets"] if one["rows"]):
        found = layout(kind, rows)
        if found.certain and any(role == "value" and kind.name.search(one) for role, one in zip(
                found.roles, rows[found.header], strict=False)):
            return True
    return False


def understand(kind: Kind, content: dict, today: date, knowledge: Knowledge,
               about: Callable[[str], tuple[Marker, dict] | None],
               roles: list[str] | None = None, month_first: bool | None = None,
               earliest: date | None = None, default_unit: str | None = None) -> Found | None:
    """The readings of the largest sheet. The others are left for an import of their own.

    `about`: the marker for the text in the column "context", and what else belongs into the
    reading. `roles`: what a person or the language model said. `earliest`: the date of birth.
    """
    tables = [one for one in content["sheets"] if one["rows"]]
    if not tables:
        return None
    table = max(tables, key=lambda one: len(one["rows"]))
    rows = table["rows"]
    found = Found(layout(kind, rows), rows)
    if roles is not None:
        found.layout = Layout(found.layout.header, padded(roles, width(rows)), True)
        if found.layout.header < 0 and not any(re.search(r"\d", one) for one in rows[0]):
            # Unknown headings are skipped only when they contain no data.
            found.layout.header = 0
    days = found.layout.roles.index("date") if "date" in found.layout.roles else None
    found.order = reading.table_order(cell(row, days) for row in rows[found.layout.header + 1:])
    first = found.order == "month" if month_first is None else month_first
    good, bad = _rows(kind, rows, found.layout, first, today, earliest, knowledge, about,
                      default_unit)
    found.readings = sorted(_once(good), key=lambda one: (
        one.day, one.time or "", _context(one) or ""))
    found.problems = [one | {"sheet": table["name"]} for one in bad]
    found.skipped = [one["name"] for one in tables if one is not table]
    return found


def _rows(kind: Kind, rows: list[list[str]], found: Layout, month_first: bool, today: date,
          earliest: date | None, knowledge: Knowledge,
          about: Callable[[str], tuple[Marker, dict] | None],
          default_unit: str | None) -> tuple[list, list[dict]]:
    good, bad = [], []
    indexes = {role: found.roles.index(role) for role in set(found.roles) if role}
    values = [index for index, role in enumerate(found.roles) if role == "value"]
    head = rows[found.header] if found.header >= 0 else []
    units = {index: match[0] for index in values
             if (match := kind.unit.search(cell(head, index)))}
    for number, row in enumerate(rows[found.header + 1:], found.header + 2):
        printed_day = reading.table_day(cell(row, indexes.get("date")))
        # Some meters have one column for each way of measuring. One of them is filled.
        place = next((one for one in values if cell(row, one).strip()), None)
        if not printed_day.strip() and place is None:
            continue

        def refuse(code: str, number=number, row=row) -> None:
            bad.append(refused(number, row, code))

        day = reading.day(printed_day, month_first)
        if day is None:
            refuse("date")
            continue
        if day > today:
            refuse("future")
            continue
        if earliest and day < earliest:
            refuse("early")
            continue
        known = about(cell(row, indexes.get("context")))
        if known is None:
            refuse("context")
            continue
        marker, more = known
        parsed = reading.value(cell(row, place), knowledge, default_unit)
        if parsed.kind != "number" or parsed.value is None or parsed.sign:
            refuse("numbers")
            continue
        unit = reading.unit_of(
            cell(row, indexes.get("unit")) or parsed.rest or units.get(place) or default_unit or "",
            knowledge, marker)
        if unit is None or unit not in marker.units:
            refuse("unit")
            continue
        # The reading keeps its number and its unit. Only averages and comparisons convert them.
        if not kind.possible(knowledge, marker, parsed.value, unit):
            refuse("odd")
            continue
        good.append(kind.reading(
            day=day, value=parsed.value, unit=unit, note=cell(row, indexes.get("note"))[:200],
            time=reading.clock(cell(row, indexes.get("time"))) or reading.sample_time(printed_day),
            **more))
    return good, bad


def _context(one) -> str | None:
    """Only readings of blood glucose have one."""
    return getattr(one, "context", None)


def _key(one) -> tuple:
    return one.day, _context(one), round(one.value, 6), one.unit


def _once(readings: list) -> list:
    """Without rows that stand twice in the file, as in readings of two exports in one table.
    Without a time, two equal ones can both be real."""
    seen, rows = set(), []
    for one in readings:
        key = one.time, _key(one)
        if one.time is None or key not in seen:
            rows.append(one)
        seen.add(key)
    return rows


def compare(readings: list, saved: list) -> tuple[list, list[tuple]]:
    """(what is new, each other reading with the saved one that is the same).

    Equal readings without a time can both be real, so each saved one counts once.
    """
    free = defaultdict(list)
    for row in saved:
        free[row.time, _key(row)].append(row)
    fresh, known = [], []
    for one in readings:
        same = free[one.time, _key(one)]
        if same:
            known.append((one, same.pop(0)))
        else:
            fresh.append(one)
    return fresh, known
