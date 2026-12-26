"""Every refusal has a code. The interface turns it into a sentence."""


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
