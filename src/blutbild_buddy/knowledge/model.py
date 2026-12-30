"""The format of a knowledge package.

If the format changes, raise FORMAT and add a migration for stored packages and
local changes. A new field with a default needs neither.
"""

import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

FORMAT = 1

Id = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,59}$")]
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=300, pattern=r"^[^\x00-\x1f\x7f]*$")
]
Name = Annotated[Text, StringConstraints(min_length=1, max_length=100)]
Number = Annotated[float, Field(allow_inf_nan=False)]
Spellings = Annotated[list[Name], Field(max_length=200)]


class Part(BaseModel):
    # A misspelled field must be an error, not a silently missing range.
    model_config = ConfigDict(extra="forbid")


class Both(Part):
    """A text in both languages."""

    de: Name
    en: Name


class Notes(Part):
    """What is new in a package."""

    de: Text
    en: Text


Sentences = Annotated[Text, StringConstraints(min_length=1)]


class BothLong(Part):
    """Sentences in both languages."""

    de: Sentences
    en: Sentences


class Review(Part):
    state: Literal["unchecked", "checked", "rejected"] = "unchecked"
    source: Text = ""
    reviewer: Text = ""
    date: datetime.date | None = None


class Unit(Part):
    """Units of one dimension differ only by the position of the decimal point.

    `scale` is the size of this unit in the base of its dimension: 1 mg/dl is
    0.01 g/l. Everything else, such as mg/dl and mmol/l, is a Conversion.
    """

    id: Name
    dimension: Name
    scale: Annotated[Number, Field(gt=0)] = 1
    spellings: Spellings = []


class Word(Part):
    """A result in words, such as negative or trace."""

    id: Id
    name: Both
    spellings: Spellings = []


class Range(Part):
    """The normal range: from `low` to `high`, an expected word, or a highest titer.

    `age_from` is included, `age_to` is not. A range with a condition, such as
    pregnancy, is shown but never chosen by itself.
    """

    low: Number | None = None
    high: Number | None = None
    unit: Name | None = None
    expected: Annotated[list[Id], Field(max_length=20)] = []
    highest_titer: Annotated[int, Field(gt=0)] | None = None
    sex: Literal["female", "male", "diverse"] | None = None
    age_from: Annotated[Number, Field(ge=0, le=120)] | None = None
    age_to: Annotated[Number, Field(gt=0, le=130)] | None = None
    condition: Both | None = None
    review: Review = Review()

    @property
    def kind(self) -> Literal["number", "words", "titer"]:
        if self.expected:
            return "words"
        return "titer" if self.highest_titer is not None else "number"


class Limit(Part):
    """From here on a result counts as notable, or needs action soon."""

    level: Literal["notable", "act_soon"]
    side: Literal["above", "below"]
    value: Number
    unit: Name | None = None
    review: Review = Review()


class Conversion(Part):
    """value in `to` = value in `from` * factor + offset"""

    model_config = ConfigDict(extra="forbid", validate_by_name=True, serialize_by_alias=True)

    source: Name = Field(alias="from")
    to: Name
    factor: Annotated[Number, Field(gt=0)]
    offset: Number = 0
    review: Review = Review()


class ClearChange(Part):
    """How much a result must differ from the one before to be mentioned."""

    percent: Annotated[Number, Field(gt=0, le=1000)]
    review: Review = Review()


class Marker(Part):
    id: Id
    name: Both
    spellings: Spellings = []
    # Codes that can mean something else as well, such as HS. Only suggested, never taken.
    short_names: Spellings = []
    material: Literal["blood", "urine", "stool", "body"] = "blood"
    # body: measured at home in a series. No report can contain it.
    results: Annotated[
        list[Literal["number", "words", "titer"]], Field(min_length=1, max_length=3)
    ] = ["number"]
    unit: Name | None = None
    units: Annotated[list[Name], Field(max_length=30)] = []
    conversions: Annotated[list[Conversion], Field(max_length=20)] = []
    ranges: Annotated[list[Range], Field(max_length=100)] = []
    limits: Annotated[list[Limit], Field(max_length=4)] = []
    clear_change: ClearChange | None = None
    direction: Literal["both", "high", "low"] = "both"
    current_months: Annotated[int, Field(gt=0, le=240)] = 12
    area: Id
    judged: bool = True
    # False: the range in the report is meant for something else and never counts, such as the
    # one for fasting beside blood glucose after a meal.
    printed_range: bool = True
    related: Annotated[list[Id], Field(max_length=30)] = []


class Area(Part):
    """`core` markers must be current before an area can count as unremarkable."""

    id: Id
    name: Both
    core: Annotated[list[Id], Field(max_length=30)] = []
    review: Review = Review()


class Rule(Part):
    """One number that the general rules for status and risks use."""

    id: Id
    value: Annotated[Number, Field(gt=0, le=1000)]
    review: Review = Review()


class PatternPart(Part):
    marker: Id
    state: Literal["above", "below", "outside", "within"]


class Pattern(Part):
    """A medical connection: several results that mean more together."""

    id: Id
    name: Both
    results: Annotated[list[PatternPart], Field(min_length=2, max_length=10)]
    review: Review = Review()


class EffectPart(Part):
    marker: Id
    # A word or titer that should not be there, such as blood in urine, is "above".
    state: Literal["above", "below"]


class Effect(Part):
    """What can follow if one of these results lasts, and what a person may notice.

    The language model gets it as background, so that it need not rely on its memory. Without
    numbers, because the numbers in a text must come from the results.
    """

    id: Id
    results: Annotated[list[EffectPart], Field(min_length=1, max_length=20)]
    risk: BothLong
    symptoms: BothLong
    review: Review = Review()


class Package(Part):
    format: Literal[1]
    version: Annotated[
        str, StringConstraints(pattern=r"^\d{4}\.\d{1,2}\.\d{1,3}(-[a-z0-9]{1,20})?$")
    ]
    date: datetime.date
    notes: Notes
    units: Annotated[list[Unit], Field(max_length=500)]
    words: Annotated[list[Word], Field(max_length=200)]
    areas: Annotated[list[Area], Field(max_length=50)]
    rules: Annotated[list[Rule], Field(max_length=50)]
    markers: Annotated[list[Marker], Field(max_length=2000)]
    patterns: Annotated[list[Pattern], Field(max_length=500)]
    effects: Annotated[list[Effect], Field(max_length=1000)] = []


# The kinds of entries that can be changed one by one.
KINDS: dict[str, type[Part]] = {
    "areas": Area, "rules": Rule, "markers": Marker, "patterns": Pattern,
    "effects": Effect,
}

RULES = (
    "notable_percent",  # this far beyond a printed range counts as notable without a limit
    "near_limit_percent",  # this close to a limit counts as near
    "trend_reports",  # so many reports in a row make a trend
    "repeat_reports",  # outside the range so many times in a row: discuss it
    "follow_up_months",  # a follow-up due within this time: act soon
    "pattern_days",  # results of a pattern may be this far apart
)


def number(version: str) -> tuple[int, ...]:
    """For comparing versions. An ending such as -local does not count."""
    return tuple(int(part) for part in version.split("-")[0].split("."))


def dump(part: BaseModel) -> dict:
    """Short: leaves out what has its default value."""
    return part.model_dump(mode="json", exclude_defaults=True)
