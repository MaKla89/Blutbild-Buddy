"""Arterial or venous blood? The oxygen in a sample only means something if that is clear.

"Venous blood shows the acid-base balance, but not the oxygen status of the body"
(gesundheit.gv.at, laboratory values, oxygen saturation). A normal venous value beside
an arterial range looks like a dangerous lack of oxygen, and a real one could be taken for
venous blood. So fixed rules compare three things: what the report says, which ranges it
prints, and what the values look like. If they do not agree, a person is asked.
"""

import re
from collections import defaultdict
from typing import Literal

from blutbild_buddy import reading
from blutbild_buddy.knowledge import names

Kind = Literal["arterial", "venous", "capillary"]

VENOUS = {"po2": "po2_venous", "oxygen_saturation": "oxygen_saturation_venous",
          "horovitz": "horovitz_venous"}
ARTERIAL = {venous: arterial for arterial, venous in VENOUS.items()}
MMHG_IN_KPA = 7.50062

_WORDS: tuple[tuple[Kind, re.Pattern], ...] = (
    # "Arterialized capillary blood" is capillary blood.
    ("capillary", re.compile(r"[ck]apil|капил|włośnicz", re.IGNORECASE)),
    ("venous", re.compile(r"ven(ö|oe|ou|os)|\bven(e|a|\.|$)|\bvein|żyln|веноз", re.IGNORECASE)),
    ("arterial", re.compile(r"art[eé]r|\bart\.|tętnic|артер", re.IGNORECASE)),
)
# (lowest limit of an arterial range, venous up to, arterial from), in mmHg and %. The values
# only decide whether to ask. In arterial blood, 65 to 100 mmHg and 95 to 99 % are usual, and
# venous blood has about 60 mmHg less.
_TYPICAL = {"po2": (60, 50, 65), "oxygen_saturation": (88, 85, 92)}


def kind_in(text: str) -> Kind | None:
    found = [kind for kind, words in _WORDS if words.search(text)]
    return None if found == ["venous", "arterial"] else found[0] if found else None


_BLOOD = re.compile(r"\W*\w*(blut|blood|sang|sangre|sangue|krew|bloed|кров)\w*\W*", re.IGNORECASE)


def is_note(name: str, value: str) -> bool:
    """A row that says how the sample was taken, in any language. Not a result."""
    words = [one for one in value.split() if not _BLOOD.fullmatch(one)]
    return names.is_note(name) or len(words) <= 1 and not re.search(r"\d", value) and (
        kind_in(value) is not None)


def _measured(entry: dict) -> str | None:
    """po2 or oxygen_saturation, if it was measured in a sample of blood."""
    marker = entry["content"]["marker_id"]
    marker = ARTERIAL.get(marker, marker)
    # SpO2 is measured on the finger.
    return marker if marker in _TYPICAL and "spo2" not in entry["printed"]["name"].casefold() \
        else None


def _factor(marker: str, unit: str, number: float | None) -> float:
    if marker == "po2":
        return MMHG_IN_KPA if "kpa" in unit.casefold() else 1
    return 100 if number is not None and number <= 1 else 1  # 0.97 is 97 %


def _said(entries: list[dict]) -> Kind | None:
    said = set()
    for one in entries:
        printed = one["printed"]
        if is_note(printed["name"], printed["value"]):
            said.add(kind_in(printed["value"]))
        elif _measured(one):
            said |= {kind_in(printed[place]) for place in ("name", "heading", "column")
                     if printed.get(place)}
            if one["content"]["marker_id"] in ARTERIAL:
                said.add("venous")
    said.discard(None)
    return said.pop() if len(said) == 1 else None


def _ranges(entries: list[dict]) -> Kind | None:
    for one in entries:
        marker, content = _measured(one), one["content"]
        limits = reading.limits(content["range"]) if marker else None
        if not limits:
            continue
        low, high = limits[:2]
        factor = _factor(marker, content["unit"] or limits[2], high if high is not None else low)
        arterial, venous, _from = _TYPICAL[marker]
        if low is not None and low * factor >= arterial:
            return "arterial"
        if high is not None and high * factor <= venous + 10:
            return "venous"
    return None


def _values(entries: list[dict]) -> Kind | None:
    """What all oxygen values of the sample look like. Nothing in between."""
    looks = set()
    for one in entries:
        marker, content = _measured(one), one["content"]
        number = reading.number(content["value"]) if marker else None
        if number is None:
            continue
        number *= _factor(marker, content["unit"], number)
        _limit, venous, arterial = _TYPICAL[marker]
        looks.add("venous" if number <= venous else "arterial" if number >= arterial else None)
    return looks.pop() if len(looks) == 1 else None


def assign(content: dict, kind: Kind) -> dict:
    """The same value as a marker of this kind of blood."""
    to = VENOUS if kind == "venous" else ARTERIAL
    return content | {"marker_id": to.get(content["marker_id"], content["marker_id"])}


def compare(found: list[dict]) -> list[dict]:
    """Samples of which nobody can tell the kind of blood. Clear venous ones are marked."""
    samples = defaultdict(list)
    for one in found:
        if one["kind"] == "value":
            samples[one["printed"].get("sample", "")].append(one)
    unclear = []
    for sample, entries in samples.items():
        oxygen = [one for one in entries if _measured(one)]
        said, ranges, values = _said(entries), _ranges(oxygen), _values(oxygen)
        if not oxygen or said == "capillary":
            continue
        if said == "venous":
            ask = "arterial" in (ranges, values)
        elif said == "arterial":
            ask = values == "venous"
        else:
            ask = values == "venous" and ranges != "venous"
        if ask:
            unclear.append({
                "id": sample, "header": oxygen[0]["printed"].get("column", ""), "said": said,
                "ranges": ranges, "values": values, "examples": list(dict.fromkeys(
                    f"{one['printed']['name']}: {one['printed']['value']} "
                    f"{one['printed']['unit']}".strip() for one in oxygen))[:3]})
        elif said == "venous" or said is None and ranges == values == "venous":
            for one in entries:
                before = one["content"]
                one["content"] = assign(before, "venous")
                if one["content"] != before:
                    # It is not judged, so it needs no range.
                    one["questions"] = [each for each in one["questions"]
                                        if each["code"] != "range_missing"]
    return unclear
