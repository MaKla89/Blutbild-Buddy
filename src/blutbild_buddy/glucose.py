"""Home blood glucose readings and their fixed-rule averages.

A meter reading is not a laboratory result. It keeps its measurement context and
original unit; only an average of the readings of one context enters the assessment.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select

from blutbild_buddy.assess import months_before
from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.pressure import Average

CONTEXTS = ("fasting", "before_meal", "after_meal", "bedtime", "random")
MONTHS = 6


@dataclass(frozen=True)
class Reading:
    day: date
    time: str | None
    context: str
    value: float
    unit: str
    note: str = ""

    @property
    def marker_id(self) -> str:
        return marker_id(self.context)


def marker_id(context: str) -> str:
    return f"glucose_home_{context}"


def readings(db, person) -> list[Reading]:
    """All readings which have not been removed, oldest first."""
    from blutbild_buddy.models import GlucoseReading

    one = GlucoseReading
    rows = db.execute(
        select(one.day, one.time, one.context, one.value, one.unit, one.note)
        .where(one.person_id == person.id, one.removed.is_(False))
        .order_by(one.day, one.time, one.id))
    return [Reading(*row) for row in rows]


def averages(rows: list[Reading], knowledge: Knowledge, today: date) -> list[Average]:
    """One average per context, over the last six calendar months.

    The newest reading decides the display unit. A checked conversion makes values
    in mg/dl and mmol/l comparable. If there is only one reading, its value is used
    without rounding or weighting.
    """
    start = months_before(today, MONTHS)
    groups = defaultdict(list)
    for one in rows:
        if start <= one.day <= today:
            groups[one.context].append(one)
    found = []
    for context in CONTEXTS:
        group = groups.get(context, [])
        if not group:
            continue
        marker = knowledge.markers.get(marker_id(context))
        if marker is None:
            continue
        unit = group[-1].unit
        converted = []
        for one in group:
            value = knowledge.convert(marker, one.value, one.unit, unit)
            if value is None:
                break
            converted.append(value)
        if len(converted) != len(group):
            # Do not silently drop a value whose unit cannot be converted.
            continue
        value = converted[0] if len(converted) == 1 else round(
            sum(converted) / len(converted), 2)
        last = group[-1]
        found.append(Average(
            f"glucose:{context}:{last.day.isoformat()}", marker_id(context), last.day,
            value, unit, group[0].day, len({one.day for one in group}), len(group),
            average_period=f"{MONTHS} months"))
    return found
