"""Looks for mistakes in saved results. Suggests changes and never makes them itself."""

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field

from blutbild_buddy import extract, unknown
from blutbild_buddy.assess import Assessment, Profile, in_unit
from blutbild_buddy.knowledge import names
from blutbild_buddy.knowledge.lookup import Knowledge


@dataclass
class Suggestion:
    key: str
    # duplicate, jump, units, unit_unknown, marker_known, same_name, range_far, range_missing,
    # profile
    kind: str
    results: list[str]
    marker: str | None = None
    # What accepting it changes in the first result, or in all with `every`. Empty: only a hint.
    change: dict = field(default_factory=dict)
    usual: float | None = None
    every: bool = False
    by_model: bool = False
    range: tuple[float | None, float | None] | None = None


def look(knowledge: Knowledge, results: list, assessment: Assessment, profile: Profile,
         answers: dict[str, dict] | None = None) -> list[Suggestion]:
    """`answers` is what the language model said about unknown names."""
    found: list[Suggestion] = []
    used = [one for one in results if one.used]
    by_marker = defaultdict(list)
    for one in used:
        printed = one.printed.get("name") or one.name
        if one.marker_id in extract.CLASS_TOTALS and not names.asks_for_class_only(printed):
            # Read before the app could tell antibodies against something from the total amount.
            marker, doubt = extract.find_marker(knowledge, printed, "blood")
            if marker and not doubt and marker != one.marker_id:
                found.append(Suggestion(f"marker:{one.id}", "marker_known", [one.id], marker,
                                        {"marker_id": marker}))
        if one.marker_id in knowledge.markers:
            by_marker[one.marker_id].append(one)
    found += _names(knowledge, used, answers or {})
    for marker_id, line in by_marker.items():
        found += _duplicates(knowledge, marker_id, line)
        found += _jumps(knowledge, marker_id, line)
        found += _units(knowledge, marker_id, line)

    # Averages of the blood pressure have no result that could be corrected.
    current = {marker_id: seen for marker_id, seen in assessment.current.items()
               if seen.marker.material != "body"}
    without_profile = [seen.result.id for seen in current.values()
                       if seen.judged.reason == "profile"]
    if without_profile:
        found.append(Suggestion("profile", "profile", without_profile))
    for marker_id, seen in current.items():
        if seen.judged.reason == "no_range":
            found.append(Suggestion(f"range:{marker_id}", "range_missing", [seen.result.id],
                                    marker_id))
        elif (far := _range_far(knowledge, seen, profile)):
            found.append(far)
    return found


def _short(text: str) -> str:
    """For a key that stays the same as long as the name does."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _names(knowledge: Knowledge, used: list, answers: dict[str, dict]) -> list[Suggestion]:
    """One question for each unknown name, and not for each of its results."""
    found, left = [], []
    for name in unknown.unknown(knowledge, used):
        ids = [one.id for one in name.results]
        marker = unknown.known_marker(knowledge, name)
        by_model = marker is None
        if by_model:
            marker = answers.get(name.key, {}).get("marker")
        if marker in knowledge.markers:
            found.append(Suggestion(
                f"name:{_short(name.key)}:{marker}", "marker_known", ids, marker,
                {"marker_id": marker}, every=True, by_model=by_model))
        else:
            left.append(name)
    named = {one.key: one for one in left}
    for key, main in unknown.together(knowledge, left, answers).items():
        found.append(Suggestion(
            f"same:{_short(key)}:{_short(main)}", "same_name",
            [one.id for one in named[key].results], None, {"name": named[main].name},
            every=True, by_model=True))
    return found


def _range_far(knowledge: Knowledge, seen, profile: Profile) -> Suggestion | None:
    """A printed range that is far from the usual one was often misread."""
    one, used = seen.result, seen.judged.used
    if used is None or used.source != "printed" or one.kind != "number" or not (
            unknown.printed_is_far(knowledge, seen.marker, one.low, one.high, one.unit, profile,
                                   one.date)):
        return None
    usual = unknown.usual_range(knowledge, seen.marker, one.unit, profile, one.date)
    # The same range again is no new question.
    key = f"far:{seen.marker.id}:{one.unit}:{one.low}:{one.high}"
    return Suggestion(key, "range_far", [one.id], seen.marker.id, range=(usual.low, usual.high))


def _duplicates(knowledge, marker_id: str, line: list) -> list[Suggestion]:
    days = defaultdict(list)
    for one in line:
        days[one.date].append(one)
    found = []
    marker = knowledge.markers[marker_id]
    for same_day in days.values():
        for later in same_day[1:]:
            first = same_day[0]
            if first.report_id and first.report_id == later.report_id or (
                    first.time and later.time and first.time != later.time):
                continue  # asked in the review already, or two samples
            if (first.unit, later.unit) != (first.unit, first.unit) and _value(
                    knowledge, marker, later, first.unit) is None:
                continue  # "%" and absolute numbers of the same cells
            same = extract.same_value(knowledge, marker, first, later)
            found.append(Suggestion(
                f"duplicate:{first.id}:{later.id}", "duplicate", [later.id, first.id], marker_id,
                {"used": False} if same else {}))
    return found


def _value(knowledge, marker, one, unit) -> float | None:
    return in_unit(knowledge, marker, one.value, one.unit, unit) if one.kind == "number" else None


def _jumps(knowledge, marker_id: str, line: list) -> list[Suggestion]:
    found, marker = [], knowledge.markers[marker_id]
    for one in line:
        others = [value for other in line if other.date != one.date
                  and (value := _value(knowledge, marker, other, one.unit))]
        far = [other for other in others if one.value and not 1 / 8 < one.value / other < 8]
        if len(others) < 2 or len(far) * 2 <= len(others):
            continue  # with two values nobody knows which one is wrong
        fields = {"kind": one.kind, "value": one.value, "sign": one.sign, "unit": one.unit,
                  "low": one.low, "high": one.high, "printed": one.printed}
        doubt = extract.decimal_point(knowledge, marker, fields, line)
        if doubt and "suggest" in doubt:
            found.append(Suggestion(f"jump:{one.id}:{one.value:g}", "jump", [one.id], marker_id,
                                    doubt["suggest"], doubt.get("usual")))
    return found


def _units(knowledge, marker_id: str, line: list) -> list[Suggestion]:
    marker = knowledge.markers[marker_id]
    numbers = [one for one in line if one.kind == "number"]
    unknown = [one for one in numbers if one.unit not in knowledge.units and
               not (one.unit is None and marker.unit is None)]
    found = [Suggestion(f"unit:{one.id}", "unit_unknown", [one.id], marker_id) for one in unknown]
    known = [one for one in numbers if one.unit in knowledge.units]
    if known:
        newest = known[-1].unit
        # Two ways of counting side by side in each report are normal.
        twice = {one.date for one in known if one.unit != newest} & {
            one.date for one in known if one.unit == newest}
        apart = [one for one in known if one.date not in twice and in_unit(
            knowledge, marker, one.value, one.unit, newest) is None]
        if apart:
            found.append(Suggestion(f"units:{marker_id}:{newest}", "units",
                                    [one.id for one in apart], marker_id))
    return found
