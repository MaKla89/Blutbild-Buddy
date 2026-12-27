"""SQLite in write-ahead mode, and the upgrade at start."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session

from blutbild_buddy.config import ConfigError, Folder


def make_engine(database: Path) -> Engine:
    engine = create_engine(
        f"sqlite:///{database}",
        connect_args={"check_same_thread": False, "timeout": 10},
        pool_size=4,
        max_overflow=8,
        hide_parameters=True,  # an error in the log must not contain health data
    )

    @event.listens_for(engine, "connect")
    def _connect(connection, _record):
        # The app starts transactions itself, see below.
        connection.isolation_level = None
        for pragma in (
            "journal_mode=WAL",
            "synchronous=FULL",
            "foreign_keys=ON",
            "secure_delete=ON",
            "cache_size=-4000",
        ):
            connection.execute(f"PRAGMA {pragma}")

    @event.listens_for(engine, "begin")
    def _begin(connection):
        # A writer takes the lock before it reads. Two admins who act at the same
        # moment can then never decide on the same outdated state.
        write = connection.get_execution_options().get("write", False)
        connection.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")

    return engine


class Database:
    def __init__(self, folder: Folder):
        self.folder = folder
        self.engine = make_engine(folder.database)
        self._writer = self.engine.execution_options(write=True)

    @contextmanager
    def read(self) -> Iterator[Session]:
        with Session(self.engine, expire_on_commit=False) as session:
            yield session

    @contextmanager
    def write(self) -> Iterator[Session]:
        """Nothing is kept unless the block calls commit()."""
        with Session(self._writer, expire_on_commit=False) as session:
            yield session

    def close(self) -> None:
        self.engine.dispose()


def _alembic(database: Path):
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", "blutbild_buddy:migrations")
    config.attributes["database"] = database
    return config


def current_revision(database: Path) -> str | None:
    if not database.exists():
        return None
    connection = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)
    try:
        row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
    except sqlite3.OperationalError:
        return None
    finally:
        connection.close()
    return row[0] if row else None


def known_revisions() -> list[str]:
    """Newest first."""
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(_alembic(Path()))
    return [revision.revision for revision in script.walk_revisions()]


def migrate(database: Path) -> None:
    from alembic import command

    command.upgrade(_alembic(database), "head")


def upgrade(folder: Folder) -> None:
    """Bring the database to this version, after saving a copy of the old one."""
    from blutbild_buddy import backup

    known = known_revisions()
    current = current_revision(folder.database)
    if current == known[0]:
        return
    if current is not None and current not in known:
        raise ConfigError(
            "The database was written by a newer version of Blutbild-Buddy. "
            "Install that version again, or restore an older backup."
        )
    if current is not None:
        backup.create(folder, label="before-upgrade", reports=False)
    migrate(folder.database)
    folder.database.chmod(0o600)
