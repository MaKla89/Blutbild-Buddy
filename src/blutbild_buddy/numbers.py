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
_NUMBER = re.compile(
    r"(?<![\w.,])(?:(?<!\d\s)[-−–]|minus\s+)?"
    r"(?:\d[\d.,]*|[.,]\d+)(?:[ \u00a0\u202f]\d{3}(?!\d))*(?:e[+-]?\d+)?",
    re.IGNORECASE)
_UNIT = re.compile(r"\s?(?:%|°|[mµnpk]?(?:g|mol|l|u|iu|ie|eq)\b|/|10[³⁶^])", re.IGNORECASE)
_AS_COUNT = re.compile(r"\s+[^\W\d]")
SMALL = 12
# "Take 2 tablets" has no unit, but it is never just normal language.
_DOSE = re.compile(
    r"(?<!\w)(?:\d[\d.,/]*|[½¼¾]|one|two|three|four|five|six|half an?"
    r"|zwei|drei|vier|fünf|sechs|eine halbe|je eine)\s+"
    # "If one drops, ..." is something else.
    r"(?:drops(?=\s+(?:of|a|per|each|every|daily|twice)\b|[.;]|$)|(?:\w+\s+)?"
    r"(?:tablets?|pills?|capsules?|puffs?|sachets?|ampoules?|injections?|(?:tea|table)?spoons?"
    r"|tabletten?|pillen?|kapseln?|tropfen|hub|hübe|beutel|ampullen?|spritzen?|(?:tee|ess)löffel"
    r"|units of insulin|(?:insulin-?)?einheiten insulin))(?!\w)", re.IGNORECASE)

# An amount of something to take. "30 mg/dl" is a result, but "30 mg", "30 mg/kg" are not.
_AMOUNT = re.compile(r"\d\s?(?:mg|µg|μg|mcg|ug|g|ml|iu|ie|i\.\s?e\.)(?!\w)"
                     r"(?!\s?/\s?(?:[dmµnf]?l|g|m?mol)\b)", re.IGNORECASE)


_AMOUNTS = {"½": 0.5, "¼": 0.25, "¾": 0.75, "1/2": 0.5, "1/4": 0.25, "3/4": 0.75, "half": 0.5,
            "halbe": 0.5, "one": 1, "eine": 1, "two": 2, "zwei": 2, "three": 3, "drei": 3,
            "four": 4, "vier": 4, "five": 5, "fünf": 5, "six": 6, "sechs": 6}


def _dose(text: str) -> set[tuple[float, str]]:
    """What is taken, so that "1 tablet" is the same as "one tablet"."""
    words = text.lower().split()
    amounts = {_AMOUNTS[one] for one in words if one in _AMOUNTS}  # "eine halbe" is a half
    what = "hub" if words[-1] == "hübe" else re.sub(r"[ns]$", "", words[-1])
    return {(one, what) for one in ({min(amounts)} if amounts else _values(words[0]))}


def dose_in(text: str, start_before: int) -> bool:
    """Whether a dose begins in the first part of the text."""
    return any(match.start() < start_before
               for pattern in (_AMOUNT, _DOSE) for match in pattern.finditer(text))


def _values(text: str) -> set[float]:
    """1.234 can be read in two ways. Either one may be meant."""
    plain = re.sub(r"minus|[−–]", "-", re.sub(r"\s", "", text.lower())).rstrip(".,")
    ways = [plain.replace(",", ".") if "." not in plain else plain]
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", plain):
        ways.append(plain.replace(".", "").replace(",", "."))
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", plain):
        ways.append(plain.replace(",", ""))
    found = set()
    for one in ways:
        try:
            found.add(float(one))
        except ValueError:
            continue
    return found


def in_text(text: str) -> set[float]:
    return {value for one in _NUMBER.findall(_DATE.sub(" ", text)) for value in _values(one)}


def after(text: str, value: float) -> list[str]:
    """What follows this number, everywhere in the text."""
    text = _DATE.sub(" ", text)
    return [text[one.end():] for one in _NUMBER.finditer(text) if value in _values(one[0])]


def strange(text: str, given: str, names: Iterable[str] = ()) -> list[str]:
    """The numbers and dates in `text` that are not in `given`.

    Small whole numbers without a unit are normal language: "two of 3 markers". But not as a
    dose, and not on their own ("it is 3") if the opposite was given.
    The sign counts, but not of a change in percent: "-12%" is "12% lower".
    Numbers in names of markers, such as T3, are none.
    """
    for name in sorted((one for one in names if re.search(r"\d", one)), key=len, reverse=True):
        pattern = rf"(?<!\w){re.escape(name)}(?!\w)"
        text = re.sub(pattern, " ", text, flags=re.IGNORECASE)
        given = re.sub(pattern, " ", given, flags=re.IGNORECASE)
    dates = {reading.day(one) for one in _DATE.findall(given)}
    years = {float(one.year) for one in dates if one}
    found = [one for one in _DATE.findall(text) if reading.day(one) not in dates]
    text = _DATE.sub(" ", text)
    known = in_text(given)
    doses = {dose for one in _DOSE.findall(given) for dose in _dose(one)}
    found += [one for one in _DOSE.findall(text) if not _dose(one) & doses]
    for match in _NUMBER.finditer(text):
        values, after = _values(match[0]), text[match.end():]
        if re.match(r"\s?%", after):
            values |= {-one for one in values}
        if values & known or values & years:
            continue
        whole = match[0].rstrip(".,")
        small = whole.isdigit() and int(whole) <= SMALL and not _UNIT.match(after)
        if small and (-int(whole) not in known or _AS_COUNT.match(after)):
            continue
        found.append(whole)
    return found


def written(value: float, language: str) -> str:
    text = f"{value:.6g}"
    if "e" in text:
        if abs(value) > 1:
            text = f"{value:.0f}"
        else:
            text = f"{value:.8f}".rstrip("0").rstrip(".")
            if value and not float(text or 0):
                text = repr(value)  # never turn a tiny nonzero value into zero
    return text.replace(".", ",") if language == "de" else text


def written_day(day: date, language: str) -> str:
    return day.strftime("%d.%m.%Y") if language == "de" else day.isoformat()
