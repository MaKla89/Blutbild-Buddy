"""The files of a report: the original, and what the worker made of each page.

    reports/<report>/original.pdf
    reports/<report>/1.jpg, 1.txt, 2.jpg, ...
"""

import json
import os
import re
import shutil
from pathlib import Path

from blutbild_buddy.config import Folder

TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
_ID = re.compile(r"[0-9a-f]{16}")


def kind_of(start: bytes) -> str | None:
    """By the content. The name of a file proves nothing."""
    if b"%PDF-" in start[:1024]:
        return "pdf"
    if start.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if start.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if start[:4] == b"RIFF" and start[8:12] == b"WEBP":
        return "webp"
    return None


def folder_of(folder: Folder, report_id: str) -> Path:
    if not _ID.fullmatch(report_id):
        raise ValueError("not the ID of a report")
    return folder.reports / report_id


def original(folder: Folder, report) -> Path:
    return folder_of(folder, report.id) / f"original.{report.kind}"


def page_file(folder: Folder, report_id: str, page: int, ending: str = "jpg") -> Path:
    return folder_of(folder, report_id) / f"{int(page)}.{ending}"


def write(file: Path, content: bytes) -> None:
    """Whole or not at all, and only readable for the app."""
    part = file.with_name(file.name + ".part")
    descriptor = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(content)
    os.replace(part, file)


def save_original(folder: Folder, report, stream) -> None:
    folder.reports.mkdir(mode=0o700, exist_ok=True)
    target = folder_of(folder, report.id)
    target.mkdir(mode=0o700)
    descriptor = os.open(original(folder, report), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as file:
        stream.seek(0)
        shutil.copyfileobj(stream, file)
        file.flush()
        os.fsync(file.fileno())


def pages_ready(folder: Folder, report_id: str) -> int | None:
    """Number of pages, once all of them were made."""
    file = folder_of(folder, report_id) / "pages.json"
    return json.loads(file.read_text("utf-8")) if file.exists() else None


def pages_done(folder: Folder, report_id: str, count: int) -> None:
    write(folder_of(folder, report_id) / "pages.json", str(count).encode())


def remove(folder: Folder, report_id: str) -> None:
    shutil.rmtree(folder_of(folder, report_id), ignore_errors=True)


def tidy(folder: Folder, known: set[str]) -> None:
    """At the start: folders whose report is gone, for example after a power cut."""
    if folder.reports.is_dir():
        for one in folder.reports.iterdir():
            if _ID.fullmatch(one.name) and one.name not in known:
                shutil.rmtree(one, ignore_errors=True)
