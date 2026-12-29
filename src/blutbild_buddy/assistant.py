"""Answers questions about the results of one person.

The answer names the results behind it. Fixed rules check both the numbers and
these references before anybody sees the answer. The app does the maths: the model
only names a formula.
"""

import re
from typing import TYPE_CHECKING

from blutbild_buddy import calculate, llm, numbers, records, suggest, texts
from blutbild_buddy.assess import in_unit
from blutbild_buddy.texts import AREA, BASE, LANGUAGE, Facts

if TYPE_CHECKING:
    from blutbild_buddy.topic import Topic

# For everything that may look for connections, see also holistic.py.
THINKING = """\
How you think:
- Use all of your medical knowledge: how the body works, which results typically change together, \
how illnesses, medication, food, sport and age act on them, and what doctors look at next.
- Look for the pattern behind the single values, also if nobody asked for it. Take the results \
from all areas, their trends, the written findings, and everything about the person together: \
age, sex, height, weight, BMI, and the notes with illnesses, medication and background. Findings \
and notes often say what no value shows. Several small changes, or a trend within the range, can \
mean more together than each one alone. Think of rarer causes too, not only of the obvious ones.
- Take a position. Say first what you think is most likely, and why. Say how sure you are: likely, \
possible, or unlikely but worth ruling out. Say openly what speaks against it. Never sound surer \
than the facts allow, and if they show no pattern, say so instead of making one up.
"""
WRITING = """\
How you write:
- Put the reference behind every statement that is based on a result or a written finding, for \
example "slightly raised [R3]" or "the cyst [F1]". Use only references from the facts.
- Copy the numbers of the person exactly as they are given.
- Put a number from your general medical knowledge, such as a usual limit, in braces with its \
unit: "iron stores count as low {below 30 µg/l}". The app marks it as general knowledge. Only use \
numbers that are well established. Never put a value of the person, a dose, or the probability of \
an illness in braces.
"""
SYSTEM = BASE + """
You are a well-read, curious partner for thinking about health, and answer questions about the \
results of one person. The facts below hold what is known about them, their results, each with a \
reference such as [R3], and what doctors wrote, such as [F1].

""" + THINKING + """\
- For questions about causes or connections, name up to 4 possible explanations, the most likely \
first. Say for each one what fits, what does not fit or is missing, and which test or question \
would clarify it. Call them ideas.
- Answer the question itself. Do not hide behind general warnings, and do not refuse because \
something is missing: say what the facts show, and then what else would help.
- Mention a doctor once, where it helps, with a concrete question or test to ask for. For sudden \
or strong symptoms, say first that they should call a doctor or the emergency number now.
- For questions that have nothing to do with health or these results, say that you cannot help.

""" + WRITING + """\
- If a calculation helps, do not do it yourself. Answer only with one line for each calculation, \
and nothing else. The app sends you the results, and then you write the answer. For example:
CALC HOMA-IR = [R4] * [R7] / 405
Use the references for all values of the person, also [AGE] in years, [HEIGHT] in cm and [WEIGHT] \
in kg. Write numbers only for the fixed parts of the formula, with a decimal point and without \
units. You can use + - * / ^ ( ) sqrt ln log10 exp min(a, b) max(a, b). Check that the units fit \
the formula, and convert them in it if not.
- Answer in the language of the question. Write 2 to 8 sentences for a simple question, and up to \
20 in short paragraphs if you explain connections.

FACTS
"""
FINDING = "finding:"  # before its id, to tell it from a result
MOST_RESULTS = 600
LESS_RESULTS = (250, 120, 60, 0)  # one after the other, until they fit. 0: one for each marker
KEPT = 6  # results of each marker that a conversation is about, however little room there is
ASSUMED_CONTEXT = 32768  # if nobody knows it. As much as the settings recommend
MESSAGES_BEFORE = 8
MOST_CALCULATIONS = 8  # in one answer of the model
TEMPERATURE = 0.4  # more ideas than for the other texts. Every answer is checked all the same
ROUNDS = 2  # of calculations. The second one is for a mistake in the first
CALCULATED = {"de": "Von der App berechnet", "en": "Calculated by the app"}
UNITS = ("1.73 m²", "1.73m²", "1,73 m²", "1,73m²")  # contain a number that is no value
_REFERENCES = re.compile(r"\[\s*([RF]\d+(?:\s*[,;/]\s*[RF]\d+)*)\s*\]")
_GENERAL = re.compile(r"\{([^{}\n]{1,80})\}")  # numbers from the knowledge of the model


def facts(about: Facts, areas: list[str], most: int = MOST_RESULTS,
          keep: list[str] = ()) -> tuple[str, dict[str, str]]:
    """(text, results and findings by reference). Only the chosen areas; none means all.

    `keep`: markers that the question is about. They get at least a few results.
    """
    lines, refs = [*about.profile(), "Areas:"], {}
    chosen = [one for one in about.assessment.areas if not areas or one.id in areas]
    for one in chosen:
        if one.reason != "nothing":
            lines.append(f"- {about.name(about.knowledge.areas[one.id])}: {AREA[one.status]}")
    ids = {one.id for one in chosen}
    risks = [one for one in about.assessment.risks if one.area in ids]
    if risks:
        lines += ["", "Points found by the rules:"]
        lines += [f"- {about.risk_line(one)}" for one in risks[:20]]
    markers = [one for one in about.by_marker if about.knowledge.markers[one].area in ids]
    # Few values per marker are better than some markers without any.
    each = max(1, min(12, most // max(1, len(markers))))
    lines += ["", "Results, oldest first:"]
    for marker_id in markers:
        line = about.by_marker[marker_id]
        shown = max(each, KEPT) if marker_id in keep else each
        left = len(line) - shown
        lines.append(f"{about.marker_name(marker_id)}:" + (
            f" ({left} older results are not shown)" if left > 0 else ""))
        for one in line[-shown:]:
            name = f"R{len(refs) + 1}"
            refs[name] = one.id
            lines.append(f"- [{name}] {about.line(one)}")
    lines += _common(about, refs)
    lines += about.pressure([*markers, *(name for one in risks for name in one.markers)])
    findings = [one for one in about.findings if one.area in ids]
    if findings:
        lines += ["", "Written findings, from doctors and laboratories:"]
        for number, one in enumerate(findings, 1):
            refs[f"F{number}"] = f"{FINDING}{one.id}"
            lines.append(f"- [F{number}] {about.finding(one).removeprefix('- ')}")
    return "\n".join(lines), refs


def _common(about: Facts, refs: dict[str, str]) -> list[str]:
    """Common values of the newest sample that has everything for them."""
    lines, results = [], {one.id: one for one in about.results}
    by_day: dict = {}
    for name, result_id in refs.items():
        one = results[result_id]
        if one.kind == "number" and not one.sign:
            # The last sample of a day counts, like for the status.
            by_day.setdefault(one.date, {})[one.marker_id] = (name, one)
    for label, marker_id, formula, units, unit in calculate.COMMON:
        day = max((day for day, found in by_day.items() if units.keys() <= found.keys()),
                  default=None)
        if day is None or marker_id in by_day[day]:
            continue  # the laboratory calculated it itself
        found, values = by_day[day], {}
        if len({found[one][1].time for one in units}) > 1:
            continue  # not from one sample
        for one in units:
            name, result = found[one]
            number = in_unit(about.knowledge, about.knowledge.markers[one], result.value,
                             result.unit, units[one])
            if number is not None:
                values[name] = calculate.Value(number, "")
        age = records.profile(about.person).age(day)
        if age is not None and age >= 18:
            values["AGE"] = calculate.Value(int(age), "")
        named = formula.format(**{one: f"[{found[one][0]}]" for one in units})
        try:
            result = calculate.run(calculate.Request("", named), values)
        except calculate.Impossible:
            continue
        behind = ", ".join(f"[{found[one][0]}]" for one in units)
        lines.append(f"- {label}, {about.day(day)}: {result.shown(about.language)}"
                     f"{unit and f' {unit}'} (from {behind})")
    if not lines:
        return []
    return ["", "Calculated by the app from these results, without a range:", *lines]


def _values(about: Facts, refs: dict[str, str]) -> dict[str, calculate.Value]:
    """What a formula may use. "<0.5" and results in words are no numbers to calculate with."""
    results = {one.id: one for one in about.results}
    found = {name: calculate.Value(results[one].value, about.value(results[one]),
                                   results[one].date)
             for name, one in refs.items()
             if one in results and results[one].kind == "number" and not results[one].sign}
    person = about.person
    age = records.profile(person).age(about.today)
    for name, number, unit in (("AGE", None if age is None else int(age), ""),
                               ("HEIGHT", person.height_cm, " cm"),
                               ("WEIGHT", person.weight_kg, " kg")):
        if number:
            found[name] = calculate.Value(
                number, numbers.written(number, about.language) + unit)
    return found


def fitting(client: llm.Client, about: Facts, areas: list[str],
            said: list[str], keep: list[str] = ()) -> tuple[str, dict[str, str]]:
    """As many facts as there is room for, beside everything else that is `said`."""
    known, refs = facts(about, areas)
    # Half of the room is for the answer. Newer results are worth more than older ones.
    room = (client.context or ASSUMED_CONTEXT) // 2 - llm.tokens([{"content": one} for one in said])
    for most in LESS_RESULTS:
        if llm.tokens([{"content": known}]) <= room:
            break
        known, refs = facts(about, areas, most, keep)
    return known, refs


def wrong_in(text: str, given: str, refs: dict[str, str], names: list[str]) -> list[str]:
    """Numbers and references that the model may not use."""
    strange = numbers.strange(_REFERENCES.sub(" ", _GENERAL.sub(" ", text)), given,
                              [*names, *UNITS])
    return [*_misused(text), *strange, *(one for one in named_in(text) if one not in refs)]


def named_in(text: str) -> list[str]:
    return [name for group in _REFERENCES.findall(text)
            for name in re.findall(r"[RF]\d+", group)]


def answer(client: llm.Client, about: Facts, areas: list[str], history: list[tuple[str, str]],
           question: str, may_edit: bool = False, decided: list[dict] = (),
           ideas: str = "", topic: "Topic | None" = None) -> tuple[str, list[str], list[dict]]:
    """(text, results and findings behind it, suggested changes).

    In the text, [1] means the first of the results. `decided`: see suggest.read.
    `ideas`: see holistic.for_chat. They are no facts, so their numbers may not be used.
    `topic`: where the person began the conversation.
    """
    extra = suggest.offer(about, areas, {}).text() if may_edit else suggest.ONLY_LOOKING
    keep = topic.markers if topic else []
    all_refs = facts(about, areas)[1] if topic else {}
    more = topic.facts(all_refs) + topic.read(all_refs) if topic else ""
    known, refs = fitting(client, about, areas, [
        SYSTEM + extra + more + ideas + question,
        *(text for _role, text in history[-MESSAGES_BEFORE:])], keep)
    if topic:
        known += topic.facts(refs)
        ideas = topic.read(refs) + ideas
    offer = suggest.offer(about, areas, refs) if may_edit else None
    known += offer.text() if offer else extra
    system = SYSTEM.replace("{language}", LANGUAGE[about.language]) + known + ideas
    before = _turns(history[-MESSAGES_BEFORE:])
    # The person may mention numbers themselves.
    given = "\n".join([known, question, *(text if role == "user" else _about_person(text)
                                          for role, text in history)])
    own = numbers.in_text("\n".join([question, *(text for role, text in history
                                                 if role == "user")]))
    said = [question, *(text for role, text in reversed(history[-MESSAGES_BEFORE:])
                        if role == "user")]
    values, names = _values(about, refs), about.names()
    kept = None  # a good answer with a suggestion that the app could not use
    done: dict[calculate.Request, calculate.Result | None] = {}
    asked, rounds, wrong = question, 0, 0
    if before and before[-1]["role"] == "user":  # that question got no answer
        asked = f"{before.pop()['content']}\n\n{question}"
    while True:
        written = client.write(system, asked, history=before, temperature=TEMPERATURE,
                               long=True)
        wanted = [one for one in calculate.requests(written) if one not in done]
        before = [*before, {"role": "user", "content": asked},
                  {"role": "assistant", "content": written}]
        if wanted and rounds < ROUNDS:
            rounds += 1
            asked = _calculated(wanted[:MOST_CALCULATIONS], values, own, about.language, done)
            continue
        changes, faults = suggest.read(written, offer, said, decided) if offer else ([], [])
        text = texts.plain(suggest.without_lines(calculate.without_requests(written)))
        if changes and not text:
            text = suggest.READY[about.language]
        results = [one for one in done.values() if one]
        strange = wrong_in(text, "\n".join([given, *(one.ways() for one in results)]), refs, names)
        if text and not strange:
            shown = numbers.in_text(text)
            used = [calculate.written(one, values, about.language) for one in results
                    if numbers.in_text(one.ways()) & shown]
            sources: list[str] = []
            shown = numbered("\n".join([text, *(f"{CALCULATED[about.language]}: {one}"
                                                for one in used)]), refs, sources)
            if not faults:
                return shown, sources, changes
            kept = shown, sources, [*changes, suggest.UNCLEAR]
        wrong += 1
        if wrong == 2:
            if kept:
                return kept
            raise texts.NumbersWrong
        if text and not strange:
            asked = "\n".join([
                "The app cannot use these lines:", *(f"- {one}" for one in faults),
                "Write the whole answer again, with correct CHANGE lines or without them."])
            continue
        asked = ("These are not in the facts: " + ", ".join(strange[:10]) + ". "
                 if strange else "This is no answer yet. ")
        if strange and rounds < ROUNDS:
            asked += ("If you calculated one of them, answer only with its CALC line, and the app "
                      "does it. Otherwise write the whole answer again without them. ")
        else:
            asked += "Write the whole answer again without them and without CALC lines. "
        asked += ("Only a well-known number of general medicine, such as a usual limit, may stay, "
                  "in braces: {below 30 µg/l}. A value of the person or a dose never may.")


def _turns(history: list[tuple[str, str]]) -> list[dict]:
    """Questions and answers in turn, beginning with a question. Some models refuse all else."""
    turns: list[dict] = []
    for role, text in history:
        text = without_sources(text)
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += f"\n\n{text}"
        elif turns or role == "user":
            turns.append({"role": role, "content": text})
    return turns


def _misused(text: str) -> list[str]:
    """What stands in braces but is no general knowledge: a dose, or a result of the person."""
    return [match[1] for match in _GENERAL.finditer(text)
            if _REFERENCES.search(match[1])
            or numbers.dose_in(match[1] + text[match.end():match.end() + 30], len(match[1]))]


def without_sources(text: str) -> str:
    """[1] only means something below its own text."""
    return re.sub(r"\s?\[\d+(?:, ?\d+)*\]", "", text)


def without_general(text: str) -> str:
    return re.sub(r"\s+([.,;:)])", r"\1", " ".join(_GENERAL.sub(" ", text).split()))


def without_marks(text: str) -> str:
    """For a heading: no references and no braces."""
    return " ".join(re.sub(r"[{}]", "", _REFERENCES.sub("", text)).split())


def _about_person(text: str) -> str:
    """An earlier answer without its general numbers, which are no facts about the person."""
    lines = _GENERAL.sub(" ", text).splitlines()
    return "\n".join(line.rsplit("=", 1)[-1] if line.startswith((*CALCULATED.values(),)) else line
                     for line in lines)


def _calculated(wanted: list[calculate.Request], values: dict[str, calculate.Value],
                own: set[float], language: str, done: dict) -> str:
    """Works out the formulas and says to the model what came out."""
    lines, days = [], set()
    for one in wanted:
        try:
            done[one] = calculate.run(one, values, own)
        except calculate.Impossible as error:
            done[one] = None
            lines.append(f"- {one.label or one.formula}: not possible, because {error}.")
            continue
        lines.append(f"- {calculate.written(done[one], values, language)}")
        found = {values[name].day for name in calculate.names(one.formula)} - {None}
        if len(found) > 1:
            days |= found
    if days:
        lines.append("Some of these values are from different days. Say so in the answer.")
    return "\n".join(["The app calculated:", *lines, "",
                      "If a unit does not fit the formula, send a corrected CALC line. Otherwise "
                      "write the whole answer to the question now, with the references and without "
                      "CALC lines. The person sees the formulas below it, so do not repeat them."])


def numbered(text: str, refs: dict[str, str], sources: list[str]) -> str:
    """[R3] becomes [1], the first of the sources. New ones are added to them."""
    def replace(match) -> str:
        shown = []
        for name in re.findall(r"[RF]\d+", match[1]):
            if refs[name] not in sources:
                sources.append(refs[name])
            shown.append(str(sources.index(refs[name]) + 1))
        return f"[{', '.join(dict.fromkeys(shown))}]"

    return _REFERENCES.sub(replace, text)
