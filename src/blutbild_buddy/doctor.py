"""Checks the setup and says in plain words what to do."""

import shutil
import sqlite3
import sys
from pathlib import Path

from blutbild_buddy import db, lock, web_files
from blutbild_buddy.config import Config, ConfigError

NETWORK = {"nfs", "nfs4", "cifs", "smb3", "smbfs", "9p", "afpfs", "fuse.sshfs", "fuse.rclone",
           "glusterfs", "ceph"}


def file_system(folder: Path, mounts: str = "/proc/mounts") -> str | None:
    """The kind of file system that holds the folder. Known on Linux only."""
    try:
        lines = Path(mounts).read_text("utf-8").splitlines()
    except OSError:
        return None
    best, kind = "", None
    for line in lines:
        fields = line.split(" ")
        point = fields[1].replace("\\040", " ")
        inside = point == "/" or folder == Path(point) or folder.is_relative_to(point)
        if inside and len(point) >= len(best):
            best, kind = point, fields[2]
    return kind


def run(config: Config) -> list[tuple[str, str]]:
    """Lines of (state, text). State is ok, note or problem."""
    folder = config.folder
    found = [("ok", f"Python {sys.version.split()[0]}, SQLite {sqlite3.sqlite_version}")]
    try:
        folder.prepare()
    except ConfigError as error:
        return [*found, ("problem", str(error))]
    found.append(("ok", f"The data folder {folder.root} can be written to."))

    kind = file_system(folder.root)
    if kind in NETWORK:
        found.append(("problem", f"The data folder is on a network share ({kind}). SQLite is not "
                                 "reliable there. Use a folder on a local disk."))
    free = shutil.disk_usage(folder.root).free / 1e9
    found.append(("note" if free < 1 else "ok", f"{free:.1f} GB are free."))

    if folder.database.exists():
        try:
            connection = sqlite3.connect(f"{folder.database.as_uri()}?mode=ro", uri=True)
            sound = connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            connection.close()
        except sqlite3.DatabaseError:
            sound = False
        if not sound:
            found.append(("problem", "The database is damaged. Restore a backup."))
        else:
            known, current = db.known_revisions(), db.current_revision(folder.database)
            if current == known[0]:
                found.append(("ok", "The database is sound and up to date."))
            elif current in known:
                found.append(("note", "The database will be upgraded at the next start."))
            else:
                found.append(("problem", "The database was written by a newer version."))
    else:
        found.append(("note", "There is no database yet. The first start creates it."))

    running = lock.is_held(folder.lock)
    found.append(("ok", "The app is running." if running else "The app is not running."))
    if (web_files.WEB / "index.html").exists():
        found.append(("ok", "The interface is installed."))
    else:
        found.append(("problem", "The interface is missing. Build it in the folder web."))
    return found
