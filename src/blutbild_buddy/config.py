"""Settings from the environment: data folder, address and port. Nothing else.

Everything else is set in the app and stored in the database.
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PORT = 8421


class ConfigError(Exception):
    """A setting or the data folder cannot be used. The text is for the person."""


def default_data_folder() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "blutbild-buddy"


@dataclass(frozen=True)
class Folder:
    """The one data folder and what lies where in it."""

    root: Path

    @property
    def database(self) -> Path:
        return self.root / "blutbild.db"

    @property
    def backups(self) -> Path:
        return self.root / "backups"

    @property
    def reports(self) -> Path:
        """One folder per report: the original file, and a picture and the text of each page."""
        return self.root / "reports"

    @property
    def readings(self) -> Path:
        """Files with readings from home that the language model copies, see home_files.py."""
        return self.root / "readings"

    @property
    def key(self) -> Path:
        """Encrypts the access key of the language model. Not part of a backup."""
        return self.root / "secret.key"

    @property
    def lock(self) -> Path:
        return self.root / "blutbild.lock"

    def prepare(self) -> None:
        """Create the folder and make sure that it can be written to."""
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            probe = self.root / f".write-test-{os.getpid()}"
            probe.write_bytes(b"")
            probe.unlink()
        except OSError as error:
            who = f"user {os.getuid()}, group {os.getgid()}" if hasattr(os, "getuid") else "you"
            raise ConfigError(
                f"The data folder {self.root} cannot be written to by {who} "
                f"({error.strerror}). Change the owner of the folder, or set PUID and PGID "
                "to its owner when you use Docker."
            ) from error


@dataclass(frozen=True)
class Config:
    folder: Folder
    host: str
    port: int


def load(data: str | None = None, host: str | None = None, port: int | None = None) -> Config:
    raw_port = port if port is not None else os.environ.get("BLUTBILD_PORT") or DEFAULT_PORT
    try:
        number = int(raw_port)
    except ValueError:
        number = 0
    if not 1 <= number <= 65535:
        raise ConfigError(f"BLUTBILD_PORT is not a port number: {raw_port}")
    chosen = data or os.environ.get("BLUTBILD_DATA")
    root = Path(chosen).expanduser().resolve() if chosen else default_data_folder()
    return Config(Folder(root), host or os.environ.get("BLUTBILD_HOST") or "127.0.0.1", number)
