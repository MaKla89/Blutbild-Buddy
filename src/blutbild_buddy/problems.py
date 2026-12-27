"""Every refusal has a code. The interface turns it into a sentence."""

import logging
from pathlib import Path


class Problem(Exception):
    def __init__(self, status: int, code: str, **details):
        super().__init__(code)
        self.status = status
        self.code = code
        self.details = details


def not_found() -> Problem:
    """Also the answer for everything the account has no access to."""
    return Problem(404, "not_found")


def not_allowed() -> Problem:
    """Only for something the account can see, but not change."""
    return Problem(403, "not_allowed")


def log_failure(error: BaseException) -> None:
    """Only the kind and place of an error: its message could contain health data."""
    place = error.__traceback__
    while place and place.tb_next:
        place = place.tb_next
    logging.getLogger("blutbild_buddy").error(
        "%s in %s, line %s", type(error).__name__,
        Path(place.tb_frame.f_code.co_filename).name if place else "?",
        place.tb_lineno if place else "?")
