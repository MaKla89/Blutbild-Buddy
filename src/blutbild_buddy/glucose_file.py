"""Fixed-rule reading of CSV and Excel tables with home glucose readings.

The language model is not needed for the known headings. Unknown columns can be
mapped by a person in the preview; nothing is saved before the import is confirmed.
"""

import re
from dataclasses import dataclass, field
from datetime import date

from blutbild_buddy import reading
from blutbild_buddy.glucose import CONTEXTS, Reading
from blutbild_buddy.knowledge.lookup import Knowledge

ROLES = ("date", "time", "value", "unit", "context", "note", "")
_HEADINGS = [(role, re.compile(text, re.IGNORECASE)) for role, text in (
    ("date", r"\bdat(e|um|a|o)\b|\btag\b|\bday\b|\bjour\b|\bgiorno\b|\bd[ií]a\b|fecha"),
    ("time", r"\buhrzeit\b|\bzeit\b|\btime\b|\bheure\b|\bhora\b|\bora\b|\btijd\b"),
    ("value", r"blutzucker|blood ?glucose|\bglucose\b|\bzucker\b|messwert|\bvalue\b|\breadings?\b"),
    ("unit", r"\beinheit\b|\bunit\b|\beinheiten\b"),
    ("context", r"messsituation|\bkontext\b|\bcontext\b|\bsituation\b|mahlzeit|\bmeal\b"),
    ("note", r"\bnot[aei]|\bnotiz\b|bemerk|kommentar|comment|remark"),
)]
_CONTEXT_WORDS = {
    "fasting": ("fasting", "nüchtern", "nuechtern", "fastend"),
    "before_meal": ("before meal", "before meals", "preprandial", "vor mahlzeit", "vor dem essen"),
    "after_meal": ("after meal", "after meals", "postprandial", "nach mahlzeit", "nach dem essen"),
    "bedtime": ("bedtime", "at bedtime", "schlafenszeit", "zum schlafengehen"),
    "random": ("random", "any time", "beliebig", "zu beliebiger zeit", "unspecified"),
}


@dataclass
class Layout:
    header: int
    roles: list[str]
    certain: bool = False

    @property
    def usable(self) -> bool:
        return "date" in self.roles and "value" in self.roles


@dataclass
class Found:
    layout: Layout
    rows: list[list[str]]
    readings: list[Reading] = field(default_factory=list)
    problems: list[dict] = field(default_factory=list)
    order: str | None = None
    skipped: list[str] = field(default_factory=list)


def role_of(heading: str) -> str | None:
    text = heading.casefold().strip()
    return next((role for role, words in _HEADINGS if words.search(text)), None)


def _width(rows: list[list[str]]) -> int:
    return max((len(one) for one in rows), default=0)


def _padded(row: list[str], width: int) -> list[str]:
    return [*row, *[""] * (width - len(row))]


def layout(rows: list[list[str]]) -> Layout:
    width = _width(rows)
    best = None
    for index, row in enumerate(rows[:40]):
        roles = [role_of(one) if one else None for one in _padded(row, width)]
        known = {one for one in roles if one}
        if {"date", "value"} <= known and (best is None or len(known) > best[1]):
            best = (index, len(known), roles)
    if best:
        index, _count, roles = best
        return Layout(index, roles, True)
    # Without headings, let the person choose columns in the preview.
    return Layout(-1, [None] * width, False)


def _context(text: str) -> str | None:
    plain = re.sub(r"\s+", " ", text.casefold().strip())
    if plain in CONTEXTS:
        return plain
    for context in CONTEXTS:
        if plain in _CONTEXT_WORDS[context]:
            return context
    return None


def _cell(row: list[str], index: int | None) -> str:
    return row[index] if index is not None and index < len(row) else ""


def _rows(rows: list[list[str]], found: Layout, month_first: bool, today: date,
          earliest: date | None, knowledge: Knowledge, default_context: str,
          default_unit: str | None) -> tuple[list[Reading], list[dict]]:
    good, bad = [], []
    roles = found.roles
    indexes = {role: roles.index(role) for role in set(roles) if role}
    for number, row in enumerate(rows[found.header + 1:], found.header + 2):
        def refuse(code: str, number=number, row=row) -> None:
            bad.append({"row": number, "code": code,
                        "text": " | ".join(one for one in row if one)[:160]})

        printed_day = _cell(row, indexes.get("date"))
        if not printed_day.strip():
            continue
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
        context_text = _cell(row, indexes.get("context"))
        context = _context(context_text) if context_text.strip() else default_context
        if context not in CONTEXTS:
            refuse("context")
            continue
        marker = knowledge.markers.get(f"glucose_home_{context}")
        if marker is None:
            refuse("context")
            continue
        value_text = _cell(row, indexes.get("value"))
        parsed = reading.value(value_text, knowledge, default_unit)
        if parsed.kind != "number" or parsed.value is None or parsed.sign:
            refuse("numbers")
            continue
        unit_text = _cell(row, indexes.get("unit")) or parsed.rest or default_unit or ""
        unit = reading.unit_of(unit_text, knowledge, marker)
        if unit is None or (marker and unit not in marker.units):
            refuse("unit")
            continue
        # Keep the original numeric value and unit. Only averages convert units.
        in_mg_dl = knowledge.convert(marker, parsed.value, unit, "mg/dl")
        if in_mg_dl is None or not 0 < in_mg_dl <= 2000:
            refuse("odd")
            continue
        good.append(Reading(day, reading.clock(_cell(row, indexes.get("time"))) or None,
                            context, parsed.value, unit,
                            _cell(row, indexes.get("note"))[:200]))
    return good, bad


def understand(content: dict, today: date, roles: list[str] | None = None,
               month_first: bool | None = None, earliest: date | None = None,
               knowledge: Knowledge | None = None, default_context: str = "random",
               default_unit: str | None = None) -> Found | None:
    """Read the main sheet. Other sheets are left for a separate import."""
    if knowledge is None:
        raise ValueError("knowledge is required")
    tables = [one for one in content["sheets"] if one["rows"]]
    if not tables:
        return None
    table = max(tables, key=lambda one: len(one["rows"]))
    name, rows = table["name"], table["rows"]
    found = Found(layout(rows), rows)
    if roles is not None:
        if set(roles) - set(ROLES):
            raise ValueError("unknown column role")
        found.layout = Layout(found.layout.header,
                              [*roles, *[""] * _width(rows)][:_width(rows)], True)
        if found.layout.header < 0 and rows and not any(
                re.search(r"\d", cell) for cell in rows[0]):
            # Unknown headings are skipped only when they contain no data.
            found.layout.header = 0
    found.order = next((reading.day_order(row[index])
                        for row in rows[found.layout.header + 1:]
                        for index, role in enumerate(found.layout.roles)
                        if role == "date" and index < len(row) and reading.day_order(row[index])),
                       None)
    first = found.order == "month" if month_first is None else month_first
    good, bad = _rows(rows, found.layout, first, today, earliest, knowledge,
                      default_context, default_unit)
    found.readings = sorted(good, key=lambda one: (one.day, one.time or "", one.context))
    found.problems = [one | {"sheet": name} for one in bad]
    if len(tables) > 1:
        found.skipped = [one["name"] for one in tables if one["rows"] is not rows]
    return found


def compare(rows: list[Reading], saved) -> tuple[
        list[Reading], list[tuple[Reading, object]], list[object]]:
    """Match imports one-to-one, including rows without a time.

    Equal readings without a time can both be real, so each saved row is used once.
    """
    candidates: dict[tuple, list] = {}
    for row in saved:
        key = (row.day, row.context, round(row.value, 6), row.unit)
        candidates.setdefault(key, []).append(row)
    used: set[int] = set()
    fresh, known, removed = [], [], []
    for one in rows:
        key = (one.day, one.context, round(one.value, 6), one.unit)
        possible = [row for row in candidates.get(key, []) if id(row) not in used]
        same_time = [row for row in possible if row.time == one.time]
        row = (same_time or [None])[0]
        if row is None:
            fresh.append(one)
            continue
        used.add(id(row))
        known.append((one, row))
        if row.removed:
            removed.append(row)
    return fresh, known, removed
