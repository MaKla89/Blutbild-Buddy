"""Home blood glucose readings and their fixed-rule averages.

A meter reading is not a laboratory result. It keeps its measurement context and
original unit. The average of each context enters the assessment, and so do single readings
beyond a checked limit, because an average would hide them.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select

from blutbild_buddy.assess import ADULT, Profile, Risk, months_before
from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.pressure import Average

CONTEXTS = ("fasting", "before_meal", "after_meal", "bedtime", "random")
MONTHS = 6
RECENT_DAYS = 30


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


def _beyond(knowledge: Knowledge, one: Reading, side: str) -> bool:
    marker = knowledge.markers.get(one.marker_id)
    for limit in marker.limits if marker else ():
        if (limit.level, limit.side, limit.review.state) == ("act_soon", side, "checked"):
            bound = knowledge.convert(marker, limit.value, limit.unit, one.unit)
            if bound is not None:
                return one.value < bound if side == "below" else one.value > bound
    return False


def risks(knowledge: Knowledge, profile: Profile, rows: list[Reading], today: date) -> list[Risk]:
    """Single readings of the last days beyond a checked limit, for all contexts together."""
    age = profile.age(today)
    if age is not None and age < ADULT:  # the limits come from sources about adults
        return []
    late = [one for one in rows if today - timedelta(RECENT_DAYS) < one.day <= today]
    found = []
    for name, side in (("low", "below"), ("high", "above")):
        very = [one for one in late if _beyond(knowledge, one, side)]
        if not very:
            continue
        # One reading alone can be a mistake, or be over by now. Without a time, the order
        # within a day is unknown, so every reading of the newest day counts as the newest.
        newest = late[-1].day
        again = len(very) > 1 or very[-1] is late[-1] or (
            very[-1].day == newest
            and any(one.time is None for one in late if one.day == newest))
        last = very[-1]
        contexts = {one.context for one in very}
        found.append(Risk(
            f"glucose:{name}", "readings", "act" if again else "discuss",
            knowledge.markers[last.marker_id].area,
            f"glucose_{name}" if again else f"glucose_{name}_once",
            [marker_id(one) for one in CONTEXTS if one in contexts], newest=last.day,
            detail={"value": last.value, "unit": last.unit, "day": last.day.isoformat(),
                    "count": len(very)}))
    return found
