"""Averages of blood pressure and pulse that were measured at home.

Single readings go up and down, so only averages over many days are judged, and every
day counts the same, no matter how often it was measured.
"""

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, timedelta

from blutbild_buddy.assess import ADULT, Profile, Risk, months_before, range_for
from blutbild_buddy.knowledge.lookup import Knowledge

MARKERS = ("systolic", "diastolic", "pulse")
RECENT_DAYS = 7
ENOUGH_DAYS = 3
BLOCK = 30
MOST_BLOCKS = 36
PERIODS = (("month", 30), ("quarter", 90), ("year", 365))


@dataclass(frozen=True)
class Reading:
    day: date
    time: str | None
    systolic: int
    diastolic: int
    pulse: int | None = None
    part: str = ""  # said by a heading: morning or evening
    irregular: bool = False
    note: str = ""

    @property
    def when(self) -> str:
        """morning, evening or nothing."""
        if self.time is None:
            return self.part
        return "morning" if "04:00" <= self.time < "12:00" else (
            "evening" if self.time >= "17:00" else "")


def _mean(by_day: dict[date, list[int]]) -> int | None:
    days = [sum(one) / len(one) for one in by_day.values()]
    return int(sum(days) / len(days) + 0.5) if days else None


def average(readings: list) -> dict:
    """Every day counts the same."""
    days: dict[str, dict[date, list[int]]] = {name: defaultdict(list) for name in MARKERS}
    for one in readings:
        for name in MARKERS:
            value = getattr(one, name)
            if value is not None:
                days[name][one.day].append(value)
    return {name: _mean(found) for name, found in days.items()}


def units(knowledge: Knowledge) -> dict[str, str]:
    """The markers that averages are made for. An older knowledge package has none."""
    return {name: knowledge.markers[name].unit for name in MARKERS
            if name in knowledge.markers and knowledge.markers[name].unit}


def limits(knowledge: Knowledge, profile: Profile, personal: dict, today: date) -> dict:
    """The ranges of this person, for every marker that has one."""
    found = {}
    for name, unit in units(knowledge).items():
        used, _reason = range_for(knowledge, knowledge.markers[name],
                                  Average("", name, today, 0, unit, today, 0, 0), profile,
                                  personal.get(name))
        if used is not None:
            found[name] = used
    return found


def _is_high(one, used: dict) -> bool:
    return any(name in used and used[name].high is not None
               and getattr(one, name) is not None and getattr(one, name) > used[name].high
               for name in ("systolic", "diastolic"))


@dataclass
class Period:
    """The average of some time, up to the newest reading."""

    name: str  # week, month, quarter, year, all
    first: date
    last: date
    days: int
    readings: int
    average: dict
    morning: dict | None
    evening: dict | None
    high: int  # percent of the readings above the limit
    before: dict | None = None  # the average of the same time before

    @property
    def enough(self) -> bool:
        return self.days >= ENOUGH_DAYS


def _period(name: str, readings: list, used: dict) -> Period:
    parts = {part: [one for one in readings if one.when == part]
             for part in ("morning", "evening")}
    return Period(
        name, readings[0].day, readings[-1].day, len({one.day for one in readings}),
        len(readings), average(readings),
        average(parts["morning"]) if parts["morning"] else None,
        average(parts["evening"]) if parts["evening"] else None,
        round(100 * sum(_is_high(one, used) for one in readings) / len(readings)))


def recent(readings: list) -> list:
    """The last 7 days with readings, not more than two weeks back.

    The first day of a new series does not count if there are enough others,
    because readings are often higher at the beginning.
    """
    newest = readings[-1].day
    days = sorted({one.day for one in readings if newest - one.day < timedelta(14)})[-RECENT_DAYS:]
    earlier = [one.day for one in readings if one.day < days[0]]
    if len(days) > ENOUGH_DAYS and (not earlier or days[0] - earlier[-1] > timedelta(BLOCK)):
        days = days[1:]
    return [one for one in readings if one.day in set(days)]


def periods(readings: list, used: dict) -> list[Period]:
    """The last days and the long view. Times that would show the same are left out."""
    if not readings:
        return []
    newest, found = readings[-1].day, [_period("week", recent(readings), used)]
    for name, length in PERIODS:
        start = newest - timedelta(length - 1)
        if found[-1].name != "week" and readings[0].day >= found[-1].first:
            break
        inside = [one for one in readings if one.day >= start]
        one = _period(name, inside, used)
        before = [old for old in readings if start - timedelta(length) <= old.day < start]
        if len({old.day for old in before}) >= ENOUGH_DAYS:
            one.before = average(before)
        found.append(one)
    if readings[0].day < found[-1].first:
        found.append(_period("all", readings, used))
    return found


@dataclass
class Average:
    """The average of 30 days, in the form of a result, so that the same rules apply."""

    id: str
    marker_id: str
    date: date
    value: float
    unit: str
    first: date
    days: int
    readings: int
    name: str = ""
    kind: str = "number"
    time: str | None = None
    date_source: str = "sample"
    sign: str | None = None
    word: str | None = None
    titer: int | None = None
    low: float | None = None
    high: float | None = None
    expected: list | None = None
    highest_titer: int | None = None
    used: bool = True
    corrected: bool = False
    ai: bool | None = None
    report_id: str | None = None
    page: int | None = None
    note: str = ""
    clarified: None = None  # every new reading changes it, so nobody can have explained it
    average_period: str = "30 days"

    @property
    def printed(self) -> dict:
        return {"value": f"{self.value:g}", "unit": self.unit, "range": "", "name": self.name}


def averages(readings: list, units: dict[str, str]) -> list[Average]:
    """One for every 30 days, counted back from the newest reading, oldest first."""
    if not readings:
        return []
    newest, groups = readings[-1].day, defaultdict(list)
    for one in readings:
        groups[(newest - one.day).days // BLOCK].append(one)
    found = []
    for number in sorted(groups, reverse=True):
        if number < MOST_BLOCKS:
            found += _averages(groups[number], units)
    return found


def _averages(group: list, units: dict[str, str]) -> list[Average]:
    found = []
    for marker_id, value in average(group).items():
        with_value = [one for one in group if getattr(one, marker_id) is not None]
        days = {one.day for one in with_value}
        if marker_id in units and value is not None and len(days) >= ENOUGH_DAYS:
            last = with_value[-1].day
            found.append(Average(f"average:{marker_id}:{last}", marker_id, last, value,
                                 units[marker_id], with_value[0].day, len(days),
                                 len(with_value)))
    return found


def risks(knowledge: Knowledge, profile: Profile, readings: list, used: dict,
          today: date) -> list[Risk]:
    """What an average of 30 days hides: very high readings, and the last days."""
    if not readings or not {"systolic", "diastolic"} <= units(knowledge).keys():
        return []
    late = [one for one in readings if today - timedelta(BLOCK) < one.day <= today]
    if not late:
        return []
    found, area = [], knowledge.markers["systolic"].area
    act = {name: limit.value for name in ("systolic", "diastolic")
           for limit in knowledge.markers[name].limits
           if (limit.level, limit.side, limit.review.state) == ("act_soon", "above", "checked")}
    age = profile.age(today)
    very = [one for one in late if any(getattr(one, name) > value for name, value in act.items())]
    if very and (age is None or age >= ADULT):  # the limits come from sources about adults
        # One reading alone can be a mistake, or have calmed down afterwards. That must be certain.
        later = late[next(place for place, one in enumerate(late) if one is very[-1]) + 1:]
        again = len(very) > 1 or not any(_surely_later(one, very[-1]) for one in later)
        found.append(Risk(
            "pressure:very_high", "readings", "act" if again else "discuss", area,
            "very_high" if again else "very_high_once", ["systolic", "diastolic"],
            newest=very[-1].day, detail={
                "systolic": very[-1].systolic, "diastolic": very[-1].diastolic,
                "day": very[-1].day.isoformat(), "count": len(very)}))
    week = _period("week", recent(readings), used)
    month = [one for one in readings if (readings[-1].day - one.day).days < BLOCK]
    if week.enough and _is_high(_Mean(**week.average), used) and not _is_high(
            _Mean(**average(month)), used):
        found.append(Risk(
            "pressure:recent", "readings", "watch", area, "recent", ["systolic", "diastolic"],
            newest=week.last, detail={"systolic": week.average["systolic"],
                                      "diastolic": week.average["diastolic"],
                                      "day": week.last.isoformat(), "count": week.days}))
    return found


def _surely_later(one, before) -> bool:
    """Within a day, nobody knows the order of a reading without a time, unless both say whether
    it was in the morning or in the evening."""
    return one.day > before.day or bool(one.time and before.time) or (
        (before.part, one.part) == ("morning", "evening") and not (one.time or before.time))


@dataclass
class _Mean:
    systolic: int | None
    diastolic: int | None
    pulse: int | None


def _point(group: list) -> dict:
    found = average(group)
    for name in ("systolic", "diastolic"):
        values = [getattr(one, name) for one in group]
        found[f"{name}_range"] = [min(values), max(values)]
    return found


def value_point(group: list) -> dict:
    """The same for readings with one value, such as blood glucose and weight."""
    values = [one.value for one in group]
    return {"average": round(sum(values) / len(values), 2),
            "most": round(max(values), 2), "least": round(min(values), 2)}


def charts(readings: list, point=_point) -> dict[str, dict]:
    """Points for the last 3 months, 12 months and everything, as far as there is more to see.

    `point` sums up the readings of one day, week or month.
    """
    found: dict[str, dict] = {}
    count = 0
    for name, length in (("quarter", 91), ("year", 365), ("all", None)):
        inside = readings if length is None else [
            one for one in readings if (readings[-1].day - one.day).days < length]
        if len(inside) > count:
            found[name] = _chart(inside, point)
        count = len(inside)
    return found


def _chart(readings: list, point) -> dict:
    """One point for each day, week or month, whatever leaves the line readable."""
    span = (readings[-1].day - readings[0].day).days
    return _steps(readings, "day" if span <= 92 else "week" if span <= 3 * 366 else "month", point)


def simple(readings: list, point=_point) -> dict | None:
    """The last twelve months in few points, for the report on paper: one average for each month,
    or for each week if there are only three months."""
    if not readings:
        return None
    start = months_before(readings[-1].day.replace(day=1), 11)
    inside = [one for one in readings if one.day >= start]
    short = (inside[-1].day - inside[0].day).days <= 92
    found = _steps(inside, "week" if short else "month", point)
    return found if len(found["points"]) > 1 else None


def _steps(readings: list, step: str, point) -> dict:
    groups = defaultdict(list)
    for one in readings:
        groups[one.day if step == "day" else one.day.replace(day=1) if step == "month"
               else one.day - timedelta(one.day.weekday())].append(one)
    return {"step": step, "points": [
        {"day": day, "readings": len(group)} | point(group)
        for day, group in sorted(groups.items())]}


def above(averages_: list[Average], used: dict) -> tuple[int, int]:
    """(blocks of 30 days with an average above the limit, all blocks)"""
    blocks = defaultdict(dict)
    for one in averages_:
        if one.marker_id in MARKERS:
            blocks[one.first][one.marker_id] = int(one.value)
    pairs = [_Mean(one.get("systolic"), one.get("diastolic"), None) for one in blocks.values()]
    return sum(_is_high(one, used) for one in pairs), len(pairs)


def period_out(one: Period) -> dict:
    return asdict(one) | {"enough": one.enough}
