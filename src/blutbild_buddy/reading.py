"""Reads values and ranges as they are printed or typed in, in the common languages.

Nothing here guesses. What is not clearly a number, a word, a titer or a range
comes back as "not readable", and the original text is always kept.
"""

import re
import unicodedata
from collections.abc import Iterable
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
# German, English, French, Spanish, Italian, Portuguese, Dutch, Polish, Czech and Russian
_LESS = (r"<=|=<|≤|<|(?:kleiner(?: als| dan)?|unter|weniger als|below|under|less than"
         r"|inf[ée]rieure? à|moins de|menor (?:de|que|a)|inferior a|inferiore a|minore di|meno di"
         r"|menos de|abaixo de|onder|lager dan|minder dan|poniżej|mniej niż|méně než|pod|менее"
         r"|меньше|ниже)\b")
_MORE = (r">=|=>|≥|>|(?:größer(?: als)?|über|mehr als|above|over|greater than|more than"
         r"|sup[ée]rieure? à|plus de|mayor (?:de|que|a)|superior a|superiore a|maggiore di|più di"
         r"|más de|maior que|mais de|acima de|boven|hoger dan|groter dan|meer dan|powyżej"
         r"|więcej niż|více než|nad|более|больше|выше)\b")
_SIGN = re.compile(rf"^\s*(?:(?P<less>{_LESS})|{_MORE})\s*", re.IGNORECASE)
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
        sign = "<" if match["less"] else ">"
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
_UNTIL = r"(?:bis(?: zu)?|up to|jusqu['’]à|hasta|fino a|até|tot|do|до)\b"
_SINCE = r"(?:ab|von|from|à partir de|de|desde|da|dal|vanaf|van|od|от|с)\b"
_ONE = re.compile(rf"(?:(?P<upper>{_LESS}|{_UNTIL})|{_MORE}|{_SINCE})\s*"
                  rf"(?P<bound>{_TOKEN})(?P<rest>.*)", re.IGNORECASE)
_TWO = re.compile(
    rf"(?:(?:zwischen|between|entre|tra|tussen)\s+|{_SINCE}\s*)?({_TOKEN})\s*"
    rf"(?:–|—|−|-|~|÷|(?:bis|to|and|und|à|a|y|e|et|al|até|tot|en|do|до)\b)\s*({_TOKEN})(.*)",
    re.IGNORECASE)


def _tail_ok(rest: str) -> bool:
    """Not another number, but a unit such as 10³/µl may follow."""
    rest = rest.strip()
    return bool(_POWER_UNIT.match(rest)) or not re.match(r"[.,+\-–—−~<>=≤≥\d]", rest)


def _range(text: str, unit: str | None = None) -> tuple[float | None, float | None, str] | None:
    raw = text.strip().strip("[]()").strip()
    match = _TWO.fullmatch(raw)
    if match and _tail_ok(match[3]):
        context = unit or match[3].strip() or None
        grouped = any(_dot_is_thousands(re.sub(r"[\s+\-−]", "", part))
                      for part in (match[1], match[2]))
        low, high = (number(part, context, grouped) for part in (match[1], match[2]))
        if low is None or high is None:
            return None
        return low, high, match[3].strip()
    match = _ONE.fullmatch(raw)
    if match and _tail_ok(match["rest"]):
        rest = match["rest"].strip()
        bound = number(match["bound"], unit or rest or None)
        if bound is None:
            return None
        return (None, bound, rest) if match["upper"] else (bound, None, rest)
    return None


_EITHER = re.compile(r"\s*(?:/|\b(?:oder|or|ou|of|o|lub|или)\b|,)\s*")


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
    words = [_word(part, knowledge) for part in _EITHER.split(raw)]
    if words and all(words):
        return Expected(words=tuple(dict.fromkeys(words)))
    found = _range(raw, unit)
    if found is None:
        return None
    low, high, rest = found
    if low is not None and high is not None and low > high:
        return None
    return Expected(low=low, high=high, rest=rest)


def limits(text: str) -> tuple[float | None, float | None, str] | None:
    """(from, to, rest) of a printed range without words, in any order."""
    return _range(text)


def looks_reversed(text: str) -> bool:
    found = _range(text)
    return bool(found and None not in found[:2] and found[0] > found[1])


def unit_of(text: str, knowledge: Knowledge, marker: Marker | None) -> str | None:
    found = knowledge.find_unit(text, marker) if text.strip() else None
    return found.id if found else None


_DAY = re.compile(r"(?<!\d)(\d{1,2})([./-])\s?(\d{1,2})\2\s?(\d{4}|\d{2})(?!\d)")
_ISO = re.compile(r"(?<!\d)(\d{4})([-./])\s?(\d{1,2})\2\s?(\d{1,2})(?!\d)")
# The first letters of the months, without accents. Names that mean different months in
# different languages are left out, such as "listopad". Then a person enters the date.
_MONTHS = [set(one.split()) for one in (
    "jan jän ene gen sty oca янв", "feb fev lut sub фев", "mar mrz maa mrt mär мар",
    "apr avr abr kwi nis апр", "may mai mei mag maj мая май", "jun juin giu cze haz июн",
    "jul juil lug lip tem июл", "aug aou ago sie agu ağu авг", "sep set wrz eyl сен",
    "oct okt ott out paz eki окт", "nov kas ноя", "dec dez dic des gru ara дек")]
_LETTERS = r"([^\W\d_]{3,12})"
_NAMED = re.compile(
    rf"(?<!\d)(\d{{1,2}})(?:\.|er|º|st|nd|rd|th)?[\s-]+(?:de\s+)?{_LETTERS}\.?,?[\s-]+"
    r"(?:de\s+)?(\d{4})(?!\d)", re.IGNORECASE)
_MONTH_NAME_FIRST = re.compile(
    rf"(?<!\w){_LETTERS}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})(?!\d)", re.IGNORECASE)


def _month(name: str) -> int | None:
    plain = "".join(one for one in unicodedata.normalize("NFD", name.casefold())
                    if not unicodedata.combining(one) or one == "\u0306")
    plain = unicodedata.normalize("NFC", plain)
    found = [number for number, starts in enumerate(_MONTHS, 1)
             for start in starts if plain.startswith(start)]
    return found[0] if len(set(found)) == 1 else None


def day_order(text: str) -> Literal["day", "month", "either"] | None:
    """What a date with slashes says about the order. Dots and hyphens: day first."""
    match = _DAY.search(text)
    if not match or match[2] != "/" or _ISO.search(text):
        return None
    first, second = int(match[1]), int(match[3])
    if first == second:
        return None
    return "day" if first > 12 else "month" if second > 12 else "either"


_HYPHENS = re.compile(r"(?<!\d)(\d{1,2})-(\d{1,2})-(\d{4}|\d{2})(?!\d)")


def table_day(text: str) -> str:
    """A date in a table with readings from home. Apps and devices also write the American
    order with hyphens, so "03-04-2026" is as uncertain there as with slashes."""
    return _HYPHENS.sub(r"\1/\2/\3", text)


def table_order(cells: Iterable[str]) -> Literal["day", "month", "either"] | None:
    """One clear date decides for the whole table. "either": nothing in it proves the order."""
    said = {day_order(table_day(one)) for one in cells} - {None}
    clear = said - {"either"}
    return clear.pop() if len(clear) == 1 else "either" if said else None


def day(text: str, month_first: bool = False) -> date | None:
    """A printed date, day before month. The time behind it does not matter."""
    match = _ISO.search(text)
    if match:
        year, month, number = int(match[1]), int(match[3]), int(match[4])
    elif match := _DAY.search(text):
        number, month, year = int(match[1]), int(match[3]), int(match[4])
        if match[2] == "/" and (month > 12 >= number or month_first and number <= 12):
            number, month = month, number  # the American order
        if year < 100:
            year += 2000 if year <= date.today().year % 100 else 1900
    elif match := _NAMED.search(text):
        number, month, year = int(match[1]), _month(match[2]), int(match[3])
    elif match := _MONTH_NAME_FIRST.search(text):
        number, month, year = int(match[2]), _month(match[1]), int(match[3])
    else:
        return None
    try:
        found = date(year, month, number) if month else None
    except ValueError:
        return None
    return found if found and year >= 1880 else None


TIME = re.compile(r"(?<![\d.:])(\d{1,2})(?:[:h]|\.(?=\d{2}\s*uhr))\s?(\d{2})(?::\d{2}(?:\.\d+)?)?"
                  r"\s*(?:([ap])\.?\s?m\b\.?)?(?![\d])", re.IGNORECASE)


def clock(text: str) -> str | None:
    """A printed time as "14:30". With a.m. and p.m. as well."""
    match = TIME.search(text)
    if not match:
        return None
    hour, minute = int(match[1]), int(match[2])
    if match[3]:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if match[3].lower() == "p" else 0)
    return f"{hour:02}:{minute:02}" if hour < 24 and minute < 60 else None


def sample_time(text: str | None) -> str | None:
    """The time of a blood sample. Laboratories and models write "00:00" if they know none."""
    found = clock(text or "")
    return None if found == "00:00" else found
