"""Backups: one ZIP file with a copy of the database and the files of all reports.

The key for the access to the language model is not part of it.
"""

import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
import zlib
from datetime import datetime
from pathlib import Path

from blutbild_buddy import __version__
from blutbild_buddy.config import ConfigError, Folder
from blutbild_buddy.problems import log_failure

DATABASE = "blutbild.db"
MANIFEST = "backup.json"
REPORTS = "reports"
_REPORT_FILE = re.compile(
    r"reports/[0-9a-f]{16}/(original\.(pdf|jpg|png|webp)|\d+\.(jpg|txt)|pages\.json)")
_KIND = re.compile(r"-(backup|before-restore|before-upgrade|uploaded)\.zip")
# All the ways in which a file can be no backup. RuntimeError: it has a password, or a
# kind of compression that Python does not know.
_UNREADABLE = (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, KeyError, ValueError,
               TypeError, AttributeError, OverflowError)
_FORGOTTEN = 24 * 3600  # seconds after which an unfinished file is surely not in use


class BackupError(ConfigError):
    """The text is for the terminal, the code for the interface."""

    def __init__(self, text: str, code: str = "failed"):
        super().__init__(text)
        self.code = code


def _trouble(what: str, error: OSError | sqlite3.Error) -> BackupError:
    if isinstance(error, sqlite3.Error):
        full = getattr(error, "sqlite_errorcode", 0) == sqlite3.SQLITE_FULL
        return BackupError(f"{what}: {error}", "disk_full" if full else "failed")
    return BackupError(f"{what}: {error.strerror}",
                       "disk_full" if error.errno == errno.ENOSPC else "failed")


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
            raise BackupError("The database in the backup is damaged.", "backup_broken")
        connection.execute("SELECT count(*) FROM accounts").fetchone()
    except sqlite3.DatabaseError as error:
        raise BackupError("The backup does not contain a Blutbild-Buddy database.",
                          "backup_broken") from error
    finally:
        connection.close()


def _checksum(file: Path) -> str:
    with open(file, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _report_files(folder: Folder) -> list[tuple[str, Path]]:
    found = ((f"{REPORTS}/{one.parent.name}/{one.name}", one)
             for one in sorted(folder.reports.glob("*/*")))
    return [(name, file) for name, file in found if _REPORT_FILE.fullmatch(name)]


def _new_file(folder: Folder, label: str) -> Path:
    folder.backups.mkdir(mode=0o700, exist_ok=True)
    moment = datetime.now().strftime("%Y-%m-%d-%H%M%S-%f")
    return folder.backups / f"blutbild-{moment}-{label}.zip"


def create(folder: Folder, target: Path | None = None, label: str = "backup",
           reports: bool = True) -> Path:
    """Without `reports` only the database, for the copy before an upgrade."""
    if not folder.database.exists():
        raise BackupError(f"There is no database in {folder.root}.")
    if target is None:
        target = _new_file(folder, label)
    if target.exists():
        raise BackupError(f"{target} exists already.")
    if not target.parent.is_dir():
        raise BackupError(f"The folder {target.parent} does not exist.")
    unfinished = target.with_name(target.name + ".part")
    try:
        with tempfile.TemporaryDirectory(
                dir=folder.root, prefix=".backup-", ignore_cleanup_errors=True) as work:
            copy = Path(work) / DATABASE
            _copy_database(folder.database, copy)
            files = {}
            manifest = {"app": "blutbild-buddy", "version": __version__,
                        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "sha256": _checksum(copy), "reports": reports, "files": files}
            descriptor = os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
                    archive.write(copy, DATABASE)
                    for name, file in _report_files(folder) if reports else ():
                        try:
                            files[name] = _checksum(file)
                            # PDF files and pictures do not get smaller.
                            archive.write(file, name, zipfile.ZIP_STORED)
                        except FileNotFoundError:
                            files.pop(name, None)  # the report was deleted in this moment
                    archive.writestr(MANIFEST, json.dumps(manifest, indent=1))
                stream.flush()
                os.fsync(stream.fileno())
            # A backup counts only after it was opened and read again.
            _unpack(unfinished, Path(work) / "check", keep_files=False)
        unfinished.replace(target)
    except (OSError, sqlite3.Error) as error:
        raise _trouble("The backup could not be written", error) from error
    finally:
        unfinished.unlink(missing_ok=True)
    return target


def _manifest(archive: zipfile.ZipFile) -> dict:
    found = json.loads(archive.read(MANIFEST))
    if not isinstance(found, dict) or found.get("app") != "blutbild-buddy":
        raise ValueError("another app")
    return found


def saved(folder: Folder) -> list[Path]:
    """All files in the folder for backups, also those that somebody copied there."""
    return [one for one in folder.backups.glob("*.zip")
            if one.is_file() and not one.is_symlink() and _can_be_sent(one.name)]


def _can_be_sent(name: str) -> bool:
    try:
        name.encode()
    except UnicodeEncodeError:  # the name is not in UTF-8
        return False
    return True


def describe(file: Path) -> dict:
    """What the file says about itself. Whether it is whole is checked before a restore."""
    status = file.stat()
    kind = _KIND.search(file.name)
    about = {"name": file.name, "size": status.st_size, "kind": kind[1] if kind else "uploaded",
             "created": datetime.fromtimestamp(status.st_mtime).astimezone().isoformat(),
             "reports": False, "usable": False}
    try:
        with zipfile.ZipFile(file) as archive:
            manifest = _manifest(archive)
        created = datetime.fromisoformat(manifest["created"]).astimezone().isoformat()
    except (OSError, *_UNREADABLE):
        return about
    return about | {"created": created, "reports": bool(manifest.get("reports")), "usable": True}


def take_in(folder: Folder, stream) -> Path:
    """Put an uploaded file beside the other backups."""
    try:
        with zipfile.ZipFile(stream) as archive:
            _manifest(archive)
    except _UNREADABLE as error:
        raise BackupError("This is not a backup of Blutbild-Buddy.", "backup_unknown") from error
    target = _new_file(folder, "uploaded")
    unfinished = target.with_name(target.name + ".part")
    try:
        stream.seek(0)
        descriptor = os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as file:
            shutil.copyfileobj(stream, file, 1 << 20)
            file.flush()
            os.fsync(file.fileno())
        unfinished.replace(target)
    except OSError as error:
        raise _trouble("The file could not be saved", error) from error
    finally:
        unfinished.unlink(missing_ok=True)
    return target


def tidy(folder: Folder) -> None:
    """At the start: what a power cut left behind. It holds health data and takes space."""
    left = [*folder.root.glob(".backup-*"), *folder.root.glob(".restore-*"),
            *folder.backups.glob("*.zip.part")]
    for one in left:
        try:
            if time.time() - one.lstat().st_mtime < _FORGOTTEN:
                continue  # perhaps a command that is still running
            if one.is_dir() and not one.is_symlink():
                shutil.rmtree(one, ignore_errors=True)
            else:
                one.unlink(missing_ok=True)
        except OSError as error:  # the app must start all the same
            log_failure(error)


def _unpack(file: Path, into: Path, keep_files: bool = True) -> tuple[Path, bool]:
    """Take everything out of a backup and check it. (database, whether it has the reports)"""
    into.mkdir()
    database = into / DATABASE
    damaged = BackupError(f"{file} is damaged or not a backup of Blutbild-Buddy.",
                          "backup_broken")
    try:
        with zipfile.ZipFile(file) as archive:
            manifest = _manifest(archive)
            needed = sum(one.file_size for one in archive.infolist())
            if keep_files and needed > shutil.disk_usage(into).free:
                raise BackupError("There is not enough space to unpack the backup.", "disk_full")
            if _take_out(archive, DATABASE, database) != manifest.get("sha256"):
                raise damaged
            for name, checksum in manifest.get("files", {}).items():
                if not _REPORT_FILE.fullmatch(name):
                    raise damaged
                if _take_out(archive, name, into / name if keep_files else None) != checksum:
                    raise damaged
    except _UNREADABLE as error:
        raise BackupError(f"{file} is damaged or not a backup of Blutbild-Buddy.",
                          "backup_broken") from error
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


def _one_file(database: Path) -> None:
    """Put everything into the main file, so that it can be moved. Nobody else may use it."""
    connection = sqlite3.connect(database)
    try:
        if connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise sqlite3.OperationalError("the database is in use")
    finally:
        connection.close()


def restore(folder: Folder, file: Path) -> Path | None:
    """Replace all data. Returns the backup of the state before.

    The caller holds the lock of the folder and has closed the database. If anything
    goes wrong, everything stays as it was.
    """
    from blutbild_buddy.db import current_revision, known_revisions, migrate

    if not file.is_file():
        raise BackupError(f"{file} does not exist.", "not_found")
    try:
        with tempfile.TemporaryDirectory(
                dir=folder.root, prefix=".restore-", ignore_cleanup_errors=True) as work:
            database, with_reports = _unpack(file, Path(work) / "new")
            known = known_revisions()
            revision = current_revision(database)
            if revision not in known:
                raise BackupError("The backup was written by a newer version of Blutbild-Buddy.",
                                  "backup_newer")
            _forget_sign_ins(database)
            if revision != known[0]:
                migrate(database)
            _one_file(database)
            database.chmod(0o600)
            with open(database, "rb+") as stream:
                os.fsync(stream.fileno())
            before = create(folder, label="before-restore") if folder.database.exists() else None
            if before:
                _one_file(folder.database)
            _swap(folder, database, Path(work), with_reports)
    except (OSError, sqlite3.Error) as error:
        raise _trouble("The backup could not be restored", error) from error
    return before


def _swap(folder: Folder, database: Path, work: Path, with_reports: bool) -> None:
    old, new = work / "old-reports", database.parent / REPORTS
    moved = False
    try:
        if with_reports:
            if folder.reports.exists():
                folder.reports.rename(old)
            moved = True
            if new.exists():
                new.rename(folder.reports)
        os.replace(database, folder.database)
    except OSError:
        if moved:
            if folder.reports.exists():
                folder.reports.rename(work / "unused-reports")
            if old.exists():
                old.rename(folder.reports)
        raise
