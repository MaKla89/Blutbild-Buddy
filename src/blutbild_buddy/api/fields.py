"""What several addresses accept in the same way."""

import re
from datetime import date
from typing import Annotated

from pydantic import AfterValidator, StringConstraints

from blutbild_buddy import records


def past(value: date) -> date:
    if not date(1900, 1, 1) <= value <= date.today():
        raise ValueError("not a possible day")
    return value


Day = Annotated[date, AfterValidator(past)]
Time = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200),
                  AfterValidator(records.clean)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500),
                 AfterValidator(records.clean)]


def file_name(name: str, otherwise: str) -> str:
    """Without the folder that some browsers send."""
    return records.clean(re.split(r"[/\\]", name)[-1])[:200] or otherwise
