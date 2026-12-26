"""Backups: one ZIP file with a copy of the database and the files of all reports.

The key for the access to the language model is not part of it.
"""

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from blutbild_buddy import __version__
from blutbild_buddy.config import ConfigError, Folder

DATABASE = "blutbild.db"
MANIFEST = "backup.json"
REPORTS = "reports"
_REPORT_FILE = re.compile(
    r"reports/[0-9a-f]{16}/(original\.(pdf|jpg|png|webp)|\d+\.(jpg|txt)|pages\.json)")


class BackupError(ConfigError):
    pass


def _copy_database(source: Path, target: Path) -> None:
    """A complete copy, also while the app is running."""
    origin = sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True, timeout=30)
    copy = sqlite3.connect(target)
    try:
        origin.backup(copy)
        copy.execute("PRAGMA journal_mode=DELETE")
    finally:
        copy.close()
        origin.close()


def _check_database(file: Path) -> None:
    connection = sqlite3.connect(f"{file.as_uri()}?mode=ro", uri=True)
    try:
        if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("The database in the backup is damaged.")
        connection.execute("SELECT count(*) FROM accounts").fetchone()
    except sqlite3.DatabaseError as error:
        raise BackupError("The backup does not contain a Blutbild-Buddy database.") from error
    finally:
        connection.close()


def _checksum(file: Path) -> str:
    with open(file, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _report_files(folder: Folder) -> list[tuple[str, Path]]:
    found = ((f"{REPORTS}/{one.parent.name}/{one.name}", one)
             for one in sorted(folder.reports.glob("*/*")))
    return [(name, file) for name, file in found if _REPORT_FILE.fullmatch(name)]


def create(folder: Folder, target: Path | None = None, label: str = "backup",
           reports: bool = True) -> Path:
    """Without `reports` only the database, for the copy before an upgrade."""
    if not folder.database.exists():
        raise BackupError(f"There is no database in {folder.root}.")
    if target is None:
        folder.backups.mkdir(mode=0o700, exist_ok=True)
        moment = datetime.now().strftime("%Y-%m-%d-%H%M%S-%f")
        target = folder.backups / f"blutbild-{moment}-{label}.zip"
    if target.exists():
        raise BackupError(f"{target} exists already.")
    if not target.parent.is_dir():
        raise BackupError(f"The folder {target.parent} does not exist.")
    unfinished = target.with_name(target.name + ".part")
    try:
        with tempfile.TemporaryDirectory(dir=folder.root, prefix=".backup-") as work:
            copy = Path(work) / DATABASE
            _copy_database(folder.database, copy)
            files = {}
            manifest = {"app": "blutbild-buddy", "version": __version__,
                        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "sha256": _checksum(copy), "reports": reports, "files": files}
            descriptor = os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "wb") as stream, zipfile.ZipFile(
                    stream, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.write(copy, DATABASE)
                for name, file in _report_files(folder) if reports else ():
                    try:
                        files[name] = _checksum(file)
                        # PDF files and pictures do not get smaller.
                        archive.write(file, name, zipfile.ZIP_STORED)
                    except FileNotFoundError:
                        files.pop(name, None)  # the report was deleted in this moment
                archive.writestr(MANIFEST, json.dumps(manifest, indent=1))
            # A backup counts only after it was opened and read again.
            _unpack(unfinished, Path(work) / "check", keep_files=False)
        unfinished.replace(target)
    except OSError as error:
        raise BackupError(f"The backup could not be written: {error.strerror}") from error
    finally:
        unfinished.unlink(missing_ok=True)
    return target


def _unpack(file: Path, into: Path, keep_files: bool = True) -> tuple[Path, bool]:
    """Take everything out of a backup and check it. (database, whether it has the reports)"""
    into.mkdir()
    database = into / DATABASE
    damaged = BackupError(f"{file} is damaged or not a backup of Blutbild-Buddy.")
    try:
        with zipfile.ZipFile(file) as archive:
            manifest = json.loads(archive.read(MANIFEST))
            if manifest.get("app") != "blutbild-buddy":
                raise damaged
            if _take_out(archive, DATABASE, database) != manifest.get("sha256"):
                raise damaged
            for name, checksum in manifest.get("files", {}).items():
                if not _REPORT_FILE.fullmatch(name):
                    raise damaged
                if _take_out(archive, name, into / name if keep_files else None) != checksum:
                    raise damaged
    except (zipfile.BadZipFile, KeyError, ValueError, AttributeError) as error:
        raise BackupError(f"{file} is not a backup of Blutbild-Buddy.") from error
    _check_database(database)
    return database, bool(manifest.get("reports"))


def _take_out(archive: zipfile.ZipFile, name: str, target: Path | None) -> str:
    checksum = hashlib.sha256()
    if target is not None:
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with archive.open(name) as source, os.fdopen(descriptor, "wb") as stream:
            while block := source.read(1 << 20):
                checksum.update(block)
                stream.write(block)
    else:
        with archive.open(name) as source:
            while block := source.read(1 << 20):
                checksum.update(block)
    return checksum.hexdigest()


def _forget_sign_ins(database: Path) -> None:
    """Sign-ins and links that were ended after the backup must not come back."""
    connection = sqlite3.connect(database)
    with connection:
        connection.execute("DELETE FROM sign_ins")
        connection.execute("DELETE FROM links")
        if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'tasks'").fetchone():
            # What was running at that time does not start again by surprise.
            connection.execute("DELETE FROM tasks")
            connection.execute("UPDATE reports SET state = CASE WHEN imported_at IS NOT NULL "
                               "THEN 'done' WHEN reading > 0 THEN 'review' ELSE 'failed' END, "
                               "error = 'stopped' WHERE state IN ('waiting', 'reading')")
    connection.close()


def restore(folder: Folder, file: Path) -> Path | None:
    """Replace all data. Returns the backup of the state before.

    The caller holds the lock of the folder.
    """
    from blutbild_buddy.db import current_revision, known_revisions

    if not file.is_file():
        raise BackupError(f"{file} does not exist.")
    with tempfile.TemporaryDirectory(dir=folder.root, prefix=".restore-") as work:
        database, with_reports = _unpack(file, Path(work) / "new")
        if current_revision(database) not in known_revisions():
            raise BackupError("The backup was written by a newer version of Blutbild-Buddy.")
        before = create(folder, label="before-restore") if folder.database.exists() else None
        _forget_sign_ins(database)
        # Put everything of the old database into its main file, then swap.
        if before:
            old = sqlite3.connect(folder.database)
            old.execute("PRAGMA journal_mode=DELETE")
            old.close()
        database.chmod(0o600)
        if with_reports:
            if folder.reports.exists():
                folder.reports.rename(Path(work) / "old-reports")  # it is in `before`
            new = Path(work) / "new" / REPORTS
            if new.exists():
                new.rename(folder.reports)
        os.replace(database, folder.database)
    return before
