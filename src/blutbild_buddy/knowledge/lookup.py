"""Finds markers and units by their printed names, and picks the default range."""

import re
import unicodedata
from datetime import date

from blutbild_buddy.knowledge.model import Conversion, Marker, Package, Range, Unit


def name_key(text: str) -> str:
    """Spaces, hyphens, dots and capital letters do not make another name."""
    return re.sub(r"[\s\-‐‑–—._]", "", unicodedata.normalize("NFKC", text).casefold())


def unit_key(text: str) -> str:
    """Keeps capital letters: G/l are cells, g/l are grams."""
    plain = unicodedata.normalize("NFKC", text).replace("μ", "u").replace(",", ".")
    return re.sub(r"[\s^*]|^[x×](?=10)", "", plain)


def age_on(birth: date, day: date) -> float:
    """In years. Whole years change on the birthday."""
    before = (day.month, day.day) < (birth.month, birth.day)
    years = day.year - birth.year - before
    start_year = birth.year + years
    # 29 February: counted from 1 March in other years.
    leap = birth.month == 2 and birth.day == 29
    start = _safe(start_year, birth, leap)
    end = _safe(start_year + 1, birth, leap)
    return years + max(0, (day - start).days) / (end - start).days


def _safe(year: int, birth: date, leap: bool) -> date:
    try:
        return birth.replace(year=year)
    except ValueError:
        assert leap  # noqa: S101
        return date(year, 3, 1)


class Knowledge:
    """A package, prepared for quick answers. Never changes."""

    def __init__(self, package: Package, own_ranges: frozenset[str] = frozenset()):
        self.package = package
        # Markers whose ranges were set by an admin of this server.
        self.own_ranges = own_ranges
        self.rules = {one.id: one.value for one in package.rules}
        self.markers = {one.id: one for one in package.markers}
        self.units = {one.id: one for one in package.units}
        self.words = {one.id: one for one in package.words}
        self.areas = {one.id: one for one in package.areas}
        self._names = {
            (marker.material, name_key(name)): marker
            for marker in package.markers
            for name in (marker.name.de, marker.name.en, *marker.spellings)
        }
        self._words = {
            name_key(name): word.id
            for word in package.words
            for name in (word.name.de, word.name.en, *word.spellings)
        }
        self._units: dict[str, list[Unit]] = {}
        for unit in package.units:
            for key in {unit_key(name) for name in (unit.id, *unit.spellings)}:
                self._units.setdefault(key, []).append(unit)
                if key != key.casefold():
                    self._units.setdefault(key.casefold(), []).append(unit)

    def find_marker(self, name: str, material: str = "blood") -> Marker | None:
        return self._names.get((material, name_key(name)))

    def find_word(self, text: str) -> str | None:
        return self._words.get(name_key(text))

    def find_unit(self, text: str, marker: Marker | None = None) -> Unit | None:
        """The units of the marker come first, then every other unit.

        `None` if the text fits several units, because a guess could be wrong by
        a factor of a thousand.
        """
        key = unit_key(text)
        found = self._units.get(key) or self._units.get(key.casefold()) or []
        if marker:
            dimensions = {self.units[one].dimension for one in marker.units}
            own = [unit for unit in found if unit.dimension in dimensions]
            # Capital letters may be printed wrongly, so look again without them.
            own = own or [unit for unit in self._units.get(key.casefold(), [])
                          if unit.dimension in dimensions]
            found = own or found
        return found[0] if len({unit.id for unit in found}) == 1 else None

    def convert(self, marker: Marker, value: float, source: str, to: str) -> float | None:
        """`None` if there is no way that was checked. The units then stay apart."""
        start, end = self.units[source], self.units[to]
        if start.dimension == end.dimension:
            return value * (start.scale / end.scale)
        for one in marker.conversions:
            if one.review.state != "checked":
                continue
            result = self._through(one, value, start, end)
            if result is not None:
                return result
        return None

    def _through(self, one: Conversion, value: float, start: Unit, end: Unit) -> float | None:
        left, right = self.units[one.source], self.units[one.to]
        if (start.dimension, end.dimension) == (left.dimension, right.dimension):
            middle = value * (start.scale / left.scale) * one.factor + one.offset
            return middle * (right.scale / end.scale)
        if (start.dimension, end.dimension) == (right.dimension, left.dimension):
            middle = (value * (start.scale / right.scale) - one.offset) / one.factor
            return middle * (left.scale / end.scale)
        return None

    def default_range(self, marker: Marker, kind: str, unit: str | None = None,
                      sex: str | None = None, age: float | None = None) -> Range | None:
        """The one range for this person, in `unit`.

        If a range is limited by sex or age and this is unknown, there is none:
        no answer is better than a range that was made for somebody else.
        """
        fitting = [
            one for one in marker.ranges
            if one.kind == kind and one.condition is None and one.review.state != "rejected"
            and (one.sex is None or one.sex == sex) and _fits_age(one, age)
        ]
        if kind != "number":
            return fitting[0] if fitting else None
        if unit is None:
            return next((one for one in fitting if one.unit is None), None)
        fitting = [one for one in fitting if one.unit is not None]
        # A range in the same kind of unit is better than a converted one.
        same = self.units[unit].dimension
        fitting.sort(key=lambda one: self.units[one.unit].dimension != same)
        for one in fitting:
            if one.unit == unit:
                return one
            low, high = (None if bound is None else self.convert(marker, bound, one.unit, unit)
                         for bound in (one.low, one.high))
            if (low is None) == (one.low is None) and (high is None) == (one.high is None):
                return one.model_copy(update={"low": low, "high": high, "unit": unit})
        return None


def _fits_age(one: Range, age: float | None) -> bool:
    if one.age_from is None and one.age_to is None:
        return True
    if age is None:
        return False
    return (one.age_from or 0) <= age and (one.age_to is None or age < one.age_to)
