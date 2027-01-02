"""The process for long work. Started by the server, see tasks.py."""

import contextlib
import logging
import os
import signal
import sys
import threading
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select, update

from blutbild_buddy import home_files, llm, settings, tasks
from blutbild_buddy.config import Folder
from blutbild_buddy.db import Database
from blutbild_buddy.knowledge.store import Store
from blutbild_buddy.models import Report, Task, now
from blutbild_buddy.problems import log_failure

STOP_CHECK_SECONDS = 2
# Waiting for a model: every minute at first, later every 15 minutes.
QUICK_TRIES = 10


class Failed(Exception):
    """The task cannot be done. `code` is translated by the interface."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Later(Exception):
    """Something more urgent is waiting. What was done so far is kept."""


class Run:
    """What a task may use."""

    def __init__(self, worker: "TaskWorker", task_id: str):
        self.worker = worker
        self.database = worker.database
        self.folder = worker.database.folder
        self.store = worker.store
        self.task_id = task_id
        self.payload: dict = {}
        self.account_id = self.person_id = self.report_id = ""
        self.priority = tasks.LATER
        self._client: llm.Client | None = None
        self.model = settings.ModelSettings()

    def client(self, writing: bool = False) -> llm.Client:
        with self.database.read() as db:
            self.model = settings.load_model(db)
        if not self.model.ready:
            raise llm.Unreachable("not_configured")
        name = (self.model.text_model or self.model.model) if writing else self.model.model
        return self.client_for(self.model, name, self.model.answers,
                               self.model.effort if writing else "")

    def client_for(self, model: settings.ModelSettings, name: str,
                   answers: str = "schema", effort: str = "") -> llm.Client:
        """Stopping the task also stops this client."""
        self._client = client = llm.Client(
            model.url, settings.decrypt(self.folder, model.key), name, answers,
            model.silence_minutes * 60, model.room, effort)
        if self.worker.ending.is_set():
            client.stop()
        return client

    def stop(self) -> None:
        if self._client is not None:
            self._client.stop()

    def check_stop(self, db=None) -> None:
        """Stop without changing the normal priority of the queue.

        A write transaction can pass its own session, so the stop flag is checked
        in the same transaction as the write that follows it.
        """
        if db is None:
            with self.database.read() as session:
                self.check_stop(session)
            return
        stopped = db.scalar(select(Task.stop).where(Task.id == self.task_id))
        if stopped is not False or self.worker.ending.is_set():
            raise llm.Stopped

    def check(self, db=None) -> None:
        """Between two steps: stop, or let something more urgent go first."""
        if db is None:
            with self.database.read() as session:
                self.check(session)
            return
        self.check_stop(db)
        urgent = db.scalar(select(Task.id).where(
            Task.state == "waiting", Task.priority < self.priority).limit(1))
        if urgent:
            raise Later

    def progress(self, done: int, total: int | None = None, **payload) -> None:
        """`payload`: what the model has answered since, to go on from there after a break."""
        if payload:
            self.payload |= payload
            self.payload.pop("tried", None)
        with self.database.write() as db:
            self.check_stop(db)
            values = {"done": done, "payload": self.payload}
            if total is not None:
                values["total"] = total
            db.execute(update(Task).where(Task.id == self.task_id).values(**values))
            db.commit()


class TaskWorker:
    def __init__(self, database: Database):
        self.database = database
        self.store = Store()
        self.ending = threading.Event()
        self._run: Run | None = None

    def end(self, *_args) -> None:
        self.ending.set()
        if self._run is not None:
            self._run.stop()

    def work(self) -> None:
        while not self.ending.is_set() and self._one():
            pass

    def _one(self) -> bool:
        with self.database.write() as db:
            # A stop can race with a task being queued. Never start that work.
            stopped = list(db.scalars(select(Task).where(
                Task.state.in_(("waiting", "no_model")), Task.stop.is_(True))))
            for one in stopped:
                tasks.finish(db, one, "stopped")
            task = db.scalar(select(Task).where(
                Task.state == "waiting", Task.stop.is_(False)).order_by(
                    Task.priority, Task.created_at, Task.id).limit(1))
            if task is None:
                if stopped:
                    db.commit()
                    return True
                return False
            task.state, task.started_at = "running", task.started_at or now()
            run = Run(self, task.id)
            run.payload, run.priority, run.kind = dict(task.payload), task.priority, task.kind
            run.account_id, run.person_id, run.report_id = (
                task.account_id, task.person_id, task.report_id)
            db.commit()
        self._run = run
        done = threading.Event()
        watcher = threading.Thread(target=self._look_for_stop, args=(run, done), daemon=True)
        watcher.start()
        try:
            self._do(run)
        finally:
            done.set()
            self._run = None
        return True

    def _look_for_stop(self, run: Run, done: threading.Event) -> None:
        while not done.wait(STOP_CHECK_SECONDS):
            with self.database.read() as db:
                if db.scalar(select(Task.stop).where(Task.id == run.task_id)) is not False:
                    run.stop()  # also if the task was deleted, together with its person
                    return

    def _do(self, run: Run) -> None:
        from blutbild_buddy import jobs

        try:
            outcome = jobs.JOBS[run.kind](run)
        except Later:
            self._put_back(run)
        except llm.Stopped:
            self._put_back(run) if self.ending.is_set() else self._finish(run, "stopped")
        except llm.Unreachable as error:
            self._wait_for_model(run, error.code)
        except (llm.ModelError, Failed) as error:
            self._finish(run, "failed", error.code)
        except Exception as error:
            log_failure(error)
            self._finish(run, "failed", "failed")
        else:
            self._finish(run, "done", outcome=outcome)

    def _finish(self, run: Run, state: str, error: str | None = None,
                outcome: dict | None = None) -> None:
        with self.database.write() as db:
            task = db.get(Task, run.task_id)
            if task is not None:
                if task.stop or task.state == "stopped":
                    state, error, outcome = "stopped", "stopped", None
                tasks.finish(db, task, state, error, outcome)
                db.commit()
        if run.kind == home_files.KIND and state != "done":
            home_files.remove(run.folder, run.task_id)

    def _put_back(self, run: Run) -> None:
        with self.database.write() as db:
            task = db.get(Task, run.task_id)
            if task is None:
                return
            if task.stop or task.state == "stopped":
                tasks.finish(db, task, "stopped")
            elif task.state == "running":
                task.state = "waiting"
            self._report_waits(db, run)
            db.commit()

    @staticmethod
    def _report_waits(db, run: Run) -> None:
        db.execute(update(Report).where(Report.id == run.report_id, Report.state == "reading")
                   .values(state="waiting"))

    def _wait_for_model(self, run: Run, code: str) -> None:
        """Does not use up an attempt. Tasks that need no model yet go on."""
        tried = run.payload.get("tried", 0) + 1
        if code in ("busy", "interrupted") and tried > QUICK_TRIES:
            # The program is there but fails each time. Waiting does not help.
            self._finish(run, "failed", "model_trouble")
            return
        with self.database.write() as db:
            task = db.get(Task, run.task_id)
            if task is None:
                return
            if task.stop or task.state == "stopped":
                tasks.finish(db, task, "stopped")
                db.commit()
                return
            minutes = 1 if tried <= QUICK_TRIES else 15
            task.state, task.error = "no_model", code
            task.payload = run.payload | {"tried": tried}
            # Without settings there is nothing to try. Saving them wakes the task.
            task.next_try_at = None if code == "not_configured" else (
                now() + timedelta(minutes=minutes))
            self._report_waits(db, run)
            db.commit()


def main() -> None:
    logging.basicConfig(format="%(levelname)s: %(message)s")
    with contextlib.suppress(OSError):
        os.nice(10)
    database = Database(Folder(Path(sys.argv[1])))
    worker = TaskWorker(database)
    signal.signal(signal.SIGTERM, worker.end)
    signal.signal(signal.SIGINT, worker.end)
    try:
        worker.work()
    finally:
        database.close()


if __name__ == "__main__":
    main()
