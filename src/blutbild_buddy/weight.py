"""Home weight readings, their charts, the BMI and fixed-rule risks.

A scale reading is not a laboratory result. It keeps its original unit; charts
and comparisons convert with the checked kg/lb conversion of the knowledge
package. Weight belongs to no body-map area: its risks appear on the risk list
and in the report for the doctor, not as the status of an area.
"""

from dataclasses import dataclass, replace
from datetime import date

from sqlalchemy import select

from blutbild_buddy.assess import ADULT, Profile, Risk, months_before
from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.knowledge.model import Marker
from blutbild_buddy.pressure import charts, simple, value_point

MARKER = "weight"
BMI = "bmi"
OBESITY = "weight:obesity"  # the key of the risk
# What a doctor said about the BMI counts until the BMI reaches the next one of these, or the weight
# is so many percent higher. Classes II and III of obesity in adults, compared by an AI on
# 2026-12-30 with the MSD Manual (professional, "Obesity"), never by a doctor.
NEXT_CLASSES = (35, 40)
CLEARLY_HEAVIER = 5
# No body-map area on purpose: the risks must not change the status of an area.
AREA = "weight"
# The windows of the checked clear_change sources, before the newest reading: 6 to 12 months for
# a slow loss, and everything after that for a faster one.
LOSS_WINDOW = (6, 12)
# A broad data-check limit, not a medical reference range, as in the profile before.
MIN_KG, MAX_KG = 0.3, 600


@dataclass(frozen=True)
class Reading:
    day: date
    time: str | None
    value: float
    unit: str
    note: str = ""


def readings(db, person) -> list[Reading]:
    """All readings which have not been removed, oldest first."""
    from blutbild_buddy.models import WeightReading

    one = WeightReading
    rows = db.execute(
        select(one.day, one.time, one.value, one.unit, one.note)
        .where(one.person_id == person.id, one.removed.is_(False))
        .order_by(one.day, one.time, one.id))
    return [Reading(*row) for row in rows]


def marker(knowledge: Knowledge) -> Marker | None:
    """The weight marker of the package, if this package has one."""
    return knowledge.markers.get(MARKER)


def possible(knowledge: Knowledge, known: Marker, value: float, unit: str) -> bool:
    kg = knowledge.convert(known, value, unit, "kg")
    return kg is not None and MIN_KG <= kg <= MAX_KG


def in_unit(knowledge: Knowledge, one: Reading, unit: str) -> float | None:
    known = marker(knowledge)
    if known is None:
        return None
    return knowledge.convert(known, one.value, one.unit, unit)


def in_kg(knowledge: Knowledge, one: Reading) -> float | None:
    return in_unit(knowledge, one, "kg")


def display_unit(rows: list[Reading]) -> str:
    """The newest reading decides the display unit."""
    return rows[-1].unit if rows else "kg"


def course(rows: list[Reading], knowledge: Knowledge, unit: str | None = None) -> list[Reading]:
    """All readings in one unit, oldest first. Empty if one cannot be converted."""
    if not rows:
        return []
    unit = unit or display_unit(rows)
    found = []
    for one in rows:
        value = in_unit(knowledge, one, unit)
        if value is None:
            return []
        found.append(replace(one, value=value, unit=unit))
    return found


def months(rows: list[Reading], knowledge: Knowledge, unit: str | None = None) -> list[dict]:
    """One average for each month of the last twelve with readings, for the language model."""
    known = course(rows, knowledge, unit)
    if not known:
        return []
    start = months_before(known[-1].day.replace(day=1), 11)
    groups: dict[date, list[Reading]] = {}
    for one in known:
        if one.day >= start:
            groups.setdefault(one.day.replace(day=1), []).append(one)
    return [{"day": day, "readings": len(group), "unit": group[0].unit,
             "average": round(sum(one.value for one in group) / len(group), 1)}
            for day, group in groups.items()]


def charts_of(rows: list[Reading]) -> dict:
    return charts(rows, value_point)


def simple_of(rows: list[Reading]) -> dict | None:
    """The last twelve months in few points, for the report on paper."""
    return simple(rows, value_point)


def current_kg(knowledge: Knowledge, person, rows: list[Reading]) -> tuple[float, bool] | None:
    """The newest series weight in kg, or else the undated one from the profile.

    Returns (kg, from_series). Without a series the profile value is only a fallback
    until the first entry exists; its date is not known and stays unknown.
    """
    if rows:
        kg = in_kg(knowledge, rows[-1])
        return (kg, True) if kg is not None else None
    if person.weight_kg:
        return person.weight_kg, False
    return None


def bmi_of(knowledge: Knowledge, height_cm: float | None, rows: list[Reading]):
    """(BMI, newest reading) from the newest weight and the height of the profile."""
    if not height_cm or not rows:
        return None
    kg = in_kg(knowledge, rows[-1])
    if kg is None:
        return None
    return round(kg / (height_cm / 100) ** 2, 1), rows[-1]


def bmi_category(knowledge: Knowledge, value: float, age: float | None) -> str | None:
    """The WHO category of an adult BMI, from the checked range and limit.

    Without checked entries, or below 18 years, there is no category.
    """
    if age is not None and age < ADULT:
        return None
    known = knowledge.markers.get(BMI)
    if known is None:
        return None
    normal = next((one for one in known.ranges
                   if one.kind == "number" and one.low is not None and one.high is not None
                   and one.review.state == "checked"), None)
    obesity = next((one for one in known.limits
                    if (one.level, one.side, one.review.state) == ("notable", "above", "checked")),
                   None)
    if normal is None or obesity is None:
        return None
    if value < normal.low:
        return "underweight"
    if value <= normal.high:
        return "normal"
    # The limit says "from here on", so 30 kg/m² counts as obesity already.
    return "overweight" if value < obesity.value else "obesity"


def _lost(knowledge: Knowledge, before: Reading, after: Reading) -> float:
    """How many percent less it is than before. 0 if this cannot be said."""
    start, last = in_kg(knowledge, before), in_kg(knowledge, after)
    return (start - last) / start * 100 if start and last is not None else 0


def _slow_loss(knowledge: Knowledge, rows: list[Reading], percent: float) -> Reading | None:
    """The oldest reading 6 to 12 months before the newest one, if so much was lost since."""
    newest = rows[-1]
    base = next((one for one in rows[:-1]
                 if months_before(newest.day, LOSS_WINDOW[1]) <= one.day
                 <= months_before(newest.day, LOSS_WINDOW[0])), None)
    return base if base and _lost(knowledge, base, newest) > percent else None


def _fast_loss(knowledge: Knowledge, rows: list[Reading], percent: float) -> Reading | None:
    """The highest reading of the last 6 months, if so much was lost since.

    One reading alone can be a mistake, or somebody else on the scale. So the highest one only
    counts if another one is close to it, and the newest one only if the one before says the
    same. With only two readings there is nothing to compare them with, and both count.
    """
    newest = rows[-1]
    before = [one for one in rows[:-1]
              if one.day >= months_before(newest.day, LOSS_WINDOW[0])]
    highest = sorted(before, key=lambda one: in_kg(knowledge, one) or 0, reverse=True)
    base = next((one for one, lower in zip(highest, highest[1:], strict=False)
                 if _lost(knowledge, one, lower) <= percent),
                highest[0] if len(highest) == 1 else None)
    if base is None or _lost(knowledge, base, newest) <= percent:
        return None
    return base if before[-1] is base or _lost(knowledge, base, before[-1]) > percent else None


def to_remember(knowledge: Knowledge, person, rows: list[Reading]) -> dict:
    """The newest reading and its BMI, to be saved beside what a doctor said about them."""
    value, newest = bmi_of(knowledge, person.height_cm, rows)
    return {"day": newest.day.isoformat(), "time": newest.time, "value": newest.value,
            "unit": newest.unit, "bmi": value}


def clarified(knowledge: Knowledge, person, rows: list[Reading]) -> dict | None:
    """What a doctor said about the BMI, and `open_again`: why it does not count any more.

    bmi: it reached the next class. weight: it is clearly higher. removed: the reading that it was
    about is gone, for example because it was a mistake. None: it counts. `next` is the class that
    would open it again, if there is one.
    """
    said = person.bmi_clarified
    if not said:
        return None
    then = Reading(date.fromisoformat(said["day"]), said["time"], said["value"], said["unit"])
    known = any((one.day, one.time, one.value, one.unit)
                == (then.day, then.time, then.value, then.unit) for one in rows)
    now, before = bmi_of(knowledge, person.height_cm, rows), bmi_of(
        knowledge, person.height_cm, [then])
    open_again, following = "removed", None
    if known and now and before:
        # If the height was corrected since, the lower BMI counts, so that nothing is missed.
        lower = min(said["bmi"], before[0])
        following = next((one for one in NEXT_CLASSES if one > lower), None)
        heavier = (in_kg(knowledge, rows[-1]) / in_kg(knowledge, then) - 1) * 100
        open_again = ("bmi" if following and now[0] >= following
                      else "weight" if round(heavier, 6) > CLEARLY_HEAVIER else None)
    return {**said, "next": following, "open_again": open_again}


def risks(knowledge: Knowledge, profile: Profile, person, rows: list[Reading],
          today: date) -> list[Risk]:
    """Obesity from the BMI, and a loss beyond the checked limit within 12 months.

    These are fixed rules for adults. A single home reading cannot be clarified with a doctor,
    so the risks have the kind of the other home series. Only the BMI can. A weight that is older
    than the knowledge package allows says nothing about today, so it is no risk.
    """
    age = profile.age(today)
    if age is not None and age < ADULT:  # the limits come from sources about adults
        return []
    known_weight = marker(knowledge)
    if not rows or known_weight is None or rows[-1].day < months_before(
            today, known_weight.current_months):
        return []
    found = []
    marked = bmi_of(knowledge, person.height_cm, rows)
    if marked:
        value, newest = marked
        known = knowledge.markers.get(BMI)
        checked = ("notable", "above", "checked")
        limit = None
        if known:
            limit = next((one for one in known.limits
                          if (one.level, one.side, one.review.state) == checked), None)
        if limit and value >= limit.value:
            found.append(Risk(
                OBESITY, "readings", "discuss", AREA, "obesity", [BMI],
                newest=newest.day, detail={"count": len(rows), "day": newest.day.isoformat(),
                                           "value": value, "unit": known.unit},
                clarified=clarified(knowledge, person, rows)))
    change = known_weight.clear_change
    if change and change.review.state == "checked":
        fast = _fast_loss(knowledge, rows, change.percent)
        # The faster loss says more, so the same loss is not shown twice.
        slow = None if fast else _slow_loss(knowledge, rows, change.percent)
        for base, name in ((fast, "fast_loss"), (slow, "loss")):
            if base:
                newest = rows[-1]
                found.append(Risk(
                    f"weight:{name}", "readings", "discuss", AREA, name, [MARKER],
                    newest=newest.day, detail={
                        "count": len(rows), "day": newest.day.isoformat(),
                        "value": newest.value, "unit": newest.unit,
                        "before_day": base.day.isoformat(), "before_value": base.value,
                        "before_unit": base.unit,
                        "percent": round(_lost(knowledge, base, newest), 1)}))
    return found
