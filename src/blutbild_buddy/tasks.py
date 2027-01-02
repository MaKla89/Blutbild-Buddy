"""The queue for long work, and the process that does it.

The work runs in its own process with a low priority. The server starts it when
there is something to do, and it ends by itself afterwards. So the memory for
pictures and PDF files is only used while a report is read.
"""

import contextlib
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from blutbild_buddy.db import Database
from blutbild_buddy.models import Report, Task, now
from blutbild_buddy.problems import log_failure

ACTIVE = ("waiting", "running", "no_model")
SOON, LATER = 1, 5
CRASHES = 3
SHORTEST_PAUSE, LONGEST_PAUSE = 5, 300  # seconds, after a crash
KEEP_DAYS = 30
# Not for accounts that may only look.
EDITING = ("report", "review", "columns", "readings", "names", "texts", "recheck")
FOR_ADMINS = ("test", "compare")


def add(db: Session, kind: str, account_id: str, person_id: str | None = None,
        report_id: str | None = None, payload: dict | None = None, priority: int = LATER,
        total: int | None = None) -> Task:
    """The caller commits and then wakes the worker."""
    db.execute(delete(Task).where(Task.state.not_in(ACTIVE),
                                  Task.finished_at < now() - timedelta(days=KEEP_DAYS)))
    task = Task(kind=kind, account_id=account_id, person_id=person_id, report_id=report_id,
                payload=payload or {}, priority=priority, total=total)
    db.add(task)
    db.flush()
    return task


def finish(db: Session, task: Task, state: str, error: str | None = None,
           outcome: dict | None = None) -> None:
    # A stop requested while the last step was running wins over its result.
    if task.stop or task.state == "stopped":
        state, error, outcome = "stopped", "stopped", None
    if state == "failed" and task.kind == "texts":
        # The page shows the reason beside each of them.
        outcome = {"failed": [*task.payload.get("failed", ()),
                              *([*one, error] for one in task.payload.get("items", ()))]}
    task.state, task.error, task.outcome = state, error, outcome
    task.payload, task.finished_at, task.next_try_at = {}, now(), None
    report = db.get(Report, task.report_id) if task.report_id else None
    if report is not None and report.state in ("waiting", "reading"):
        # A stopped or failed reading leaves everything as it was before.
        report.state = "done" if report.imported_at else "review" if report.reading else "failed"
        report.error = error or state


def stop(db: Session, task: Task) -> None:
    if task.state == "running":
        task.stop = True  # the worker sees this and closes the request
    elif task.state in ACTIVE:
        finish(db, task, "stopped")


def stop_for(db: Session, account_id: str, person_id: str | None,
             kinds: tuple[str, ...] | None = None) -> None:
    """This account lost its access to the person, or to these kinds of work.

    `None` as the person: work that is about nobody, such as tests of the model.
    """
    for task in db.scalars(select(Task).where(Task.account_id == account_id,
                                              Task.person_id == person_id,
                                              Task.state.in_(ACTIVE))):
        if kinds is None or task.kind in kinds:
            stop(db, task)


def stop_all(db: Session, account_id: str) -> None:
    """Nothing goes on for a blocked account."""
    for task in db.scalars(select(Task).where(Task.account_id == account_id,
                                              Task.state.in_(ACTIVE))):
        stop(db, task)


def end_all(db: Session, account_id: str) -> None:
    """Before an account is deleted, and its tasks with it. The worker sees that they are gone."""
    for task in db.scalars(select(Task).where(Task.account_id == account_id,
                                              Task.state.in_(ACTIVE))):
        finish(db, task, "stopped")


def try_now(db: Session, account_id: str | None = None, person_ids=()) -> None:
    """Retry model tasks, optionally only those of one account and its visible people.

    Without `account_id`, this is the administrator's global model-settings retry.
    """
    where = Task.state == "no_model"
    if account_id is not None:
        where &= Task.account_id == account_id
        where &= or_(Task.person_id.is_(None), Task.person_id.in_(person_ids))
    db.execute(update(Task).where(where).values(state="waiting", next_try_at=None))


def out(task: Task, person_name: str | None = None) -> dict:
    return {
        "id": task.id, "kind": task.kind, "state": task.state, "done": task.done,
        "total": task.total, "error": task.error, "outcome": task.outcome, "stop": task.stop,
        "person_id": task.person_id, "person": person_name, "report_id": task.report_id,
        "next_try_at": task.next_try_at, "created_at": task.created_at,
        "started_at": task.started_at, "finished_at": task.finished_at,
        # Which texts are still to be written.
        "items": task.payload.get("items") if task.kind == "texts" else None,
    }


class Worker:
    """Belongs to the server. Starts the process, and looks after it."""

    def __init__(self, database: Database, enabled: bool = True):
        self.database = database
        self.enabled = enabled
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._timer: threading.Timer | None = None
        self._closed = False
        self._crashes = 0  # one after the other
        self._not_before = 0.0  # after a crash the process gets a pause

    def start(self) -> None:
        """At the start of the server: what was interrupted goes on."""
        with self.database.write() as db:
            for task in db.scalars(select(Task).where(Task.state.in_(ACTIVE))):
                if task.stop:
                    finish(db, task, "stopped")
                elif task.state == "running":
                    task.state = "waiting"
            db.commit()
        self.wake()

    def wake(self) -> None:
        """Start the process if something is waiting, else at the next time to try again."""
        if not self.enabled:
            return
        with self._lock:
            if self._closed or self._process is not None:
                return
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            wait = self._seconds_to_wait()
            if wait is None:
                return
            wait = max(wait, self._not_before - time.monotonic())
            if wait > 0:
                self._set_timer(wait)
                return
            try:
                self._process = subprocess.Popen(  # noqa: S603
                    [sys.executable, "-m", "blutbild_buddy.worker",
                     str(self.database.folder.root)], stdin=subprocess.DEVNULL)
            except OSError as error:  # no memory
                log_failure(error)
                self._pause()
                self._set_timer(self._not_before - time.monotonic())
                return
            threading.Thread(target=self._watch, args=(self._process,), daemon=True).start()

    def _set_timer(self, seconds: float) -> None:
        self._timer = threading.Timer(seconds, self._again)
        self._timer.daemon = True
        self._timer.start()

    def _pause(self) -> None:
        """The same trouble probably comes again. Trying without a pause would load the server."""
        self._crashes += 1
        self._not_before = time.monotonic() + min(
            SHORTEST_PAUSE * 2 ** (self._crashes - 1), LONGEST_PAUSE)

    def _seconds_to_wait(self) -> float | None:
        with self.database.read() as db:
            if db.scalar(select(Task.id).where(Task.state == "waiting").limit(1)):
                return 0
            next_try: datetime | None = db.scalar(
                select(func.min(Task.next_try_at)).where(Task.state == "no_model"))
        # Never 0: the process only takes what is "waiting", and `_again` changes it to that.
        return None if next_try is None else max(1.0, (next_try - now()).total_seconds())

    def _again(self) -> None:
        with self._lock:
            self._timer = None
            if self._closed:
                return
            try:
                with self.database.write() as db:
                    db.execute(update(Task).where(
                        Task.state == "no_model", Task.next_try_at <= now())
                        .values(state="waiting"))
                    db.commit()
            except OperationalError as error:  # the database is in use: `wake` sets a new timer
                log_failure(error)
        self.wake()

    def _watch(self, process: subprocess.Popen) -> None:
        code = process.wait()
        # First tidy up, then allow a new process: it must not lose its own first task.
        while True:
            try:
                with self._lock:
                    if not self._closed:
                        self._clean_up()
                break
            except OperationalError as error:
                log_failure(error)
                time.sleep(SHORTEST_PAUSE)
        with self._lock:
            self._process = None
            if self._closed:
                return
            if code:
                self._pause()
            else:
                self._crashes, self._not_before = 0, 0.0
        self.wake()

    def _clean_up(self) -> None:
        """Only after a crash, for example without memory, is something still running."""
        from blutbild_buddy import home_files

        with self.database.write() as db:
            for task in db.scalars(select(Task).where(or_(
                    Task.state == "running", Task.stop.is_(True) & Task.state.in_(ACTIVE)))):
                if task.stop:
                    finish(db, task, "stopped")
                    continue
                task.attempts += 1
                if task.attempts >= CRASHES:
                    finish(db, task, "failed", "crashed")
                else:
                    task.state = "waiting"
            db.commit()
            home_files.tidy(db, self.database.folder)

    def close(self) -> None:
        """Afterwards nothing here uses the database any more."""
        with self._lock:
            self._closed = True
            if self._timer is not None:
                self._timer.cancel()
            process = self._process
        if process is not None:
            process.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(4)
            if process.poll() is None:
                process.kill()
                process.wait()
