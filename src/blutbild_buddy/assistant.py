"""Answers questions about the results of one person.

The answer names the results behind it. Fixed rules check both the numbers and
these references before anybody sees the answer.
"""

import re

from blutbild_buddy import llm, numbers, texts
from blutbild_buddy.texts import AREA, COMMON, LANGUAGE, REASON, URGENCY, Facts

SYSTEM = COMMON + """
You answer questions about the laboratory results of one person. The facts below hold their \
results, each with a reference such as [R3].
- Put the reference behind every statement that is based on a result, for example "slightly raised \
[R3]". Use only references from the facts.
- If the facts do not answer the question, say so, and say which result would be missing.
- For questions that have nothing to do with health or these results, say that you cannot help.
- Suggest talking to a doctor when a result is notable or the question is about treatment. For \
sudden or strong symptoms, say that they should call a doctor or the emergency number now.
- Answer in the language of the question. Keep it short: 2 to 8 sentences.

FACTS
"""
MOST_RESULTS = 250
MESSAGES_BEFORE = 8
_REFERENCES = re.compile(r"\[\s*(R\d+(?:\s*[,;/]\s*R\d+)*)\s*\]")


def facts(about: Facts, areas: list[str], most: int = MOST_RESULTS) -> tuple[str, dict[str, str]]:
    """(text, results by reference). Only the chosen areas; none means all."""
    lines, refs = [*about.profile(), "Areas:"], {}
    chosen = [one for one in about.assessment.areas if not areas or one.id in areas]
    for one in chosen:
        if one.reason != "nothing":
            lines.append(f"- {about.name(about.knowledge.areas[one.id])}: {AREA[one.status]}")
    ids = {one.id for one in chosen}
    risks = [one for one in about.assessment.risks if one.area in ids]
    if risks:
        lines += ["", "Points found by the rules:"]
        lines += [f"- {', '.join(about.marker_name(name) for name in one.markers)}: "
                  f"{REASON[one.reason]} Urgency: {URGENCY[one.urgency]}." for one in risks[:20]]
    markers = [one for one in about.by_marker if about.knowledge.markers[one].area in ids]
    # Few values per marker are better than some markers without any.
    each = max(1, min(12, most // max(1, len(markers))))
    lines += ["", "Results, oldest first:"]
    for marker_id in markers:
        line = about.by_marker[marker_id]
        left = len(line) - each
        lines.append(f"{about.marker_name(marker_id)}:" + (
            f" ({left} older results are not shown)" if left > 0 else ""))
        for one in line[-each:]:
            name = f"R{len(refs) + 1}"
            refs[name] = one.id
            lines.append(f"- [{name}] {about.line(one)}")
    lines += about.pressure([*markers, *(name for one in risks for name in one.markers)])
    findings = [one for one in about.findings if one.area in ids]
    if findings:
        lines += ["", "Written findings:", *(about.finding(one) for one in findings)]
    return "\n".join(lines), refs


def answer(client: llm.Client, about: Facts, areas: list[str], history: list[tuple[str, str]],
           question: str) -> tuple[str, list[str]]:
    """(text, results behind it). In the text, [1] means the first result."""
    known, refs = facts(about, areas)
    if client.context:
        # Half of the room is for the answer. Newer results are worth more than older ones.
        said = [{"content": SYSTEM + question}, *({"content": text}
                                                  for _role, text in history[-MESSAGES_BEFORE:])]
        for most in (120, 60, 0):
            if llm.tokens([*said, {"content": known}]) <= client.context // 2:
                break
            known, refs = facts(about, areas, most)
    system = SYSTEM.replace("{language}", LANGUAGE[about.language]) + known
    before = [{"role": role, "content": re.sub(r"\s?\[\d+(?:, ?\d+)*\]", "", text)}
              for role, text in history[-MESSAGES_BEFORE:]]
    # The person may mention numbers themselves.
    given = "\n".join([known, question, *(text for _role, text in history)])
    asked = question
    for _attempt in range(2):
        text = texts.plain(client.write(system, asked, history=before))
        strange = numbers.strange(_REFERENCES.sub(" ", text), given, about.names())
        unknown = [name for group in _REFERENCES.findall(text)
                   for name in re.findall(r"R\d+", group) if name not in refs]
        if not strange and not unknown:
            return _numbered(text, refs)
        before = [*before, {"role": "user", "content": asked},
                  {"role": "assistant", "content": text}]
        asked = ("These are not in the facts: " + ", ".join([*strange, *unknown][:10])
                 + ". Write the whole answer again without them.")
    raise texts.NumbersWrong


def _numbered(text: str, refs: dict[str, str]) -> tuple[str, list[str]]:
    sources: list[str] = []

    def replace(match) -> str:
        shown = []
        for name in re.findall(r"R\d+", match[1]):
            if refs[name] not in sources:
                sources.append(refs[name])
            shown.append(str(sources.index(refs[name]) + 1))
        return f"[{', '.join(dict.fromkeys(shown))}]"

    return _REFERENCES.sub(replace, text), sources
