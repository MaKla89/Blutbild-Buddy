"""Medication: what a person takes or took, in which dose, since when, and why it changed.

One medication is a course of steps. Each step counts from its day until the next one, and a step
with the amount 0 is the end of it. Only people enter it. It explains results to the language
model and to doctors, and never changes a status, an urgency or a warning.
"""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select

from blutbild_buddy import numbers

# How exactly a person knows the day. The app never makes up a more exact one.
PRECISIONS = ("day", "month", "year")
UNITS = {
    "mg": ("mg", "mg", "mg", "mg"), "g": ("g", "g", "g", "g"), "µg": ("µg", "µg", "µg", "µg"),
    "µg/h": ("µg/h", "µg/h", "µg/h", "µg/h"), "ml": ("ml", "ml", "ml", "ml"),
    "mmol": ("mmol", "mmol", "mmol", "mmol"), "IU": ("IU", "IU", "IE", "IE"),
    "unit": ("unit", "units", "Einheit", "Einheiten"),
    "tablet": ("tablet", "tablets", "Tablette", "Tabletten"),
    "capsule": ("capsule", "capsules", "Kapsel", "Kapseln"),
    "drop": ("drop", "drops", "Tropfen", "Tropfen"), "puff": ("puff", "puffs", "Hub", "Hübe"),
    "sachet": ("sachet", "sachets", "Beutel", "Beutel"),
    "patch": ("patch", "patches", "Pflaster", "Pflaster"),
    "application": ("application", "applications", "Anwendung", "Anwendungen"),
}
FREQUENCIES = {
    "daily": ("once a day", "einmal täglich"), "twice": ("twice a day", "zweimal täglich"),
    "three_times": ("three times a day", "dreimal täglich"),
    "four_times": ("four times a day", "viermal täglich"),
    "alternate": ("every other day", "jeden zweiten Tag"), "weekly": ("once a week", "wöchentlich"),
    "two_weeks": ("every two weeks", "alle zwei Wochen"), "monthly": ("once a month", "monatlich"),
    "quarterly": ("every three months", "alle drei Monate"),
    "half_yearly": ("every six months", "alle sechs Monate"),
    "needed": ("only when needed", "nur bei Bedarf"),
}
MONTHS = {
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December"),
    "de": ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
           "Oktober", "November", "Dezember"),
}
HEAD = ("Medication, as the person entered it. Each dose counts until the next line. If the notes "
        "say something else about medication, this list counts:")


@dataclass(frozen=True)
class Step:
    """From `day` on. The amount 0: it is not taken any more. None: nobody knows the amount."""

    id: int
    day: date  # the first one that is possible, if only the month or the year is known
    precision: str
    amount: float | None
    unit: str | None
    frequency: str | None
    reason: str = ""

    @property
    def stopped(self) -> bool:
        return self.amount == 0

    @property
    def until(self) -> date:
        """The last day on which it can have been."""
        return last_day(self.day, self.precision)


@dataclass(frozen=True)
class Medication:
    id: str
    name: str
    substance: str
    steps: tuple[Step, ...]  # oldest first, at least one

    @property
    def taken(self) -> bool:
        return not self.steps[-1].stopped


def first_day(day: date, precision: str) -> date:
    return {"day": day, "month": day.replace(day=1), "year": day.replace(month=1, day=1)}[precision]


def last_day(day: date, precision: str) -> date:
    if precision == "day":
        return day
    month = 12 if precision == "year" else day.month
    return date(day.year, month, monthrange(day.year, month)[1])


def load(db, person) -> list[Medication]:
    """What is taken now comes first, each part by name."""
    from blutbild_buddy.models import Medication as Row
    from blutbild_buddy.models import MedicationStep as StepRow

    steps: dict[str, list[Step]] = {}
    for one in db.scalars(select(StepRow).join(Row, Row.id == StepRow.medication_id)
                          .where(Row.person_id == person.id).order_by(StepRow.day, StepRow.id)):
        steps.setdefault(one.medication_id, []).append(Step(
            one.id, one.day, one.precision, one.amount, one.unit, one.frequency, one.reason))
    found = [Medication(one.id, one.name, one.substance, tuple(steps[one.id]))
             for one in db.scalars(select(Row).where(Row.person_id == person.id))
             if one.id in steps]
    return sorted(found, key=lambda one: (not one.taken, one.name.casefold(), one.id))


def fault(steps: list[Step]) -> str | None:
    """Why these steps make no course, as the code of a problem."""
    steps = sorted(steps, key=lambda one: one.day)
    if any(one.day == following.day for one, following in zip(steps, steps[1:], strict=False)):
        return "medication_same_day"
    taken = False
    for one in steps:
        if one.stopped and not taken:
            return "medication_not_taken"
        taken = not one.stopped
    return None


def unit_name(unit: str, amount: float, language: str) -> str:
    names = UNITS[unit][2 * (language == "de"):][:2]
    return names[0] if amount == 1 else names[1]


def frequency_name(frequency: str, language: str) -> str:
    return FREQUENCIES[frequency][language == "de"]


def when(one: Step, language: str) -> str:
    """As exactly as it is known. A month is written out, because "03.2024" looks like a value."""
    if one.precision == "day":
        return numbers.written_day(one.day, language)
    if one.precision == "month":
        return f"{MONTHS[language][one.day.month - 1]} {one.day.year}"
    return str(one.day.year)


def dose(one: Step, language: str) -> str:
    """For the language model: the amount as the person reads it, everything else in English."""
    if one.stopped:
        return "stopped"
    amount = "dose not known" if one.amount is None else (
        f"{numbers.written(one.amount, language)} {unit_name(one.unit, one.amount, language)}")
    return f"{amount}, {frequency_name(one.frequency, 'en')}" if one.frequency else amount


def told(medications: list[Medication], language: str) -> list[str]:
    """For the language model. Only days, never "for 3 months": that would change overnight."""
    lines = [HEAD] if medications else []
    for one in medications:
        about = f" (active ingredient: {one.substance})" if one.substance else ""
        lines.append(f"- {one.name}{about}, {'taken now' if one.taken else 'not taken any more'}:")
        lines += [f"  - from {when(step, language)}: {dose(step, language)}" + (
            f'. Reason: "{step.reason}"' if step.reason else "") for step in one.steps]
    return lines


def changes(medications: list[Medication]) -> list[tuple[Medication, Step, Step | None]]:
    """(medication, step, the step before), the oldest first."""
    found = [(one, step, before) for one in medications
             for step, before in zip(one.steps, (None, *one.steps), strict=False)]
    return sorted(found, key=lambda item: (item[1].day, item[0].name.casefold()))


def happened(one: Medication, step: Step, before: Step | None, language: str) -> str:
    if step.stopped:
        return f"{one.name} was stopped"
    if before is None or before.stopped:
        return (f"{one.name} was started{'' if before is None else ' again'} "
                f"({dose(step, language)})")
    return f"{one.name} was changed from {dose(before, language)} to {dose(step, language)}"
