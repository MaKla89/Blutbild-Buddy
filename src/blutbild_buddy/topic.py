"""What a conversation is about, if a person began it at a risk or at the Holistic Analysis.

What the person read there is saved with the conversation, because their questions are about
these words, also after the text was written again. Everything else is looked up for every answer.
"""

import re
from dataclasses import dataclass

from sqlalchemy.orm import Session

from blutbild_buddy import assistant, holistic, records, texts
from blutbild_buddy.assess import Risk
from blutbild_buddy.texts import Facts

POINT = """

WHAT THIS CONVERSATION IS ABOUT
The person began it at one point that the rules of the app found. If they say "this" or "it", they \
mean this point. Answer about it first, but look at all facts: what else is known about the \
person may explain it, or make it more or less important.
"""
GONE = "The rules do not find this point any more, because something behind it has changed. Say so."
READ = """

WHAT THE PERSON READ ABOUT THIS POINT
The language model wrote this earlier. It is an explanation and no source. Where the facts above \
say something else, they count.
"""
ANALYSIS = """

WHAT THIS CONVERSATION IS ABOUT
The person began it at the holistic analysis, and asks about it. If they say "this" or "the first \
idea", they mean something in it. Here is all of it, as they read it. The language model wrote it \
earlier, so results may have changed since. Where the facts above say something else, they count. \
Its ideas are guesses and no facts. That they stand here makes none of them more likely.
""" + holistic.JUDGE
HEADS = {"meaning": "What it means", "consequences": "Why it matters",
         "symptoms": "What one might notice", "next_step": "What to do",
         "explanation": "How it fits together", "fits": "What fits",
         "against": "What speaks against it", "clarify": "What would clarify it"}
_NUMBERS = re.compile(r"\s?\[(\d+(?:, ?\d+)*)\]")


def begin(db: Session, about: Facts, kind: str, key: str) -> dict | None:
    """To be saved with the conversation. `None`: there is no such risk or analysis."""
    saved = texts.saved(db, about.person.id, about.language).get((kind, key))
    if kind == "holistic":
        return {"kind": kind, "key": key, "read": saved.content} if saved else None
    risk = _risk(about, key)
    return risk and {"kind": kind, "key": key, "point": about.risk_line(risk),
                     "read": saved.content if saved else {}}


def _risk(about: Facts, key: str) -> Risk | None:
    found = about.assessment
    return next((one for one in (*found.risks, *found.settled) if one.key == key), None)


@dataclass
class Topic:
    """For one answer."""

    about: Facts
    saved: dict
    risk: Risk | None = None  # `None` as well if the rules do not find it any more
    discussed: dict | None = None

    @classmethod
    def load(cls, db: Session, about: Facts, saved: dict) -> "Topic":
        risk = _risk(about, saved["key"]) if saved["kind"] == "risk" else None
        return cls(about, saved, risk, risk and records.discussed(
            db, about.person, [risk], about.results).get(risk.key))

    @property
    def markers(self) -> list[str]:
        """Older results of these matter more than those of others."""
        return self.risk.markers if self.risk else []

    def facts(self, refs: dict[str, str]) -> str:
        """What fixed rules and people say about it. `refs`: what the model was told about."""
        if self.saved["kind"] != "risk":
            return ""
        about, risk = self.about, self.risk
        if risk is None:
            return POINT + GONE
        lines = [f"The point: {about.risk_line(risk)}"]
        names = {one: name for name, one in refs.items()}
        wanted = [*risk.results, *([f"{assistant.FINDING}{risk.finding}"] if risk.finding else [])]
        behind = [f"[{names[one]}]" for one in wanted if one in names]
        if behind:
            lines.append(f"Behind it: {', '.join(behind)}")
        if risk in about.assessment.settled:
            lines.append("A doctor has clarified it, so nothing is open for these results.")
        if self.discussed:
            note = self.discussed["note"]
            lines.append("The person has discussed it with a doctor on "
                         f"{about.day(self.discussed['date'])}" + (f': "{note}"' if note else "."))
        if risk.markers:
            lines += about.background(risk.markers)
        return POINT + "\n".join(lines)

    def read(self, refs: dict[str, str]) -> str:
        """What the language model wrote about it. No facts, so its numbers may not be used."""
        content = self.saved["read"]
        if self.saved["kind"] == "risk":
            lines = [f"{HEADS[one]}: {content[one]}" for one in texts.RISK_PARTS
                     if content.get(one)]
            if self.risk is None:
                lines.insert(0, f"The point, at that time: {self.saved['point']}")
            return READ + "\n".join(lines) if lines else ""
        names = {one: name for name, one in refs.items()}
        behind = content["behind"]

        def known(match) -> str:
            """[1], the first result behind the analysis, has another name for the assistant."""
            found = [names[behind[int(one) - 1]] for one in match[1].split(",")
                     if 0 < int(one) <= len(behind) and behind[int(one) - 1] in names]
            return f" [{', '.join(found)}]" if found else ""

        lines = [f"The big picture: {content['summary']}"]
        for number, one in enumerate(content["connections"], 1):
            lines += ["", f"Idea {number}: {one['title']} ({holistic.SAID[one['certainty']]})",
                      *(f"- {HEADS[part]}: {one[part]}"
                        for part in ("explanation", "fits", "against", "clarify"))]
        if not content["connections"]:
            lines += ["", "It found no connections."]
        if content["missing"]:
            lines += ["", f"What is missing for a clearer picture: {content['missing']}"]
        return ANALYSIS + _NUMBERS.sub(known, "\n".join(lines))
