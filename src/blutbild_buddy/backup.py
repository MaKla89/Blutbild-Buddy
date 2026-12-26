"""Backups: one ZIP file with a copy of the database.

Report files will be added with the step that introduces them.
"""

import hashlib
import json
import os
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from blutbild_buddy import __version__
from blutbild_buddy.config import ConfigError, Folder

DATABASE = "blutbild.db"
MANIFEST = "backup.json"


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


def create(folder: Folder, target: Path | None = None, label: str = "backup") -> Path:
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
            manifest = {"app": "blutbild-buddy", "version": __version__,
                        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "sha256": _checksum(copy)}
            descriptor = os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "wb") as stream, zipfile.ZipFile(
                    stream, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(MANIFEST, json.dumps(manifest, indent=2))
                archive.write(copy, DATABASE)
            # A backup counts only after it was opened and read again.
            _unpack(unfinished, Path(work) / "check")
        unfinished.replace(target)
    except OSError as error:
        raise BackupError(f"The backup could not be written: {error.strerror}") from error
    finally:
        unfinished.unlink(missing_ok=True)
    return target


def _unpack(file: Path, into: Path) -> Path:
    """Take the database out of a backup and check it."""
    into.mkdir()
    database = into / DATABASE
    try:
        with zipfile.ZipFile(file) as archive:
            manifest = json.loads(archive.read(MANIFEST))
            with archive.open(DATABASE) as source, open(database, "wb") as target:
                while block := source.read(1 << 20):
                    target.write(block)
    except (zipfile.BadZipFile, KeyError, ValueError) as error:
        raise BackupError(f"{file} is not a backup of Blutbild-Buddy.") from error
    if manifest.get("app") != "blutbild-buddy" or manifest.get("sha256") != _checksum(database):
        raise BackupError(f"{file} is damaged or not a backup of Blutbild-Buddy.")
    _check_database(database)
    return database


def _forget_sign_ins(database: Path) -> None:
    """Sign-ins and links that were ended after the backup must not come back."""
    connection = sqlite3.connect(database)
    with connection:
        connection.execute("DELETE FROM sign_ins")
        connection.execute("DELETE FROM links")
    connection.close()


def restore(folder: Folder, file: Path) -> Path | None:
    """Replace the database. Returns the backup of the state before.

    The caller holds the lock of the folder.
    """
    from blutbild_buddy.db import current_revision, known_revisions

    if not file.is_file():
        raise BackupError(f"{file} does not exist.")
    with tempfile.TemporaryDirectory(dir=folder.root, prefix=".restore-") as work:
        database = _unpack(file, Path(work) / "new")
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
        os.replace(database, folder.database)
    return before
