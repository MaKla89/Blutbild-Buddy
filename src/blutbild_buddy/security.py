"""Passwords, one-time secrets and slowing down repeated attempts."""

import hashlib
import secrets
import threading
import time
import unicodedata
from collections import OrderedDict

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_PASSWORD = 12
MAX_PASSWORD = 200

# About 19 MB for each check. Only one runs at a time, see PasswordCheck.
_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)
_hash_lock = threading.Lock()


def name_key(name: str) -> str:
    """The same key for names that a person would call the same."""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    # A token is random and long, so that a fast hash is enough.
    return hashlib.sha256(token.encode()).hexdigest()


def new_setup_code() -> str:
    """Easy to type: no letters or digits that look alike."""
    letters = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(letters) for _ in range(4)) for _ in range(3))


def hash_password(password: str) -> str:
    with _hash_lock:
        return _hasher.hash(unicodedata.normalize("NFKC", password))


def password_problem(password: str, name: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return "password_short"
    if len(password) > MAX_PASSWORD:
        return "password_long"
    if len(set(password)) < 5 or name_key(password) == name_key(name):
        return "password_simple"
    return None


class Busy(Exception):
    """Too many password checks are waiting."""


class TooManyAttempts(Exception):
    def __init__(self, seconds: int):
        super().__init__(f"wait {seconds} seconds")
        self.seconds = seconds


class PasswordCheck:
    """Checks passwords one after the other and slows down repeated failures.

    The delay belongs to the name that was entered, not to an address: behind a
    proxy every device has the same one. Names that do not exist are treated the
    same way and take the same time, so that nobody can find out which exist.
    """

    FREE_ATTEMPTS = 5
    LONGEST_DELAY = 300
    MAX_WAITING = 3
    MAX_NAMES = 1000

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._one_at_a_time = threading.Lock()
        self._state = threading.Lock()
        self._waiting = 0
        self._failures: OrderedDict[str, tuple[int, float]] = OrderedDict()
        self._nobody = _hasher.hash(secrets.token_hex(16))

    def _refuse_if_blocked(self, key: str) -> None:
        _count, until = self._failures.get(key, (0, 0.0))
        left = until - self._clock()
        if left > 0:
            raise TooManyAttempts(int(left) + 1)

    def _record(self, key: str, ok: bool) -> None:
        if ok:
            self._failures.pop(key, None)
            return
        count = self._failures.get(key, (0, 0.0))[0] + 1
        delay = 0
        if count >= self.FREE_ATTEMPTS:
            delay = min(2 ** min(count - self.FREE_ATTEMPTS + 1, 20), self.LONGEST_DELAY)
        self._failures[key] = (count, self._clock() + delay)
        self._failures.move_to_end(key)
        while len(self._failures) > self.MAX_NAMES:
            self._failures.popitem(last=False)

    def run(self, key: str, check) -> bool:
        with self._state:
            if self._waiting >= self.MAX_WAITING:
                raise Busy
            self._waiting += 1
        try:
            with self._one_at_a_time:
                self._refuse_if_blocked(key)
                ok = check()
                self._record(key, ok)
                return ok
        finally:
            with self._state:
                self._waiting -= 1

    def failures(self, key: str) -> int:
        return self._failures.get(key, (0, 0.0))[0]

    def verify(self, key: str, stored: str | None, password: str) -> bool:
        def check() -> bool:
            try:
                with _hash_lock:
                    _hasher.verify(stored or self._nobody, unicodedata.normalize("NFKC", password))
            except (VerificationError, InvalidHashError):
                return False
            return stored is not None

        return self.run(key, check)
