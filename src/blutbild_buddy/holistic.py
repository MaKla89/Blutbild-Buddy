"""The holistic analysis: what everything that is known about one person could mean together.

The language model looks for connections between all results, findings and the profile. They are
ideas for the talk with a doctor. Fixed rules check every number and reference, and decide no
status and no urgency from it.
"""

import json

from blutbild_buddy import assistant, llm, texts
from blutbild_buddy.texts import BASE, LANGUAGE, Facts

SYSTEM = BASE + """
You look at everything that is known about one person and search for what lies behind it. The \
facts below hold what is known about them, their results, each with a reference such as [R3], and \
what doctors wrote, such as [F1].

""" + assistant.THINKING + assistant.WRITING + """\
- Do not calculate. Use the values that the app calculated.

FACTS
"""
QUESTION = """\
Write the holistic analysis of this person. Go through all facts first: which of them could have \
the same cause, or influence each other? The rules of the app already list single results outside \
their range. So do not list them again, but say what they mean together.
- "summary": the big picture in 3 to 6 sentences. Begin with what matters most. Say also what \
looks good.
- "connections": up to 5 possible explanations that connect at least two facts, the most likely \
first. Include a rarer or often overlooked one if the facts point to it. An empty list if nothing \
fits together: that is a good answer too. For each one:
  - "title": what it could be, in 2 to 8 words, without references and numbers
  - "certainty": "likely" if several facts fit well and little speaks against it, "possible", or \
"rule_out" if it is unlikely but worth ruling out
  - "explanation": how it connects the facts, in everyday words (2 to 4 sentences)
  - "fits": the facts that point to it, each with its reference (1 to 3 sentences)
  - "against": what does not fit, or which harmless explanation there is (1 to 2 sentences)
  - "clarify": which test, or question to the doctor, would show whether it is true (1 to 2 \
sentences)
- "missing": which results or information about the person would help most to see more (1 to 3 \
sentences).
Answer with JSON only."""
PARTS = ("title", "certainty", "explanation", "fits", "against", "clarify")
SAID = {"likely": "likely", "possible": "possible",
        "rule_out": "unlikely, but worth ruling out"}
CERTAINTY = tuple(SAID)
MOST = 5
JUDGE = """\
- If one of them comes up, judge it anew from the facts above. Say so if you see it differently.
- Never give them as a reason or a source. Only the facts have references.
"""
FOR_CHAT = """

IDEAS FROM THE HOLISTIC ANALYSIS
The language model wrote these ideas earlier, from the same facts. They are guesses and no facts. \
That they stand here makes none of them more likely. The person can read them in the app and may \
ask about them.
""" + JUDGE + """\
- Bring one up yourself only if it helps with the question, and call it an idea.
"""
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "summary": {"type": "string"},
        "connections": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {one: {"type": "string"} for one in PARTS}
            | {"certainty": {"type": "string", "enum": list(CERTAINTY)}},
            "required": list(PARTS)}},
        "missing": {"type": "string"}},
    "required": ["summary", "connections", "missing"],
}


def write(client: llm.Client, about: Facts, check=None) -> dict:
    """The checked analysis. In its texts, [1] means the first of the results `behind` it."""
    known, refs = assistant.fitting(client, about, [], [SYSTEM, QUESTION])
    system = SYSTEM.replace("{language}", LANGUAGE[about.language]) + known
    names, history, question = about.names(), [], QUESTION
    kept: dict | None = None  # what is left without the ideas with a mistake
    for _attempt in range(2):
        if check:
            check()
        try:
            answer = client.write(system, question, SCHEMA, history,
                                  temperature=assistant.TEMPERATURE, long=True)
        except llm.Unreachable:
            raise  # it is written later, from the beginning
        except llm.ModelError:
            if kept is None:
                raise
            break
        try:
            content = _content(answer)
        except llm.ModelError as error:
            failed: Exception = error
            continue
        wrong = [assistant.wrong_in(f"{content['summary']}\n{content['missing']}", known, refs,
                                    names),
                 *(_wrong_connection(one, known, refs, names) for one in content["connections"])]
        if not any(wrong):
            kept = content
            break
        failed = texts.NumbersWrong()
        # One idea with a mistake does not spoil the others, but it is never shown.
        good = [one for one, bad in zip(content["connections"], wrong[1:], strict=True) if not bad]
        if good and not wrong[0] and (not kept or len(good) >= len(kept["connections"])):
            kept = content | {"connections": good}
        history = [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
        question = ("These are not in the facts, or have no reference: "
                    f"{', '.join([one for part in wrong for one in part][:12])}. Write the whole "
                    "analysis again without them. Every connection needs references to at least "
                    "two facts, or to one and something from the profile. Only a well-known "
                    "number of general medicine may stay, in braces: {below 30 µg/l}. Answer "
                    "with JSON only.")
    if kept is None:
        raise failed
    behind: list[str] = []

    def done(text: str) -> str:
        return assistant.numbered(text, refs, behind)

    return {"summary": done(kept["summary"]),
            "connections": [{name: done(text) for name, text in one.items()}
                            for one in kept["connections"]],
            "missing": done(kept["missing"]), "behind": behind}


def for_chat(content: dict) -> str:
    """The ideas in short, for the assistant. Without references, which it would count differently,
    and without general numbers, which are no facts about the person."""
    def short(text: str) -> str:
        return assistant.without_sources(assistant.without_general(text))

    lines = [f"- {one['title']} ({SAID[one['certainty']]}): {short(one['explanation'])} "
             f"What would clarify it: {short(one['clarify'])}" for one in content["connections"]]
    return FOR_CHAT + "\n".join(lines) if lines else ""


def _wrong_connection(one: dict, known: str, refs: dict[str, str], names: list[str]) -> list[str]:
    wrong = assistant.wrong_in("\n".join(one.values()), known, refs, names)
    if not assistant.named_in(f"{one['explanation']} {one['fits']}"):
        wrong.append(json.dumps(one["title"], ensure_ascii=False))
    return wrong


def _content(answer: str) -> dict:
    found = llm.find_json(answer)
    if not isinstance(found, dict) or not isinstance(found.get("connections"), list):
        raise llm.ModelError("answer_invalid")
    summary, missing = found.get("summary"), found.get("missing", "")
    if not isinstance(summary, str) or not summary.strip() or not isinstance(missing, str):
        raise llm.ModelError("answer_invalid")
    connections = []
    for one in found["connections"][:MOST]:
        if not isinstance(one, dict) or not all(
                isinstance(one.get(part), str) and one[part].strip() for part in PARTS):
            raise llm.ModelError("answer_invalid")
        kept = {part: texts.plain(one[part]) for part in PARTS}
        kept["title"] = assistant.without_marks(kept["title"])[:120]
        if kept["certainty"] not in CERTAINTY:
            kept["certainty"] = "possible"
        connections.append(kept)
    return {"summary": texts.plain(summary), "connections": connections,
            "missing": texts.plain(missing)}
