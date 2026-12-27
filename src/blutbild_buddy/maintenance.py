"""Saving and restoring from the interface, while the app is running."""

import secrets
import threading
import time
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from blutbild_buddy import activity, backup
from blutbild_buddy.problems import Problem, log_failure

TICKET_SECONDS = 600


class Door:
    """Counts the requests inside. While it is closed, nobody new comes in."""

    def __init__(self):
        self._change = threading.Condition()
        self._inside = 0
        self._closed = False

    def enter(self) -> bool:
        with self._change:
            if self._closed:
                return False
            self._inside += 1
            return True

    def leave(self) -> None:
        with self._change:
            self._inside -= 1
            self._change.notify_all()

    def close(self, seconds: float) -> bool:
        """Wait until everybody has left. If that takes too long, the door opens again."""
        with self._change:
            self._closed = True
            if self._change.wait_for(lambda: self._inside == 0, seconds):
                return True
            self._closed = False
            return False

    def open(self) -> None:
        with self._change:
            self._closed = False


class Maintenance:
    """One job at a time. It goes on when the browser is closed; proxies end long requests."""

    WAIT = 20  # seconds for requests that are still running

    def __init__(self, app, door: Door, begin):
        self.app = app
        self.door = door
        self.begin = begin
        self.job: dict | None = None
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._tickets: dict[str, tuple[str, str, float]] = {}

    @property
    def folder(self):
        return self.app.state.database.folder

    def _start(self, kind: str, work, *args) -> None:
        with self._lock:
            if self.job and self.job["state"] == "running":
                raise Problem(409, "already_running")
            self.job = {"kind": kind, "state": "running", "error": None}
            # Not a daemon: an end of the app must not cut it off.
            self._thread = threading.Thread(target=self._run, args=(self.job, work, args))
            self._thread.start()

    def _run(self, job: dict, work, args) -> None:
        error = None
        try:
            work(*args)
        except backup.BackupError as refused:
            error = refused.code
        except Exception as trouble:
            log_failure(trouble)
            error = "failed"
        job.update(error=error)
        job.update(state="failed" if error else "done")

    def wait(self) -> None:
        if self._thread is not None:
            self._thread.join()

    def save(self, actor: str) -> None:
        self._start("backup", self._save, actor)

    def _save(self, actor: str) -> None:
        backup.create(self.folder)
        self.note_done("backup_saved", actor)

    def restore(self, file: Path, actor: str) -> None:
        self._start("restore", self._restore, file, actor)

    def _restore(self, file: Path, actor: str) -> None:
        state = self.app.state
        if not self.door.close(self.WAIT):
            raise backup.BackupError("Requests are still running.", "restore_busy")
        try:
            state.worker.close()
            state.database.close()
            try:
                backup.restore(self.folder, file)
            finally:  # also after a failure, with the old data
                state.database.close()
                self.begin()
                state.worker.start()
            self.note_done("backup_restored", actor)
        finally:
            self.door.open()

    def note_done(self, action: str, actor: str) -> None:
        """For what has happened already: without the entry, it is not a failure."""
        try:
            self.note(action, actor)
        except SQLAlchemyError as error:
            log_failure(error)

    def note(self, action: str, actor: str) -> None:
        with self.app.state.database.write() as db:
            activity.record(db, action, actor=actor)
            db.commit()

    # A download is a plain link, which cannot carry a password. The password is
    # exchanged for a ticket first. It is only good for this file and this sign-in.

    def ticket(self, name: str, sign_in_id: str) -> str:
        with self._lock:
            moment = time.monotonic()
            self._tickets = {one: held for one, held in self._tickets.items() if held[2] > moment}
            token = secrets.token_urlsafe(24)
            self._tickets[token] = (name, sign_in_id, moment + TICKET_SECONDS)
            return token

    def admits(self, token: str, name: str, sign_in_id: str) -> bool:
        with self._lock:
            held = self._tickets.get(token)
        return (held is not None and held[:2] == (name, sign_in_id)
                and held[2] > time.monotonic())
