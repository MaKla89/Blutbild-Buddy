"""Reads values and ranges as they are printed or typed in, German or English.

Nothing here guesses. What is not clearly a number, a word, a titer or a range
comes back as "not readable", and the original text is always kept.
"""

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from blutbild_buddy.knowledge.lookup import Knowledge
from blutbild_buddy.knowledge.model import Marker

Kind = Literal["number", "words", "titer", "none"]

# Units in which "7.500" means seven thousand five hundred.
_COUNTS = {"/µl", "/μl", "/ul", "/mm3", "/mm³"}
_BODY = re.compile(r"\d[\d.,]*")
_DOTS = re.compile(r"\d{1,3}(?:\.\d{3})+")
_COMMAS = re.compile(r"\d{1,3}(?:,\d{3})+")


def _dot_is_thousands(body: str) -> bool:
    """1.234.567 and 12.500 are thousands. 1.250 is unclear, 0.250 never is."""
    if not _DOTS.fullmatch(body) or body.startswith("0"):
        return False
    return body.count(".") > 1 or len(body.split(".", 1)[0]) >= 2


def number(text: str, unit: str | None = None, thousands: bool = False) -> float | None:
    """One printed number.

    If both signs are there, the last one is the decimal sign. A single comma is
    a decimal comma. A single dot is a decimal point, unless it can only group
    thousands or the unit counts single cells.
    """
    plain = re.sub(r"[\s\u00a0\u202f]+", "", text)
    sign = ""
    if plain[:1] in ("+", "-", "−", "–"):
        sign = "" if plain[0] == "+" else "-"
        plain = plain[1:]
    if plain[-1:] in (".", ","):
        plain = plain[:-1]
    if not _BODY.fullmatch(plain):
        return None
    if "." in plain and "," in plain:
        decimal, group = (".", ",") if plain.rfind(".") > plain.rfind(",") else (",", ".")
        whole, fraction = plain.rsplit(decimal, 1)
        if not re.fullmatch(rf"\d{{1,3}}(?:{re.escape(group)}\d{{3}})*", whole):
            return None
        plain = whole.replace(group, "") + "." + fraction
    elif "," in plain:
        if plain.count(",") > 1:
            if not _COMMAS.fullmatch(plain):
                return None
            plain = plain.replace(",", "")
        else:
            plain = plain.replace(",", ".")
    elif "." in plain:
        count = unit is not None and re.sub(r"\s+", "", unit).lower() in _COUNTS
        if _dot_is_thousands(plain) or (
                _DOTS.fullmatch(plain) and not plain.startswith("0") and (thousands or count)):
            plain = plain.replace(".", "")
        elif plain.count(".") > 1:
            return None
    return float(sign + plain)


_TITER = re.compile(r"1\s*:\s*(\d{1,3}(?:[.,]\d{3})+|\d{1,7})")
_SIGN = re.compile(
    r"^\s*(<=|>=|=<|=>|≤|≥|<|>|kleiner(?: als)?\b|größer(?: als)?\b|unter\b|über\b)\s*",
    re.IGNORECASE)
_LESS = ("<", "≤", "kl", "un")
_GRADE = re.compile(r"\(?\s*(?:(\d)\s*(?:fach\s*)?\+|(\++))\s*\)?", re.IGNORECASE)
_NUMBER = re.compile(
    r"([-+−–]?\s*(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?![\d^])(?:[.,]\d+)?|\d[\d.,]*))(.*)",
    re.DOTALL)
# After a number these make something else of it: a ratio, a power, a second number.
_POWER_UNIT = re.compile(r"[x×*·]?\s*10\s*(?:\^|\*\*|[³⁶⁹])?\s*\d*\s*/\s*[a-zµμ]", re.IGNORECASE)
_NOT_A_UNIT = re.compile(
    r"(?:[:^±]|\+\s*/?\s*-|/\s*\d+(?!\s*[a-zµμ\d.,])|[x×*·]\s*\d|e\s*[-+]?\d|\d|[-–—]\s*\d)"
    r"|(?<![\d.,])(?!1[.,]73)\d+[.,]\d+", re.IGNORECASE)


@dataclass(frozen=True)
class Reading:
    kind: Kind = "none"
    value: float | None = None
    sign: str | None = None  # "<" or ">"
    word: str | None = None  # ID of a word in the knowledge package
    titer: int | None = None
    # A unit or a flag that stood behind the number.
    rest: str = ""


def _titer(text: str) -> int | None:
    match = _TITER.fullmatch(text.strip())
    return int(re.sub(r"[.,]", "", match[1])) if match else None


def _word(text: str, knowledge: Knowledge) -> str | None:
    plain = re.sub(r"\s+", " ", text).strip()
    found = knowledge.find_word(plain)
    if found:
        return found
    # "Negativ (-)" and "neg.*" are the same reading.
    plain = re.sub(r"(?<=\S)\s*\(\s*(?:-|–|−|ø|\++)\s*\)$", "", plain).rstrip("*! ")
    found = knowledge.find_word(plain)
    if found:
        return found
    grade = _GRADE.fullmatch(plain)
    if grade:
        steps = int(grade[1]) if grade[1] else len(grade[2])
        word = f"plus_{steps}"
        return word if word in knowledge.words else None
    return None


def value(text: str, knowledge: Knowledge, unit: str | None = None) -> Reading:
    """What stands in the column with the results."""
    raw = text.strip()
    if not raw:
        return Reading()
    sign, body = None, raw
    match = _SIGN.match(raw)
    if match:
        sign = "<" if match[1].lower().startswith(_LESS) or match[1] == "=<" else ">"
        body = raw[match.end():]
    titer = _titer(body)
    if titer:
        return Reading("titer", titer=titer, sign=sign)
    if sign is None:
        word = _word(raw, knowledge)
        if word:
            return Reading("words", word=word)
        if _range(raw) is not None:
            return Reading()  # a range in the column of the results: wrong column
    match = _NUMBER.fullmatch(body)
    if match:
        rest = match[2].strip()
        if not rest or not _NOT_A_UNIT.search(rest) or _POWER_UNIT.match(rest):
            found = number(match[1], unit or rest or None)
            if found is not None:
                return Reading("number", value=found, sign=sign, rest=rest)
    return Reading()


@dataclass(frozen=True)
class Expected:
    """A printed range: numbers, words or a highest titer."""

    low: float | None = None
    high: float | None = None
    words: tuple[str, ...] = ()
    titer: int | None = None
    rest: str = ""  # a unit behind the numbers


_TOKEN = r"[+\-−]?\s*\d[\d.,]*"  # noqa: S105
_ONE = re.compile(rf"(<=|>=|=<|=>|≤|≥|<|>|bis|ab|unter|über|up to|from)\s*({_TOKEN})(.*)",
                  re.IGNORECASE)
_TWO = re.compile(rf"({_TOKEN})\s*(?:–|—|−|-|~|bis|to)\s*({_TOKEN})(.*)", re.IGNORECASE)
_UPPER = ("<", "≤", "=<", "bis", "unter", "up")


def _tail_ok(rest: str) -> bool:
    return not re.match(r"[.,+\-–—−~<>=≤≥\d]", rest.strip())


def _range(text: str, unit: str | None = None) -> tuple[float | None, float | None, str] | None:
    raw = text.strip().strip("[]()").strip()
    match = _ONE.fullmatch(raw)
    if match and _tail_ok(match[3]):
        bound = number(match[2], unit or match[3].strip() or None)
        if bound is None:
            return None
        upper = match[1].lower().startswith(_UPPER)
        return (None, bound, match[3].strip()) if upper else (bound, None, match[3].strip())
    match = _TWO.fullmatch(raw)
    if match and _tail_ok(match[3]):
        context = unit or match[3].strip() or None
        grouped = any(_dot_is_thousands(re.sub(r"[\s+\-−]", "", part))
                      for part in (match[1], match[2]))
        low, high = (number(part, context, grouped) for part in (match[1], match[2]))
        if low is None or high is None:
            return None
        return low, high, match[3].strip()
    return None


def expected(text: str, knowledge: Knowledge, unit: str | None = None) -> Expected | None:
    """`None` if there is a text that is no usable range, or none at all."""
    raw = text.strip()
    if not raw:
        return None
    match = re.fullmatch(r"(bis|up to|<=|≤|<)?\s*(.*)", raw, re.IGNORECASE | re.DOTALL)
    titer = _titer(match[2])
    if titer:
        # "<1:80" means that 1:80 is already too high. Titers double at each step.
        return Expected(titer=max(1, titer // 2) if match[1] == "<" else titer)
    words = [_word(part, knowledge) for part in re.split(r"\s*(?:/|\boder\b|\bor\b|,)\s*", raw)]
    if words and all(words):
        return Expected(words=tuple(dict.fromkeys(words)))
    found = _range(raw, unit)
    if found is None:
        return None
    low, high, rest = found
    if low is not None and high is not None and low > high:
        return None
    return Expected(low=low, high=high, rest=rest)


def looks_reversed(text: str) -> bool:
    found = _range(text)
    return bool(found and None not in found[:2] and found[0] > found[1])


def unit_of(text: str, knowledge: Knowledge, marker: Marker | None) -> str | None:
    found = knowledge.find_unit(text, marker) if text.strip() else None
    return found.id if found else None


_DAY = re.compile(r"(?<!\d)(\d{1,2})([./-])\s?(\d{1,2})\2\s?(\d{4}|\d{2})(?!\d)")
_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_GERMAN = {"mär": "mar", "mrz": "mar", "mai": "may", "okt": "oct", "dez": "dec"}
_NAMED = re.compile(r"(?<!\d)(\d{1,2})\.?\s+([a-zäöü]{3,9})\.?\s+(\d{4})(?!\d)", re.IGNORECASE)


def day(text: str) -> date | None:
    """A printed date, day before month. The time behind it does not matter."""
    match = _ISO.search(text)
    if match:
        year, month, number = (int(one) for one in match.groups())
    elif match := _DAY.search(text):
        number, month, year = int(match[1]), int(match[3]), int(match[4])
        if match[2] == "/" and month > 12 >= number:
            number, month = month, number  # can only be the American order
        if year < 100:
            year += 2000 if year <= date.today().year % 100 else 1900
    elif match := _NAMED.search(text):
        name = match[2].lower()[:3]
        name = _GERMAN.get(name, name)
        if name not in _MONTHS:
            return None
        number, month, year = int(match[1]), _MONTHS.index(name) + 1, int(match[3])
    else:
        return None
    try:
        found = date(year, month, number)
    except ValueError:
        return None
    return found if year >= 1880 else None
