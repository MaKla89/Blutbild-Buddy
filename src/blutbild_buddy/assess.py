"""Fixed rules for the status of results and areas, and for risks.

Nothing here writes to the database or asks the language model. Every number
that a rule uses comes from the knowledge package. The interface turns the codes
into sentences.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

from blutbild_buddy.knowledge import names
from blutbild_buddy.knowledge.lookup import Knowledge, age_on
from blutbild_buddy.knowledge.model import Limit, Marker

# A result like "nothing found" is the same as "normal".
_SAME = {"normal": "negative"}
ADULT = 18
# So much must averages of a series move together before it counts as a trend.
SERIES_TREND_PERCENT = 5
# So long a result counts as recent if nobody knows its name. The same as for most markers.
STRANGE_MONTHS = 12


@dataclass(frozen=True)
class Used:
    """The range that counts, and where it comes from."""

    source: str  # personal, printed, local, default
    low: float | None = None
    high: float | None = None
    unit: str | None = None
    words: tuple[str, ...] = ()
    titer: int | None = None
    checked: bool = True

    @property
    def kind(self) -> str:
        if self.words:
            return "words"
        return "titer" if self.titer is not None else "number"


@dataclass(frozen=True)
class Judged:
    status: str  # within, above, below, expected, unexpected, unknown
    reason: str = ""  # why it is unknown
    used: Used | None = None
    notable: bool = False
    act_soon: bool = False
    # Whether there is a checked limit at all on the side where the result is.
    urgency_known: bool = False
    # Outside the range on the side that means nothing for this marker.
    harmless: bool = False

    @property
    def fine(self) -> bool:
        return self.status in ("within", "expected")

    @property
    def off(self) -> bool:
        return self.status in ("above", "below", "unexpected")


@dataclass(frozen=True)
class Profile:
    birth_date: date | None = None
    sex: str | None = None

    def age(self, day: date) -> float | None:
        return age_on(self.birth_date, day) if self.birth_date and day >= self.birth_date else None


def months_before(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    month += 1
    last = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(day.day, last))


def in_unit(knowledge: Knowledge, marker: Marker | None, value: float,
            source: str | None, to: str | None) -> float | None:
    if source == to:
        return value
    if source is None or to is None:
        return None
    if source not in knowledge.units or to not in knowledge.units:
        return None
    if marker is None:
        start, end = knowledge.units[source], knowledge.units[to]
        return value * start.scale / end.scale if start.dimension == end.dimension else None
    return knowledge.convert(marker, value, source, to)


def comparable(knowledge: Knowledge, marker: Marker | None, line: list, of=lambda one: one) -> list:
    """The numbers of one marker, split where units cannot be converted.

    Every part keeps the order. The part with the newest number comes first, and the unit of
    a part is the one of its newest number. `of` finds the result in an entry of the line.
    """
    parts: dict[str | None, list] = {}
    for one in reversed(line):
        result = of(one)
        if result.kind != "number":
            continue
        unit = next((unit for unit in parts if in_unit(
            knowledge, marker, result.value, result.unit, unit) is not None), result.unit)
        parts.setdefault(unit, []).append(one)
    return [part[::-1] for part in parts.values()]


def _bound(knowledge, marker, bound: float | None, source, to) -> float | None:
    return None if bound is None else in_unit(knowledge, marker, bound, source, to)


def range_for(knowledge: Knowledge, marker: Marker | None, result, profile: Profile,
              personal=None) -> tuple[Used | None, str]:
    """The range that counts: personal, printed, local, default. Else the reason."""
    kind, unit = result.kind, result.unit
    if personal is not None:
        if personal.expected and kind == "words":
            return Used("personal", words=tuple(personal.expected)), ""
        if personal.highest_titer is not None and kind in ("titer", "words"):
            return Used("personal", titer=personal.highest_titer), ""
        if kind == "number" and (personal.low is not None or personal.high is not None):
            low = _bound(knowledge, marker, personal.low, personal.unit, unit)
            high = _bound(knowledge, marker, personal.high, personal.unit, unit)
            if (low is None, high is None) == (personal.low is None, personal.high is None):
                return Used("personal", low, high, unit), ""
    if result.expected and kind == "words":
        return Used("printed", words=tuple(result.expected)), ""
    if result.highest_titer is not None and kind in ("titer", "words"):
        return Used("printed", titer=result.highest_titer), ""
    if kind == "number" and (result.low is not None or result.high is not None) and (
            marker is None or marker.printed_range):
        return Used("printed", result.low, result.high, unit), ""
    if marker is None:
        return None, "no_range"
    age = profile.age(result.date)
    found = None
    if unit is None or unit in knowledge.units:
        found = knowledge.default_range(marker, kind, unit, profile.sex, age)
    if found is None and marker.id == names.NOT_FASTING:
        return None, "fasting_open" if names.fasting_open(result) else "not_fasting"
    if found is None:
        return None, _why_no_range(marker, kind, profile, age)
    source = "local" if marker.id in knowledge.own_ranges else "default"
    return Used(source, found.low, found.high, found.unit, tuple(found.expected),
                found.highest_titer, found.review.state == "checked"), ""


def _why_no_range(marker: Marker, kind: str, profile: Profile, age: float | None) -> str:
    ranges = [one for one in marker.ranges if one.kind == kind and one.condition is None
              and one.review.state != "rejected"]
    if any((one.sex and profile.sex is None) or (age is None and (one.age_from, one.age_to) != (
            None, None)) for one in ranges):
        return "profile"
    years = age or 0
    fits = [one for one in ranges if one.sex in (None, profile.sex)
            and (one.age_from or 0) <= years and (one.age_to is None or years < one.age_to)]
    return "unit" if fits else "no_range"


def _limits(knowledge: Knowledge, marker: Marker | None, result, level: str,
            side: str) -> tuple[Limit, float] | None:
    """The checked limit of this kind, and its value in the unit of the result."""
    for one in marker.limits if marker else ():
        if (one.level, one.side) == (level, side) and one.review.state == "checked":
            value = in_unit(knowledge, marker, one.value, one.unit, result.unit)
            if value is not None:
                return one, value
    return None


def _beyond(result, limit: float, side: str) -> bool:
    """Certain only: "<5" is never beyond an upper limit of 3."""
    if side == "above":
        return result.sign != "<" and (
            result.value > limit or (result.sign == ">" and result.value == limit))
    return result.sign != ">" and (
        result.value < limit or (result.sign == "<" and result.value == limit))


def area_of(knowledge: Knowledge, result) -> str:
    """An antibody belongs to the immune system, even if nobody knows against what it is."""
    marker = knowledge.markers.get(result.marker_id) if result.marker_id else None
    if marker is not None:
        return marker.area
    return "immunity" if "immunity" in knowledge.areas and names.is_antibody(
        result.name or "") else "other"


def _gray_zone(marker: Marker | None, result, used: Used) -> bool:
    """For antibodies, laboratories often print from where to where a result is borderline.
    Then a value below these numbers is a negative result, and not too low."""
    return (used.source == "printed" and (used.low or 0) > 0
            and names.is_antibody(marker.name.en if marker else result.name or ""))


def judge(knowledge: Knowledge, result, profile: Profile, personal=None) -> Judged:
    marker = knowledge.markers.get(result.marker_id) if result.marker_id else None
    if result.kind == "none":
        return Judged("unknown", "not_readable")
    if marker is not None and not marker.judged:
        return Judged("unknown", "not_judged")
    if result.kind == "words" and result.word == "undetermined":
        return Judged("unknown", "undetermined")
    used, reason = range_for(knowledge, marker, result, profile, personal)
    if result.kind != "number":
        return _judge_other(result, used, reason)

    status = _side(result, used) if used else "unknown"
    if used and status == "unknown":
        reason = "sign"
    elif used and status in ("below", "within") and _gray_zone(marker, result, used):
        return Judged("unknown", "gray_zone", used)
    age = profile.age(result.date)
    act_soon = notable = known = False
    # The limits come from sources about adults.
    if age is None or age >= ADULT:
        for side in ("above", "below"):
            limit = _limits(knowledge, marker, result, "act_soon", side)
            if limit and _beyond(result, limit[1], side):
                act_soon = True
                # Also if no range was printed: beyond this limit it is certain.
                status, reason = (side, "") if status == "unknown" else (status, reason)
            if marker is None or marker.id != names.NOT_FASTING:
                limit = _limits(knowledge, marker, result, "notable", side)
                home_target = (status == "within" and used
                               and used.source in ("personal", "printed")
                               and marker is not None and marker.material == "body")
                if limit and _beyond(result, limit[1], side):
                    if not home_target:
                        notable = True
                    # For laboratory results, a checked limit wins over a containing range.
                    # Home readings keep their personal targets, as their own rules require.
                    if status == "unknown" or (
                            status == "within" and used
                            and used.source in ("personal", "printed")
                            and marker is not None and marker.material != "body"):
                        status, reason = side, ""
                elif limit is None and used and used.checked and status == side:
                    bound = used.high if side == "above" else used.low
                    margin = abs(bound) * knowledge.rules["notable_percent"] / 100
                    notable |= _beyond(
                        result, bound + (margin if side == "above" else -margin), side)
    if act_soon and status == "within":
        # Better one alarm too many than none.
        status = "above" if any(
            limit and _beyond(result, limit[1], "above")
            for limit in [_limits(knowledge, marker, result, "act_soon", "above")]) else "below"
    if (age is None or age >= ADULT) and status in ("above", "below"):
        # Urgency is known only for a checked Act-soon limit on the final side.
        known = _limits(knowledge, marker, result, "act_soon", status) is not None
    if status == "unknown":
        return Judged("unknown", reason or "no_range", used)
    harmless = marker is not None and not act_soon and marker.material != "body" and (
        (status, marker.direction) in (("below", "high"), ("above", "low")))
    return Judged(status, "", used, (notable or act_soon) and not harmless, act_soon, known,
                  harmless)


def _side(result, used: Used) -> str:
    """within, above or below, but only if that is certain."""
    value, sign, low, high = result.value, result.sign, used.low, used.high
    if sign == "<":
        if low is not None and value <= low:
            return "below"
        return "within" if low is None and high is not None and value <= high else "unknown"
    if sign == ">":
        if high is not None and value >= high:
            return "above"
        return "within" if high is None and low is not None and value >= low else "unknown"
    if high is not None and value > high:
        return "above"
    if low is not None and value < low:
        return "below"
    return "within"


def _judge_other(result, used: Used | None, reason: str) -> Judged:
    if used is None:
        return Judged("unknown", reason)
    if used.kind == "titer":
        if result.kind == "titer":
            if result.sign == "<" and result.titer > used.titer * 2:
                return Judged("unknown", "sign", used)
            top = result.titer // 2 if result.sign == "<" else result.titer
            if result.sign == ">" and result.titer >= used.titer:
                return Judged("unexpected", "", used)
            return Judged("expected" if top <= used.titer else "unexpected", "", used)
        if _same(result.word) == "negative":
            return Judged("expected", "", used)
        return Judged("unknown", "kind", used)
    if result.kind == "titer":
        return Judged("unknown", "kind", used)
    wanted = {_same(one) for one in used.words}
    return Judged("expected" if _same(result.word) in wanted else "unexpected", "", used)


def _same(word: str) -> str:
    return _SAME.get(word, word)


# Everything of one person


@dataclass(frozen=True)
class Seen:
    """One used result with its status."""

    result: object
    judged: Judged
    marker: Marker | None

    @property
    def area(self) -> str:
        return self.marker.area if self.marker else "other"

    @property
    def clarified(self) -> bool:
        """A doctor has explained this one result."""
        return bool(getattr(self.result, "clarified", None))

    @property
    def stands_out(self) -> bool:
        return matters(self) and not self.clarified


@dataclass
class Risk:
    key: str
    kind: str  # outside, trend, change, pattern, missing, finding, readings
    urgency: str  # act, discuss, watch
    area: str
    reason: str
    markers: list[str] = field(default_factory=list)
    results: list[str] = field(default_factory=list)
    finding: str | None = None
    pattern: str | None = None
    urgency_known: bool = True
    without_limit: list[str] = field(default_factory=list)  # the markers that are why it is not
    newest: date | None = None
    detail: dict | None = None  # numbers of single readings at home
    # The results that a doctor can explain. Once all are, the risk is settled.
    to_clarify: list[str] = field(default_factory=list)
    # For the BMI, which is no result: what a doctor said about it, see `weight.clarified`.
    clarified: dict | None = None


@dataclass
class AreaStatus:
    id: str
    # notable, finding, watch, outdated, nothing_open, fine, clarified, partial, not_judged, no_data
    status: str
    reason: str
    markers: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    results: int = 0
    newest: date | None = None
    clarified: list[str] = field(default_factory=list)  # outside the range, but explained


@dataclass
class Assessment:
    seen: dict[str, Judged]  # by ID of the result
    current: dict[str, Seen]  # by ID of the marker: the newest one, if it is not too old
    areas: list[AreaStatus]
    risks: list[Risk]  # the open ones
    settled: list[Risk] = field(default_factory=list)  # a doctor explained the results behind them


URGENCY = {"act": 0, "discuss": 1, "watch": 2}
_WORST = {"above": 0, "below": 0, "unexpected": 0, "unknown": 1, "within": 2, "expected": 2}


def assess(knowledge: Knowledge, profile: Profile, results: Iterable, findings: Iterable,
           personal: dict, today: date, extra: Iterable[Risk] = ()) -> Assessment:
    """`personal` maps the ID of a marker to the personal range.

    `extra` are risks that other rules found.
    """
    judged, series = {}, defaultdict(list)
    strange: dict[str, date] = {}  # by area: the newest result with a name that nobody knows
    for one in results:
        verdict = judge(knowledge, one, profile, personal.get(one.marker_id))
        judged[one.id] = verdict
        if one.used and one.marker_id in knowledge.markers and one.date <= today:
            series[one.marker_id].append(Seen(one, verdict, knowledge.markers[one.marker_id]))
        elif one.used and one.date <= today:
            area = area_of(knowledge, one)
            strange[area] = max(one.date, strange.get(area, one.date))
    findings = list(findings)

    current, outdated = {}, {}
    for marker_id, line in list(series.items()):
        line = series[marker_id] = in_order(line)
        newest = line[-1]
        limit = months_before(today, newest.marker.current_months)
        (current if newest.result.date >= limit else outdated)[marker_id] = newest

    extra = list(extra)
    # Single glucose readings say the same as an average beyond the same limit, only better.
    said = {f"outside:{name}" for one in extra
            if one.reason in ("glucose_low", "glucose_high") for name in one.markers
            if name in current and current[name].judged.act_soon
            and current[name].judged.status == (
                "below" if one.reason == "glucose_low" else "above")}
    found = [one for one in _risks(knowledge, series, current, outdated, findings, today)
             if one.key not in said]
    risks, settled = [], []
    for one in _in_order([*found, *extra]):
        (settled if _is_settled(one, current) else risks).append(one)
    areas = [_area(area, series, current, outdated, findings,
                   [one for one in risks if one.area == area.id], strange.get(area.id), today)
             for area in knowledge.package.areas]
    return Assessment(judged, current, areas, risks, settled)


def _is_settled(risk: Risk, current: dict[str, Seen]) -> bool:
    """Whether a doctor has explained the newest results that are behind it.

    Older ones do not count, so a new result opens the risk again. Of a pattern, every result
    outside its range needs an explanation. Averages of the blood pressure cannot get one.
    The explanation of a BMI counts until it changes clearly.
    """
    if risk.clarified:
        return risk.clarified["open_again"] is None
    if risk.kind not in ("outside", "trend", "change", "pattern"):
        return False
    behind = [current[one] for one in risk.markers]
    if risk.kind == "pattern":
        behind = [one for one in behind if one.judged.off] or behind
    risk.to_clarify = [one.result.id for one in behind if one.marker.material != "body"]
    return all(one.clarified for one in behind)


def in_order(line: list[Seen]) -> list[Seen]:
    """Oldest first. The newest sample decides. Without times, the worst result of a day does."""
    unclear = {one.result.date for one in line if not one.result.time}
    return sorted(line, key=lambda one: (
        one.result.date, "" if one.result.date in unclear else one.result.time,
        -_WORST[one.judged.status], one.judged.notable, one.judged.act_soon,
        one.marker is not None and one.result.unit == one.marker.unit, one.result.id))


def matters(seen: Seen) -> bool:
    """Outside the range in the direction that means something for this marker."""
    status, direction = seen.judged.status, seen.marker.direction if seen.marker else "both"
    if not seen.judged.off:
        return False
    return (status == "unexpected" or direction == "both"
            or (status, direction) in (("above", "high"), ("below", "low")))


def _numbers(knowledge: Knowledge, line: list[Seen]) -> list[tuple[date, float, Seen]]:
    """One value per day in the unit of the newest one, for results that can be compared."""
    newest = line[-1]
    days: dict[date, tuple[date, float, Seen]] = {}
    for one in line:
        result = one.result
        if result.kind != "number" or result.sign:
            continue
        value = in_unit(knowledge, one.marker, result.value, result.unit, newest.result.unit)
        if value is not None:
            days[result.date] = (result.date, value, one)
    return [days[day] for day in sorted(days)]


def _trend(knowledge: Knowledge, line: list[Seen]) -> str | None:
    """above or below: the limit that the last values moved towards."""
    newest = line[-1]
    used, count = newest.judged.used, int(knowledge.rules["trend_reports"])
    if newest.judged.status != "within" or not used or newest.result.sign:
        return None
    values = [value for _day, value, _seen in _numbers(knowledge, line)][-count:]
    if len(values) < count or count < 2 or newest.result.kind != "number":
        return None
    steps = [later - earlier for earlier, later in zip(values, values[1:], strict=False)]
    near = knowledge.rules["near_limit_percent"] / 100
    for side, bound, sign in (("above", used.high, 1), ("below", used.low, -1)):
        if bound is None or newest.marker.direction not in ("both", {
                "above": "high", "below": "low"}[side]):
            continue
        if newest.marker.material == "body" and abs(values[-1] - values[0]) < (
                bound * SERIES_TREND_PERCENT / 100):
            continue  # averages always move a little
        margin = abs(bound) * near
        if None not in (used.low, used.high):
            # In a narrow range such as sodium, 10% would be more than the whole range.
            margin = min(margin, (used.high - used.low) / 4)
        if all(step * sign > 0 for step in steps) and abs(bound - values[-1]) < margin:
            return side
    return None


def _change(knowledge: Knowledge, line: list[Seen]) -> str | None:
    newest = line[-1]
    rule = newest.marker.clear_change
    if rule is None or rule.review.state != "checked" or newest.result.sign:
        return None
    values = _numbers(knowledge, line)
    if len(values) < 2 or values[-1][2] is not newest:
        return None
    before, after = values[-2], values[-1]
    if not before[1] or abs(after[1] - before[1]) / abs(before[1]) * 100 <= rule.percent:
        return None
    if before[2].judged.off and after[2].judged.fine:
        return None  # it became normal again
    return "rise" if after[1] > before[1] else "fall"


def _moves(knowledge: Knowledge, seen: Seen, line: list[Seen]) -> list[Risk]:
    """Trends and clear changes, for every unit of the newest day on its own.

    The same movement in two units, such as "%" and the number of cells, is one point.
    """
    moves: dict[tuple[str, str], list[str]] = defaultdict(list)
    for part in comparable(knowledge, seen.marker, line, lambda one: one.result):
        if part[-1].result.date != seen.result.date:
            continue  # an old unit says nothing about today
        for kind, reason, count in (
                ("trend", _trend(knowledge, part), int(knowledge.rules["trend_reports"])),
                ("change", _change(knowledge, part), 2)):
            if reason and reason != seen.judged.status:  # "above" in one unit already says more
                moves[kind, reason] += [
                    one.result.id for *_rest, one in _numbers(knowledge, part)[-count:]]
    found: dict[str, Risk] = {}
    for (kind, reason), results in sorted(moves.items()):
        key = f"{kind}:{seen.marker.id}"
        if key in found:
            key += f":{reason}"  # the units move in different directions
        found[key] = Risk(key, kind, "watch", seen.area, reason, [seen.marker.id], results,
                          newest=seen.result.date)
    return list(found.values())


def _risks(knowledge, series, current, outdated, findings, today) -> list[Risk]:
    found: list[Risk] = []
    covered: set[str] = set()
    for pattern in knowledge.package.patterns:
        if pattern.review.state != "checked":
            continue
        parts = [current.get(one.marker) for one in pattern.results]
        if None in parts or not all(_fits(one.state, seen) for one, seen in
                                    zip(pattern.results, parts, strict=True)):
            continue
        days = [seen.result.date for seen in parts]
        if (max(days) - min(days)).days > knowledge.rules["pattern_days"]:
            continue
        names = [one.marker for one in pattern.results]
        covered.update(names)
        found.append(Risk(
            f"pattern:{pattern.id}", "pattern", "discuss", parts[0].area, "pattern", names,
            [seen.result.id for seen in parts], pattern=pattern.id,
            urgency_known=all(seen.judged.urgency_known for seen in parts),
            without_limit=[seen.marker.id for seen in parts if not seen.judged.urgency_known],
            newest=max(days)))

    if covered & {"systolic", "diastolic"}:
        covered |= {"systolic", "diastolic"}  # one blood pressure
    for marker_id, seen in current.items():
        line = series[marker_id]
        if matters(seen):
            repeat = int(knowledge.rules["repeat_reports"])
            days = {one.result.date: one for one in line}
            last = [days[day] for day in sorted(days)][-repeat:]
            again = len(last) == repeat and all(
                one.judged.status == seen.judged.status for one in last)
            if seen.judged.act_soon:
                urgency, reason = "act", "act_limit"
            elif seen.judged.notable:
                urgency, reason = "discuss", "notable"
            elif again:
                urgency, reason = "discuss", "again"
            else:
                urgency, reason = "watch", "once"
            if urgency == "act" or marker_id not in covered:
                found.append(Risk(
                    f"outside:{marker_id}", "outside", urgency, seen.area, reason, [marker_id],
                    [one.result.id for one in (last if again else [seen])],
                    urgency_known=seen.judged.urgency_known,
                    without_limit=[] if seen.judged.urgency_known else [marker_id],
                    newest=seen.result.date))
        found += _moves(knowledge, seen, line)

    # One entry per area, or old markers would bury everything else.
    late = defaultdict(list)
    for seen in outdated.values():
        if seen.marker.judged:
            late[seen.area].append(seen)
    for area, old in late.items():
        old.sort(key=lambda one: (not matters(one), one.result.date))
        found.append(Risk(f"missing:{area}", "missing", "watch", area, "missing",
                          [one.marker.id for one in old], [one.result.id for one in old],
                          newest=max(one.result.date for one in old)))

    for one in findings:
        reason = follow_up(knowledge, one, today)
        if reason:
            found.append(Risk(f"finding:{one.id}", "finding",
                              "discuss" if reason == "needed" else "act", one.area, reason,
                              finding=one.id, newest=one.date))
    return _together(found)


def _in_order(risks: list[Risk]) -> list[Risk]:
    """Most urgent first, and newest first within the same urgency."""
    risks.sort(key=lambda one: -(one.newest or date.min).toordinal())
    return sorted(risks, key=lambda one: URGENCY[one.urgency])


def _together(risks: list[Risk]) -> list[Risk]:
    """Both numbers of the blood pressure are one point, not two."""
    found = {one.key: one for one in risks}
    for kind in ("outside", "trend"):
        upper, lower = found.get(f"{kind}:systolic"), found.get(f"{kind}:diastolic")
        if upper and lower:
            worse = min(upper, lower, key=lambda one: URGENCY[one.urgency])
            upper.urgency, upper.reason = worse.urgency, worse.reason
            upper.markers += lower.markers
            upper.results += lower.results
            upper.without_limit = list(dict.fromkeys(
                [*upper.without_limit, *lower.without_limit]))
            upper.urgency_known = upper.urgency_known and lower.urgency_known
            del found[lower.key]
    return list(found.values())


def _fits(state: str, seen: Seen) -> bool:
    status = seen.judged.status
    if state == "outside":
        return seen.judged.off
    return seen.judged.fine if state == "within" else status == state


def follow_up(knowledge: Knowledge, finding, today: date) -> str | None:
    """overdue, due or needed. None: nothing to do now."""
    if finding.follow_up == "none":
        return None
    if finding.due is not None:
        if finding.due < today:
            return "overdue"
        soon = months_before(finding.due, int(knowledge.rules["follow_up_months"])) <= today
        if soon and finding.follow_up == "needed":
            return "due"
    return "needed" if finding.follow_up == "needed" else None


def _area(area, series, current, outdated, findings, risks, strange, today) -> AreaStatus:
    mine = {marker_id: line for marker_id, line in series.items() if line[-1].area == area.id}
    own = [one for one in findings if one.area == area.id]
    count = sum(len(line) for line in mine.values())
    dates = [line[-1].result.date for line in mine.values()] + [one.date for one in own]
    if strange:
        dates.append(strange)

    def is_(status, reason, markers=(), about=()):
        return AreaStatus(area.id, status, reason, list(markers), [one.id for one in about],
                          count, max(dates, default=None), clarified)

    now = {marker_id: seen for marker_id, seen in current.items() if marker_id in mine}
    clarified = [name for name, seen in now.items() if matters(seen) and seen.clarified]
    open_ = [one for one in own if one.follow_up == "needed"]
    notable = [name for name, seen in now.items() if seen.judged.notable and seen.stands_out]
    notable.sort(key=lambda name: not now[name].judged.act_soon)
    if notable:
        return is_("notable", "notable", notable, open_)
    readings = {one.reason: one for one in risks if one.kind == "readings"}
    urgent = next((one for one in readings.values() if one.urgency == "act"), None)
    if urgent:
        return is_("notable", urgent.reason, urgent.markers, open_)
    if open_:
        return is_("finding", "finding", [], open_)
    outside = [name for name, seen in now.items() if seen.stands_out]
    if outside:
        return is_("watch", "outside", outside)
    if readings:
        reason, one = next(iter(readings.items()))
        return is_("watch", reason, one.markers)
    moving = list(dict.fromkeys(
        name for one in risks if one.kind == "trend" for name in one.markers if name in now))
    if moving:
        return is_("watch", "trend", moving)
    if not mine:
        if own:
            return is_("nothing_open", "nothing_open", [], own)
        if not strange:
            return is_("no_data", "nothing")
    # A new result that is never judged does not make the old ones current.
    old = [name for name, line in mine.items() if name in outdated and line[-1].marker.judged]
    if not now and not old and strange and strange >= months_before(today, STRANGE_MONTHS):
        return is_("not_judged", "unknown_names")
    if not now or old and not any(seen.marker.judged for seen in now.values()):
        return is_("outdated", "outdated", old or list(mine))
    missing = [name for name in area.core if name not in now]
    unclear = [name for name in area.core or now if name in now and not now[name].judged.fine
               and not now[name].judged.off]
    if area.core and not missing and not unclear:
        if clarified:
            return is_("clarified", "clarified", clarified)
        return is_("fine", "fine", area.core)
    # Nothing is wrong, but something is missing. A bad value does not become good with time.
    bad = [name for name in mine if name in outdated and matters(outdated[name])]
    if bad:
        return is_("outdated", "was_outside", bad)
    status = "partial" if any(
        seen.judged.fine or seen.judged.harmless for seen in now.values()) else "not_judged"
    if clarified and (status == "not_judged" or not area.core):
        return is_("clarified", "clarified", clarified)
    if missing:
        return is_(status, "core_missing", missing)
    if unclear and (area.core or status == "not_judged"):
        return is_(status, "core_unclear", unclear)
    return is_(status, "no_core")
