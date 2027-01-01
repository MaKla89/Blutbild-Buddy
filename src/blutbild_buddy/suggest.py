"""Changes to saved results that the assistant may suggest.

The model only names a change and quotes the person who asked for it. Fixed rules decide
whether it is shown, and nothing happens until a person who may edit presses the button. The
button then uses the same addresses as the normal pages.
"""

import re
import unicodedata
from dataclasses import dataclass, field

from blutbild_buddy import numbers, pressure, reading, weight
from blutbild_buddy.texts import Facts

MOST = 5  # suggestions below one answer
MOST_UNUSED = 20
MOST_POINTS = 20
LONGEST_REASON = 300
KINDS = {"NOT_USED": "not_used", "USE_AGAIN": "use_again", "CORRECT": "correct",
         "CLARIFIED": "clarified", "DISCUSSED": "discussed"}
UNCLEAR = {"kind": "unclear", "state": "open"}  # the page says how to do it by hand
READY = {"de": "Ich habe dir unten einen Vorschlag vorbereitet.",
         "en": "I have prepared a suggestion for you below."}

ONLY_LOOKING = """

This account may only look at the results. If the person wants to change something, say that \
somebody who may edit this person has to do it on the page of the value.
"""
RULES = """

CHANGES
You cannot change anything yourself, but the app can show the person a button for a change. \
Suggest one only if the person says in their own words that a value is wrong or should not \
count, that it should count again, that a doctor has explained a result or called it fine, or \
that they have talked about a point with a doctor. Never bring up yourself that a value might \
be an error, and never suggest a change because of what you think about a value. If it is not \
clear which value the person means, ask, and suggest nothing.
For a suggestion, write one of these lines at the very end, after your answer:
CHANGE NOT_USED [R3] "words of the person"
CHANGE USE_AGAIN [U1] "words of the person"
CHANGE CORRECT [R3] = 4.4 "words of the person"
CHANGE CLARIFIED [R3] [R7] "words of the person"
CHANGE DISCUSSED [P1] "words of the person"
- In the quotation marks, copy the part of the person's message that says so, word for word. It \
is saved as the reason.
- NOT_USED: a wrong value, such as a measurement error. CORRECT: only with a number that the \
person wrote as the right one. CLARIFIED: a doctor explained these results or said that they are \
fine. DISCUSSED: they only talked about it.
- If the person means several results, name all that fit in one line. They choose the right ones.
- Say in your answer that they can accept the suggestion below it. Never say that something was \
changed. Use [U1] and [P1] only in these lines.
- Medication cannot be suggested. If the person says that they take something new, take another \
dose or stopped it, and the facts do not have it, say that they can enter it under Data, \
Medication.
"""

_LINE = re.compile(r"^[ \t>*`•–-]*CHANGE\b[ \t:]*(.*)$", re.MULTILINE)
_QUOTES = str.maketrans({**dict.fromkeys("“”„‟«»", '"'), **dict.fromkeys("‘’‚`´", "'"),
                         "\u00a0": " ", "\u202f": " "})
_PARTS = re.compile(r'([A-Z]+(?:[_ ][A-Z]+)?)\b([^"]*)"(.*)"\W*')
_OWN = re.compile(r"\s?\[\s*[UP]\d+(?:\s*[,;/]\s*[UP]\d+)*\s*\]")
_END = re.compile(r"[.!?…]+(?=\s|$)|\n")
# "Can you stop using it?" is a wish. "Was that an error?" is a question.
_WISH = re.compile(r"(?<!\w)(?:bitte|please|(?:kannst|könntest|würdest|magst) du"
                   r"|(?:can|could|would|will) you)(?!\w)", re.IGNORECASE)


@dataclass
class Offer:
    """What can be changed, by the references that the model uses."""

    about: Facts
    results: dict = field(default_factory=dict)
    unused: dict = field(default_factory=dict)
    points: dict = field(default_factory=dict)
    clarifiable: set = field(default_factory=set)

    def text(self) -> str:
        """For the model, below the facts."""
        about, lines = self.about, [RULES.rstrip()]
        names = [name for name, one in self.results.items() if one.id in self.clarifiable]
        lines.append("Results that can be CLARIFIED: "
                     + (", ".join(f"[{one}]" for one in names) or "none"))
        if self.points:
            lines.append("Points that can be DISCUSSED:")
            lines += [f"- [{name}] {about.risk_line(one)}" for name, one in self.points.items()]
        if self.unused:
            lines.append("Results that a person has left out. They do not count, so base nothing "
                         "on them:")
            lines += [f"- [{name}] {about.marker_name(one.marker_id)}, {about.day(one.date)}: "
                      f"{about.value(one)}" for name, one in self.unused.items()]
        return "\n".join(lines)


def offer(about: Facts, areas: list[str], refs: dict[str, str]) -> Offer:
    """`refs`: the results that the model was told about."""
    def chosen(area: str) -> bool:
        return not areas or area in areas

    markers = about.knowledge.markers
    saved = {one.id: one for one in about.results if not isinstance(one, pressure.Average)}
    known = [one for one in saved.values()
             if one.marker_id in markers and chosen(markers[one.marker_id].area)]
    used = {(one.marker_id, one.date, about.value(one)) for one in known if one.used}
    # A copy that was left out only repeats a value that counts.
    unused = [one for one in known if not one.used
              and (one.marker_id, one.date, about.value(one)) not in used][-MOST_UNUSED:]
    points = [one for one in about.assessment.risks
              if chosen(one.area) or one.area == weight.AREA][:MOST_POINTS]
    return Offer(
        about, {name: saved[one] for name, one in refs.items() if one in saved},
        {f"U{number}": one for number, one in enumerate(unused, 1)},
        {f"P{number}": one for number, one in enumerate(points, 1)},
        {one for risk in about.assessment.risks for one in risk.to_clarify
         if one in saved and not saved[one].clarified})


def without_lines(text: str) -> str:
    """The answer as the person reads it."""
    return _OWN.sub("", _LINE.sub("", text)).strip()


class _Fault(Exception):
    """Said to the model, in English."""


def read(text: str, found: Offer, said: list[str],
         decided: list[dict] = ()) -> tuple[list[dict], list[str]]:
    """(suggestions, what is wrong with the others).

    `said`: what the person wrote, the newest message first. `decided`: earlier suggestions of
    this conversation that were accepted or declined. They only come again if the person says so
    again.
    """
    known = [(one["kind"], one.get("results"), one.get("risk")) for one in decided]
    suggestions, faults = [], []
    for line in _LINE.findall(text):
        try:
            for one, current in _suggestions(line, found, said):
                same = (one["kind"], one.get("results"), one.get("risk"))
                if one not in suggestions and (current or same not in known):
                    suggestions.append(one)
        except _Fault as fault:
            faults.append(f"CHANGE {line.strip()[:80]}: {fault}")
    return suggestions[:MOST], faults


def _suggestions(line: str, found: Offer, said: list[str]) -> list[tuple[dict, bool]]:
    match = _PARTS.fullmatch(line.translate(_QUOTES).strip())
    kind = match and KINDS.get(match[1].replace(" ", "_"))
    if not kind:
        raise _Fault("it does not have the form of the examples")
    target, _, value = match[2].partition("=")
    message, reason = _own_words(match[3], said)
    names = list(dict.fromkeys(re.findall(r"\b[RUP]\d+\b", target)))
    allowed = {"use_again": found.unused, "discussed": found.points}.get(kind, found.results)
    unknown = [one for one in names if one not in allowed]
    if unknown or not names:
        raise _Fault(f"{', '.join(unknown) or 'nothing'} cannot be changed like this. Averages of "
                     "readings at home and findings can only be changed on their pages")
    current = message is said[0]
    base = {"kind": kind, "reason": reason[:LONGEST_REASON], "state": "open"}
    if kind == "discussed":
        return [(base | {"risk": allowed[one].key}, current) for one in names]
    rows = [allowed[one] for one in names]
    if kind == "clarified":
        rows = [one for one in rows if one.id in found.clarifiable]
        if not rows:
            raise _Fault("none of these results is open, so there is nothing to clarify. Say so, "
                         "without this line")
    more = {}
    if kind == "correct":
        if len(rows) != 1:
            raise _Fault("name exactly one result")
        more["value"] = _corrected(value, rows[0], message, found.about)
    return [(base | more | {
        "results": [one.id for one in rows],
        # What the person was talking about. If it is another value by now, nothing is offered.
        "was": [{"text": one.printed["value"], "unit": one.unit} for one in rows]}, current)]


def _own_words(quote: str, said: list[str]) -> tuple[str, str]:
    """(message, the words in it). The model must not put anything into the person's mouth."""
    words = unicodedata.normalize("NFC", quote).strip(" .,;:!?…\"'").split()
    if len("".join(words)) >= 3 and re.search(r"[^\W\d]", quote):
        pattern = re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, words)) + r"(?!\w)",
                             re.IGNORECASE)
        asked = False
        for message in said:
            plain = unicodedata.normalize("NFC", message).translate(_QUOTES)
            for match in pattern.finditer(plain):
                if not _is_question(plain, match.start(), match.end()):
                    return message, " ".join(match[0].split())
                asked = True
        if asked:
            raise _Fault("the person only asked a question there. Answer it, without this line")
    raise _Fault("the words in quotation marks are not in a message of the person. Copy them "
                 "exactly, or leave out the line if the person did not say it")


def _is_question(text: str, start: int, end: int) -> bool:
    stop = _END.search(text, end)
    if stop is None or "?" not in stop[0]:
        return False
    before = [one.end() for one in _END.finditer(text, 0, start)]
    return not _WISH.search(text[before[-1] if before else 0:stop.start()])


def _corrected(text: str, one, message: str, about: Facts) -> str:
    """The number that the person wrote, as they would type it in on the page."""
    by_hand = _Fault("this can only be corrected on the page of the value. Say so, without this "
                     "line")
    if one.kind != "number":
        raise by_hand
    match = re.fullmatch(r"\s*([-−–]?\d[\d.,]*)(.*)", text, re.DOTALL)
    values = numbers.in_text(match[1]) & numbers.in_text(message) if match else set()
    if not values:
        raise _Fault("the person did not write this number as the right one. Ask for it, without "
                     "this line")
    value = min(values)
    marker = about.knowledge.markers.get(one.marker_id)  # None: the app does not know this test
    for rest in (match[2], *numbers.after(message, value)):
        unit = re.match(r"\s*([^\s,;!?()]+)", rest)
        found = unit and reading.unit_of(unit[1].rstrip("."), about.knowledge, marker)
        if found and found != one.unit:
            raise by_hand
    shown = numbers.written(value, about.language)
    read_again = reading.value(shown, about.knowledge, one.unit)
    if len(values) > 1 or (read_again.kind, read_again.value) != ("number", value):
        raise by_hand  # "1.234" can mean two numbers
    if value == one.value and not one.sign:
        raise _Fault("this is the value that is saved already")
    return shown
