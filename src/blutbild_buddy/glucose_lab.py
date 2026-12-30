"""Laboratory values beside the blood glucose from home. They are compared, never mixed.

A meter may be off by 15 % (ISO 15197:2013, https://pmc.ncbi.nlm.nih.gov/articles/PMC4525642/),
and a laboratory measures one moment. So a laboratory value never enters an average from home.
"""

from collections import Counter
from datetime import timedelta

from blutbild_buddy.assess import ADULT, Profile, in_unit, months_before
from blutbild_buddy.glucose import Reading, marker_id
from blutbild_buddy.knowledge import names
from blutbild_buddy.knowledge.lookup import Knowledge

# How far back each chart looks, and how long after the last reading a laboratory value still
# belongs beside the readings.
DAYS = {"quarter": 91, "year": 365}
AFTER_DAYS = 91

# Average glucose in mg/dl that belongs to an HbA1c in %, with the lowest and highest one that 95 %
# of people have. Table 6.1 of the American Diabetes Association, Standards of Care 2026,
# https://pmc.ncbi.nlm.nih.gov/articles/PMC12690178/, from 507 adults. Copied by an AI on
# 2026-12-29, never checked by a doctor.
EXPECTED = ((5, 97, 76, 120), (6, 126, 100, 152), (7, 154, 123, 185), (8, 183, 147, 217),
            (9, 212, 170, 249), (10, 240, 193, 282), (11, 269, 217, 314), (12, 298, 240, 347))
HBA1C_MONTHS = 3  # HbA1c reflects about two to three months, says the same source
# Rules of this app, not of a source: fewer readings, or nearly all of them only before or only
# after meals, say too little about the whole day.
ENOUGH_DAYS = 10
MOST_ONE_SIDED = 0.75
BEFORE, AFTER = ("fasting", "before_meal"), ("after_meal", "bedtime")


def _numbers(results: list, marker: str) -> list:
    """Exact numbers that count, oldest first. "<40" has no place on a scale."""
    return [one for one in results if one.marker_id == marker and one.used
            and one.kind == "number" and one.value is not None and not one.sign
            and not names.fasting_open(one)]


def _lab_marker(context: str) -> str:
    """Only a fasting value from the laboratory belongs to fasting readings, and to no others."""
    return "glucose_fasting" if context == "fasting" else "glucose"


def beside(courses: list[dict], results: list, knowledge: Knowledge) -> None:
    """Adds the laboratory values to every chart of the courses, in the unit of the course."""
    for course in courses:
        name = _lab_marker(course["context"])
        marker, found = knowledge.markers.get(name), []
        for one in _numbers(results, name):
            value = in_unit(knowledge, marker, one.value, one.unit, course["unit"])
            # Laboratories often print one result in two units. That is one point.
            if value is None or any(
                    (old["day"], old["time"]) == (one.date, one.time)
                    and abs(old["value"] - value) <= value * 0.03 for old in found):
                continue
            found.append({"id": one.id, "day": one.date, "time": one.time,
                          "value": round(value, 2)})
        last = course.pop("last")
        for period, chart in course["charts"].items():
            start = chart["points"][0]["day"]
            if period in DAYS:
                start = min(start, last - timedelta(DAYS[period] - 1))
            chart["lab"] = [one for one in found
                            if start <= one["day"] <= last + timedelta(AFTER_DAYS)]


def _expected(percent: float) -> list[float] | None:
    """Average, lowest and highest for this HbA1c, between two rows of the table."""
    for (low, *first), (high, *second) in zip(EXPECTED, EXPECTED[1:], strict=False):
        if low <= percent <= high:
            part = (percent - low) / (high - low)
            return [a + (b - a) * part for a, b in zip(first, second, strict=True)]
    return None


def estimate(knowledge: Knowledge, result, profile: Profile, unit: str) -> dict | None:
    """The average glucose that usually belongs to this HbA1c. An estimate, not a measurement."""
    if result.marker_id != "hba1c" or result.kind != "number" or result.sign:
        return None
    markers, age = knowledge.markers, profile.age(result.date)
    percent = in_unit(knowledge, markers.get("hba1c"), result.value, result.unit, "%")
    if percent is None or (age is not None and age < ADULT):  # the source is about adults
        return None
    found = _expected(round(percent, 2))
    values = [in_unit(knowledge, markers.get("glucose"), one, "mg/dl", unit)
              for one in found or ()]
    if not values or None in values:
        return None
    return dict(zip(("average", "low", "high"), (round(one, 2) for one in values), strict=True)
                ) | {"unit": unit}


def hba1c(rows: list[Reading], results: list, knowledge: Knowledge,
          profile: Profile, unit: str | None = None) -> dict | None:
    """Does the average from home fit the newest HbA1c? Nothing if there is nothing to compare.

    This is a hint about the measurements. It changes no status and is no risk.
    """
    markers = knowledge.markers
    newest = next(iter(reversed(_numbers(results, "hba1c"))), None)
    if newest is None or not rows:
        return None
    age = profile.age(newest.date)
    percent = in_unit(knowledge, markers.get("hba1c"), newest.value, newest.unit, "%")
    if percent is None or (age is not None and age < ADULT):  # the source is about adults
        return None
    found = {"result_id": newest.id, "from": months_before(newest.date, HBA1C_MONTHS)
             + timedelta(1), "to": newest.date, "state": "few", "readings": 0, "days": 0,
             "unit": unit or rows[-1].unit, "average": None, "expected": None}
    inside = [one for one in rows if found["from"] <= one.day <= found["to"]]
    found |= {"readings": len(inside), "days": len({one.day for one in inside})}
    if found["days"] < ENOUGH_DAYS:
        return found
    parts = Counter("before" if one.context in BEFORE else "after" if one.context in AFTER
                    else "random" for one in inside)
    if max(parts["before"], parts["after"]) > MOST_ONE_SIDED * len(inside):
        return found | {"state": "one_sided"}
    expected = _expected(round(percent, 2))
    if expected is None:
        return found | {"state": "no_table"}

    def shown(value: float, source: str, context: str = "random") -> float | None:
        marker = markers.get(marker_id(context))
        return marker and knowledge.convert(marker, value, source, found["unit"])

    values = [shown(one.value, one.unit, one.context) for one in inside]
    middle, low, high = (shown(one, "mg/dl") for one in expected)
    if None in (*values, middle, low, high):
        return None
    average = sum(values) / len(values)
    return found | {
        "state": "lower" if average < low else "higher" if average > high else "fits",
        "average": round(average, 2),
        "expected": {"average": round(middle, 2), "low": round(low, 2), "high": round(high, 2)}}
