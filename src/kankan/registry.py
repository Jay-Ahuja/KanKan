"""The registry: one SQLite file with one row per preview."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import astuple, dataclass, fields
from pathlib import Path
from typing import Literal

from kankan.errors import PreviewError

FILE_NAME = "registry.sqlite3"

State = Literal["starting", "running", "stopped"]

# One entry per schema version. Append; never edit an entry that has been released.
MIGRATIONS = [
    """
    CREATE TABLE previews (
        id TEXT PRIMARY KEY,
        worktree TEXT NOT NULL UNIQUE,
        repository_path TEXT NOT NULL,
        repository_name TEXT NOT NULL,
        branch TEXT NOT NULL,
        app_dir TEXT NOT NULL,
        framework TEXT NOT NULL,
        command TEXT NOT NULL,
        port INTEGER NOT NULL UNIQUE CHECK (port BETWEEN 3000 AND 3999),
        pid INTEGER,
        process_group INTEGER,
        process_started TEXT,
        state TEXT NOT NULL CHECK (state IN ('starting', 'running', 'stopped')),
        created_at TEXT NOT NULL,
        started_at TEXT
    )
    """,
]


@dataclass(frozen=True)
class Preview:
    """One registry row. Field names and order match the table's columns."""

    id: str
    worktree: str
    repository_path: str
    repository_name: str
    branch: str
    app_dir: str
    framework: str
    command: str
    port: int
    pid: int | None
    process_group: int | None
    process_started: str | None
    state: State
    created_at: str
    started_at: str | None

    @property
    def is_only_reserved(self) -> bool:
        """Whether it has its port, but no server on record yet.

        Either a start is at work on it, or that start was cut off. Only the worktree's lock tells
        which: a live start holds it. `was_cut_off` in statuses.py asks that.
        """
        return self.state == "starting" and self.pid is None


COLUMNS = ", ".join(field.name for field in fields(Preview))
PLACEHOLDERS = ", ".join("?" for _ in fields(Preview))
UPDATES = ", ".join(f"{field.name} = excluded.{field.name}" for field in fields(Preview))


class Registry:
    def __init__(self, connection: sqlite3.Connection, state_dir: Path) -> None:
        self._connection = connection
        self.state_dir = state_dir

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Keep other commands from writing, so that what is read here stays true until the end.

        They wait up to 10 seconds for it, so do nothing slow inside.
        """
        with _transaction(self._connection):
            yield

    def all(self) -> list[Preview]:
        rows = self._connection.execute(
            f"SELECT {COLUMNS} FROM previews ORDER BY repository_name, branch, id"  # noqa: S608 - fixed names
        )
        return [Preview(*row) for row in rows]

    def by_id(self, preview_id: str) -> Preview | None:
        return next((preview for preview in self.all() if preview.id == preview_id), None)

    def by_worktree(self, worktree: str) -> Preview | None:
        return next((preview for preview in self.all() if preview.worktree == worktree), None)

    def add(self, preview: Preview) -> None:
        self._connection.execute(
            f"INSERT INTO previews ({COLUMNS}) VALUES ({PLACEHOLDERS})",  # noqa: S608 - fixed names
            astuple(preview),
        )

    def save(self, preview: Preview) -> None:
        """Add a preview, or replace the one with the same ID."""
        self._connection.execute(
            f"INSERT INTO previews ({COLUMNS}) VALUES ({PLACEHOLDERS}) "  # noqa: S608 - fixed names
            f"ON CONFLICT (id) DO UPDATE SET {UPDATES}",
            astuple(preview),
        )

    def delete(self, preview_id: str) -> None:
        self._connection.execute("DELETE FROM previews WHERE id = ?", (preview_id,))


@contextmanager
def open_registry(state_dir: Path) -> Iterator[Registry]:
    """Open the registry, creating or upgrading it. Only this account can read it."""
    path = state_dir / FILE_NAME
    try:
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        state_dir.chmod(0o700)
        path.touch(mode=0o600)
        path.chmod(0o600)
        # isolation_level=None: transactions are always explicit.
        connection = sqlite3.connect(path, timeout=10, isolation_level=None)
    except (OSError, sqlite3.Error) as error:
        raise PreviewError(f"Can't open the registry at {path}: {error}") from error
    try:
        _migrate(connection)
        yield Registry(connection, state_dir)
    except sqlite3.DatabaseError as error:
        raise PreviewError(f"Can't use the registry at {path}: {error}") from error
    finally:
        connection.close()


def _migrate(connection: sqlite3.Connection) -> None:
    if _version(connection) == len(MIGRATIONS):
        return
    # Take the write lock, then look again: another process may have upgraded it meanwhile.
    with _transaction(connection):
        version = _version(connection)
        if version > len(MIGRATIONS):
            raise PreviewError(
                "The registry was written by a newer version of kankan. Install that version."
            )
        for migration in MIGRATIONS[version:]:
            connection.execute(migration)
        connection.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")


@contextmanager
def _transaction(connection: sqlite3.Connection) -> Iterator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise


def _version(connection: sqlite3.Connection) -> int:
    return int(connection.execute("PRAGMA user_version").fetchone()[0])
