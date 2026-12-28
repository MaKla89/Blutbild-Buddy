"""What must be true before a package is used."""

import datetime
import json
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations

from pydantic import ValidationError

from blutbild_buddy.knowledge.lookup import name_key, unit_key
from blutbild_buddy.knowledge.model import FORMAT, RULES, Marker, Package, Range, Review, Unit


@dataclass(frozen=True)
class Fault:
    """`code` is translated by the interface. `detail` needs no translation."""

    code: str
    entry: str = ""
    detail: str = ""


def read(content: object) -> tuple[Package | None, list[Fault]]:
    """Read a package. Without faults it can be used."""
    if not isinstance(content, dict) or "format" not in content or "markers" not in content:
        return None, [Fault("no_package")]
    if content["format"] != FORMAT:
        return None, [Fault("other_format", detail=str(content["format"])[:20])]
    try:
        package = Package.model_validate(content)
    except ValidationError as error:
        faults = [
            Fault("wrong_field", _entry_at(content, one["loc"]),
                  f"{'.'.join(str(step) for step in one['loc'])}: {one['msg']}"[:300])
            for one in error.errors(include_input=False, include_url=False)
        ]
        return None, faults
    return package, check(package)


def read_text(text: bytes | str) -> tuple[Package | None, list[Fault]]:
    try:
        return read(json.loads(text))
    except (ValueError, RecursionError):
        return None, [Fault("no_package")]


def _entry_at(content: dict, steps: tuple) -> str:
    """The ID of the entry that a wrong field belongs to."""
    try:
        return str(content[steps[0]][steps[1]]["id"])[:60]
    except (KeyError, IndexError, TypeError):
        return ""


def check(package: Package) -> list[Fault]:
    return [
        *_twice(package), *_spellings(package), *_references(package), *_rules(package),
        *(fault for marker in package.markers for fault in _marker(package, marker)),
        *_reviews(package),
    ]


def _twice(package: Package) -> Iterator[Fault]:
    for part in ("units", "words", "areas", "rules", "markers", "patterns", "effects"):
        seen = set()
        for one in getattr(package, part):
            if one.id in seen:
                yield Fault("id_twice", one.id)
            seen.add(one.id)


def _spellings(package: Package) -> Iterator[Fault]:
    owners: dict = {}
    entries = [
        *((("marker", one.material), one.id, name_key(name), name)
          for one in package.markers
          for name in (one.name.de, one.name.en, *one.spellings, *one.short_names)),
        *(("word", one.id, name_key(name), name)
          for one in package.words for name in (one.name.de, one.name.en, *one.spellings)),
        *(("unit", one.id, unit_key(name), name)
          for one in package.units for name in (one.id, *one.spellings)),
    ]
    reported = set()
    for group, owner, key, name in entries:
        if not key:
            yield Fault("spelling_empty", owner, name)
            continue
        first = owners.setdefault((group, key), owner)
        if first != owner and (group, key) not in reported:
            reported.add((group, key))
            yield Fault("spelling_twice", owner, f"{name} ({first})")


def _references(package: Package) -> Iterator[Fault]:
    units = {one.id for one in package.units}
    words = {one.id for one in package.words}
    areas = {one.id for one in package.areas}
    markers = {one.id: one for one in package.markers}
    for one in package.markers:
        if one.area not in areas:
            yield Fault("unknown_area", one.id, one.area)
        for unit in (*one.units, one.unit, *(part.unit for part in (*one.ranges, *one.limits)),
                     *(unit for part in one.conversions for unit in (part.source, part.to))):
            if unit is not None and unit not in units:
                yield Fault("unknown_unit", one.id, unit)
            elif unit is not None and unit not in one.units:
                yield Fault("unit_not_accepted", one.id, unit)
        for word in {word for part in one.ranges for word in part.expected} - words:
            yield Fault("unknown_word", one.id, word)
        for other in set(one.related) - markers.keys():
            yield Fault("unknown_marker", one.id, other)
    for area in package.areas:
        for core in area.core:
            if core not in markers:
                yield Fault("unknown_marker", area.id, core)
            elif markers[core].area != area.id:
                yield Fault("core_elsewhere", area.id, core)
    for pattern in package.patterns:
        named = [part.marker for part in pattern.results]
        for other in set(named) - markers.keys():
            yield Fault("unknown_marker", pattern.id, other)
        if len(set(named)) < len(named):
            yield Fault("marker_twice", pattern.id)
    sides = set()
    for effect in package.effects:
        for part in effect.results:
            if part.marker not in markers:
                yield Fault("unknown_marker", effect.id, part.marker)
            if effect.review.state == "rejected":
                continue
            if (part.marker, part.state) in sides:
                yield Fault("effect_twice", effect.id, part.marker)
            sides.add((part.marker, part.state))


def _rules(package: Package) -> Iterator[Fault]:
    found = {one.id for one in package.rules}
    for missing in set(RULES) - found:
        yield Fault("rule_missing", missing)
    for other in found - set(RULES):
        yield Fault("rule_unknown", other)


def show(one: Range) -> str:
    if one.expected:
        text = " / ".join(one.expected)
    elif one.highest_titer is not None:
        text = f"1:{one.highest_titer}"
    else:
        low, high = ("" if bound is None else f"{bound:g}" for bound in (one.low, one.high))
        text = f"{low}–{high} {one.unit or ''}".strip()
    if one.sex:
        text += f", {one.sex}"
    if one.age_from is not None or one.age_to is not None:
        text += f", {one.age_from or 0:g}–{'' if one.age_to is None else f'{one.age_to:g}'} y"
    return text


def _marker(package: Package, marker: Marker) -> Iterator[Fault]:
    units = {one.id: one for one in package.units}
    known = {None: None} | {name: unit.dimension for name, unit in units.items()}
    for one in marker.ranges:
        given = (one.low is not None or one.high is not None, bool(one.expected),
                 one.highest_titer is not None)
        if sum(given) != 1 or (one.unit is not None and not given[0]):
            yield Fault("range_unclear", marker.id, show(one))
        elif one.kind not in marker.results:
            yield Fault("range_kind", marker.id, show(one))
        if one.low is not None and one.high is not None and one.low > one.high:
            yield Fault("range_order", marker.id, show(one))
        if one.age_from is not None and one.age_to is not None and one.age_from >= one.age_to:
            yield Fault("range_order", marker.id, show(one))
    for first, second in combinations(
            (one for one in marker.ranges if one.review.state != "rejected"), 2):
        if (first.kind == second.kind and first.condition == second.condition
                and known.get(first.unit) == known.get(second.unit)
                and _same_people(first, second)):
            yield Fault("range_overlap", marker.id, f"{show(first)} / {show(second)}")
    if marker.unit is None and marker.units:
        yield Fault("unit_missing", marker.id)
    if all(name in units for name in _units_of(marker)):
        yield from _limits(marker, units)
        yield from _conversions(marker, units)


def _units_of(marker: Marker) -> set[str]:
    parts = (*(one.unit for one in (*marker.ranges, *marker.limits)),
             *(unit for one in marker.conversions for unit in (one.source, one.to)))
    return {unit for unit in parts if unit is not None}


def _same_people(first: Range, second: Range) -> bool:
    if first.sex and second.sex and first.sex != second.sex:
        return False
    starts = first.age_from or 0, second.age_from or 0
    ends = (one.age_to if one.age_to is not None else 999 for one in (first, second))
    return max(starts) < min(ends)


def _limits(marker: Marker, units: dict[str, Unit]) -> Iterator[Fault]:
    def size(value: float, unit: str | None) -> tuple[str | None, float]:
        return (None, value) if unit is None else (units[unit].dimension, value * units[unit].scale)

    used = [one for one in marker.limits if one.review.state != "rejected"]
    # A second one is only needed for a unit that cannot be converted, such as lipoprotein (a).
    joined = {frozenset(units[unit].dimension for unit in (one.source, one.to))
              for one in marker.conversions}
    for first, second in combinations(used, 2):
        kinds = frozenset(size(one.value, one.unit)[0] for one in (first, second))
        if (first.level, first.side) == (second.level, second.side) and (
                len(kinds) == 1 or None in kinds or kinds in joined):
            yield Fault("limit_twice", marker.id)
            break
    for limit in used:
        sign = 1 if limit.side == "above" else -1
        dimension, value = size(limit.value, limit.unit)
        inner = [(one.high if sign == 1 else one.low, one.unit) for one in marker.ranges
                 if one.condition is None and one.review.state != "rejected"]
        if limit.level == "act_soon":
            inner += [(one.value, one.unit) for one in used
                      if one.level == "notable" and one.side == limit.side]
        for bound, unit in inner:
            if bound is None:
                continue
            other, inner_value = size(bound, unit)
            # A limit inside the normal range would alarm healthy people.
            if other == dimension and sign * (value - inner_value) < -1e-9 * abs(inner_value):
                yield Fault("limit_order", marker.id,
                            f"{limit.value:g} {limit.unit or ''} / {bound:g} {unit or ''}")
                break


def _conversions(marker: Marker, units: dict[str, Unit]) -> Iterator[Fault]:
    seen = set()
    for one in marker.conversions:
        pair = frozenset((units[one.source].dimension, units[one.to].dimension))
        label = f"{one.source} → {one.to}"
        if len(pair) == 1:
            # Only the decimal point moves. The app calculates this by itself.
            yield Fault("conversion_needless", marker.id, label)
        elif pair in seen:
            # One works for both directions and all units of the two dimensions.
            yield Fault("conversion_twice", marker.id, label)
        seen.add(pair)


def _reviews(package: Package) -> Iterator[Fault]:
    today = datetime.date.today()
    parts: list[tuple[str, Review]] = [
        *((one.id, one.review) for one in (
            *package.areas, *package.rules, *package.patterns, *package.effects))]
    for marker in package.markers:
        inner = [*marker.ranges, *marker.limits, *marker.conversions]
        if marker.clear_change:
            inner.append(marker.clear_change)
        parts += [(marker.id, one.review) for one in inner]
    for entry, review in parts:
        if review.state == "checked" and not (review.source and review.reviewer and review.date):
            yield Fault("review_incomplete", entry)
        # One day more, because the reviewer may live in another time zone.
        if review.date and review.date > today + datetime.timedelta(days=1):
            yield Fault("review_future", entry, review.date.isoformat())
