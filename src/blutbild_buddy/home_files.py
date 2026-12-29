"""Files whose readings the language model copies, until a person has saved or dismissed them.

    readings/<task>/original.jpg     a photo, or a PDF without text, until its pages are made
    readings/<task>/lines.json       the text of every other file
    readings/<task>/1.jpg, 2.jpg     the pages, for the person who compares
    readings/<task>/result.json      what the model has copied

They are no part of a backup, just like the tasks themselves.
"""

import json
import re
import shutil
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from blutbild_buddy import files, tasks
from blutbild_buddy.config import Folder
from blutbild_buddy.models import Task

KIND = "readings"
_ID = re.compile(r"[0-9a-f]{16}")


def folder_of(folder: Folder, task_id: str) -> Path:
    if not _ID.fullmatch(task_id):
        raise ValueError("not the ID of a task")
    return folder.readings / task_id


def create(folder: Folder, task_id: str) -> Path:
    folder.readings.mkdir(mode=0o700, exist_ok=True)
    target = folder_of(folder, task_id)
    target.mkdir(mode=0o700)
    return target


def save(file: Path, value: object) -> None:
    files.write(file, json.dumps(value, ensure_ascii=False).encode("utf-8", "replace"))


def load(file: Path) -> object | None:
    return json.loads(file.read_text("utf-8")) if file.exists() else None


def original(target: Path) -> Path | None:
    return next(iter(sorted(target.glob("original.*"))), None)


def remove(folder: Folder, task_id: str) -> None:
    shutil.rmtree(folder_of(folder, task_id), ignore_errors=True)


def tidy(db: Session, folder: Folder) -> None:
    """Without the files of tasks that are gone, stopped or failed."""
    if not folder.readings.is_dir():
        return
    needed = set(db.scalars(select(Task.id).where(
        Task.kind == KIND, Task.state.in_((*tasks.ACTIVE, "done")))))
    for one in folder.readings.iterdir():
        if _ID.fullmatch(one.name) and one.name not in needed:
            shutil.rmtree(one, ignore_errors=True)
