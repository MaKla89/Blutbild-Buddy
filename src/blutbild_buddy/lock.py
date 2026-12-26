"""Only one running app may use a data folder."""

import os
import sys
from pathlib import Path


class AlreadyRunning(Exception):
    pass


class FolderLock:
    """Held by the operating system, so that a crash can never leave it behind."""

    def __init__(self, path: Path):
        self._path = path
        self._file = None

    def acquire(self) -> None:
        file = open(self._path, "a+b")  # noqa: SIM115 - stays open while the lock is held
        try:
            if sys.platform == "win32":
                import msvcrt

                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            file.close()
            raise AlreadyRunning(str(self._path)) from error
        self._file = file

    def release(self) -> None:
        if self._file is None:
            return
        if sys.platform == "win32":
            import msvcrt

            self._file.seek(0)
            msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
        self._file.close()
        self._file = None

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_exc):
        self.release()


def is_held(path: Path) -> bool:
    if not os.path.exists(path):
        return False
    try:
        with FolderLock(path):
            return False
    except AlreadyRunning:
        return True
