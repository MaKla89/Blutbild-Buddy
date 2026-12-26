"""Every number in a text of the language model must be one that it was given."""

import re
from collections.abc import Iterable
from datetime import date

from blutbild_buddy import reading

_MONTHS = (r"jan(?:uary?)?|feb(?:ruary?)?|m(?:ä|ae)rz|mar(?:ch)?|apr(?:il)?|ma[iy]|jun[ie]?"
           r"|jul[iy]?|aug(?:ust)?|sept?(?:ember)?|o[kc]t(?:ober)?|nov(?:ember)?|de[zc](?:ember)?")
_DATE = re.compile(
    r"(?<!\d)(?:\d{1,2}[./-]\s?\d{1,2}[./-]\s?\d{2,4}|\d{4}-\d{1,2}-\d{1,2}"
    r"|\d{1,2}\.?\s+(?:" + _MONTHS + r")\.?\s+\d{4})(?!\d)", re.IGNORECASE)
_NUMBER = re.compile(r"(?<![\w.,])[-−]?\d[\d.,]*(?:[ \u00a0\u202f]\d{3}(?!\d))*")
_UNIT = re.compile(r"\s?(?:%|°|[mµnpk]?(?:g|mol|l|u|iu|ie|eq)\b|/|10[³⁶^])", re.IGNORECASE)
SMALL = 12


def _values(text: str) -> set[float]:
    """1.234 can be read in two ways. Either one may be meant."""
    plain = re.sub(r"[ \u00a0\u202f]", "", text).rstrip(".,").replace("−", "-")
    ways = [plain.replace(",", ".") if "." not in plain else plain]
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", plain):
        ways.append(plain.replace(".", "").replace(",", "."))
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", plain):
        ways.append(plain.replace(",", ""))
    found = set()
    for one in ways:
        try:
            found.add(abs(float(one)))
        except ValueError:
            continue
    return found


def in_text(text: str) -> set[float]:
    return {value for one in _NUMBER.findall(_DATE.sub(" ", text)) for value in _values(one)}


def strange(text: str, given: str, names: Iterable[str] = ()) -> list[str]:
    """The numbers and dates in `text` that are not in `given`.

    Small whole numbers without a unit are normal language: "two of 3 markers".
    Numbers in names of markers, such as T3, are none.
    """
    for name in sorted((one for one in names if re.search(r"\d", one)), key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", text, flags=re.IGNORECASE)
    dates = {reading.day(one) for one in _DATE.findall(given)}
    years = {float(one.year) for one in dates if one}
    found = [one for one in _DATE.findall(text) if reading.day(one) not in dates]
    text = _DATE.sub(" ", text)
    known = in_text(given)
    for match in _NUMBER.finditer(text):
        values = _values(match[0])
        if values & known or values & years:
            continue
        whole = match[0].rstrip(".,")
        if whole.isdigit() and int(whole) <= SMALL and not _UNIT.match(text[match.end():]):
            continue
        found.append(whole)
    return found


def written(value: float, language: str) -> str:
    text = f"{value:.6g}"
    if "e" in text:
        text = f"{value:.0f}" if abs(value) > 1 else f"{value:.8f}".rstrip("0")
    return text.replace(".", ",") if language == "de" else text


def written_day(day: date, language: str) -> str:
    return day.strftime("%d.%m.%Y") if language == "de" else day.isoformat()
