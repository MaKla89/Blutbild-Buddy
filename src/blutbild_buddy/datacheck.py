"""Looks for mistakes in saved results. Suggests changes and never makes them itself."""

import hashlib
import itertools
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from blutbild_buddy import extract, reading, records, unknown
from blutbild_buddy.assess import Assessment, Profile, in_unit
from blutbild_buddy.knowledge import names
from blutbild_buddy.knowledge.lookup import Knowledge, name_key


@dataclass
class Suggestion:
    key: str
    # duplicate, copied, same_sample, day_odd, jump, units, unit_unknown, marker_known,
    # same_name, range_far, range_missing, profile, fasting
    kind: str
    results: list[str]
    marker: str | None = None
    # What accepting it changes in the first result, or in all with `every`. Empty: only a hint.
    change: dict = field(default_factory=dict)
    usual: float | None = None
    every: bool = False
    by_model: bool = False
    range: tuple[float | None, float | None] | None = None
    day: date | None = None  # of the same sample in another report
    other: dict = field(default_factory=dict)  # a second possible answer, instead of `change`


def look(knowledge: Knowledge, results: list, assessment: Assessment, profile: Profile,
         answers: dict[str, dict] | None = None,
         columns: tuple[dict[str, tuple], set[tuple]] = ({}, frozenset())) -> list[Suggestion]:
    """`answers` is what the language model said about unknown names. `columns` says on which
    page and in which sample a result was, for pages with several samples, and on which pages
    a person confirmed that the samples have the same values."""
    found: list[Suggestion] = []
    used = [one for one in results if one.used]
    by_marker, by_name = defaultdict(list), defaultdict(list)
    places, confirmed = columns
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
        else:
            by_name[name_key(one.name)].append(one)
    found += _copied(used, places, confirmed)
    found += _same_samples(knowledge, used)
    found += [Suggestion(f"day:{one.id}:{one.date}", "day_odd", [one.id], one.marker_id)
              for one in used if not records.possible_day(one.date, profile.birth_date)]
    found += [Suggestion(f"fasting:{one.id}", "fasting", [one.id], one.marker_id,
                         {"marker_id": names.FASTING}, other={"name": "Glucose (not fasting)"})
              for one in used if names.fasting_open(one)]
    found += _names(knowledge, used, answers or {})
    for marker_id, line in by_marker.items():
        found += _duplicates(knowledge, marker_id, line, places)
        found += _jumps(knowledge, marker_id, line)
        found += _units(knowledge, marker_id, line)
    for line in by_name.values():
        # Such a name can stand for several tests, so only equal values are a duplicate.
        found += [one for one in _duplicates(knowledge, None, line, places) if one.change]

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


def _copied(used: list, places: dict[str, tuple], confirmed: set[tuple]) -> list[Suggestion]:
    """Two samples of a page with the same numbers: the model often wrote one down twice.

    Then the values of the other sample are missing.
    """
    pages = defaultdict(lambda: defaultdict(dict))
    for one in used:
        if one.id in places and one.kind == "number" and not one.sign:
            page, sample = places[one.id]
            pages[page][sample][one.marker_id or name_key(one.name), one.unit] = one
    found = []
    for (report, _reading, number), samples in pages.items():
        if (report, number) in confirmed:
            continue
        for (left, first), (right, later) in itertools.combinations(samples.items(), 2):
            both = first.keys() & later.keys()
            same = [later[one].id for one in later if one in both
                    and first[one].value == later[one].value]
            if len(both) >= 3 and len(same) >= 0.8 * len(both):
                found.append(Suggestion(
                    f"copied:{report}:{number}:{_short(left + '|' + right)}", "copied", same))
    return found


def _same_samples(knowledge: Knowledge, used: list) -> list[Suggestion]:
    """One sample that two reports give another day, so all its values count twice."""
    samples = defaultdict(list)
    for one in used:
        if one.report_id:
            samples[one.date, one.report_id].append(one)
    found, order = [], sorted(samples)
    for place, (day, report) in enumerate(order):
        for other_day, other in order[place + 1:]:
            if (other_day - day).days > extract.SAMPLE_DAYS:
                break
            if other == report or other_day == day:
                continue
            same = extract.same_sample(knowledge, samples[day, report], samples[other_day, other])
            if not same:
                continue
            # The day of the sample is better than the day of the report. Else the first one.
            later = not all(one.date_source == "report" and twin.date_source == "sample"
                            for one, twin in same)
            found.append(Suggestion(
                extract.sample_key(report, day, other, other_day), "same_sample",
                [pair[later].id for pair in same], None, {"used": False}, every=True,
                day=day if later else other_day))
    return found


def _duplicates(knowledge, marker_id: str | None, line: list,
                places: dict[str, tuple]) -> list[Suggestion]:
    """The same sample saved twice. Two samples of one page are never merged."""
    days = defaultdict(list)
    for one in line:
        days[one.date].append(one)
    found, marker = [], knowledge.markers.get(marker_id)

    def comparable(left, right) -> bool:
        if extract.other_sample(left.time, right.time):
            return False
        (page, sample), (other_page, other) = (
            places.get(one.id, (None, "")) for one in (left, right))
        if page and page == other_page and sample != other:
            return False
        # "%" and absolute numbers of the same cells are no duplicate.
        return left.unit == right.unit or _value(knowledge, marker, right, left.unit) is not None

    for same_day in days.values():
        groups: list[list] = []
        for one in same_day:
            group = next((group for group in groups if all(
                comparable(other, one) and extract.same_value(knowledge, marker, other, one)
                for other in group)), None)
            if group is None:
                groups.append([one])
            else:
                group.append(one)
        stay = []
        for group in groups:
            # The one that says the most stays. If they say the same, the first one.
            stays = max(group, key=lambda one: (
                any(getattr(one, name) is not None
                    for name in ("low", "high", "expected", "highest_titer")),
                reading.sample_time(one.time) is not None))
            stay.append(stays)
            for one in group:
                if one is not stays:
                    first, later = sorted((stays, one), key=group.index)
                    found.append(Suggestion(f"duplicate:{first.id}:{later.id}", "duplicate",
                                            [one.id, stays.id], marker_id, {"used": False}))
        first = stay[0]
        for later in stay[1:]:
            # Different values in one report are different samples. The review asked about them.
            if comparable(first, later) and not (
                    first.report_id and first.report_id == later.report_id) and (
                    not extract.same_value(knowledge, marker, first, later)):
                found.append(Suggestion(f"duplicate:{first.id}:{later.id}", "duplicate",
                                        [later.id, first.id], marker_id))
    return found


def _value(knowledge, marker, one, unit) -> float | None:
    return in_unit(knowledge, marker, one.value, one.unit, unit) if one.kind == "number" else None


def _jumps(knowledge, marker_id: str, line: list) -> list[Suggestion]:
    found, marker = [], knowledge.markers[marker_id]
    in_units = {unit: [(other.date, _value(knowledge, marker, other, unit)) for other in line]
                for unit in {one.unit for one in line}}
    for one in line:
        its_day, its_value = one.date, one.value  # asked thousands of times below
        others = [value for day, value in in_units[one.unit] if value and day != its_day]
        far = [other for other in others if its_value and not 1 / 8 < its_value / other < 8]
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
