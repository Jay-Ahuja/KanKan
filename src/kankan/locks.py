"""Locks between `kankan` commands that run at the same moment.

Each lock is a file in the state folder. The command that holds it is the only one that sets it,
and macOS clears it when that command ends, however it ends. A second one waits. The files are
never deleted: a waiting command would then hold a lock on a file that nobody else sees.
"""

import fcntl
import hashlib
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from kankan.errors import PreviewError


def name_for(worktree: str) -> str:
    """The lock that a command holds while it changes this worktree's preview."""
    return hashlib.sha256(worktree.encode()).hexdigest()


@contextmanager
def hold(state_dir: Path, name: str, waiting: str | None = None) -> Iterator[None]:
    """Hold a lock, after waiting for whoever has it. `waiting` is printed if that is needed."""
    with _opened(state_dir, name) as descriptor:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if waiting:
                print(f"kankan: {waiting}", file=sys.stderr, flush=True)
            fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield


@contextmanager
def is_free(state_dir: Path, name: str) -> Iterator[bool]:
    """Whether nobody holds a lock, without waiting. If so, nobody can until this ends."""
    with _opened(state_dir, name) as descriptor:
        try:
            # Shared, so that two commands that ask this at once don't take each other for a holder.
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
            free = True
        except BlockingIOError:
            free = False
        yield free


@contextmanager
def _opened(state_dir: Path, name: str) -> Iterator[int]:
    """The lock's file. Closing it lets go of the lock."""
    path = state_dir / "locks" / f"{name}.lock"
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Launched servers don't inherit the descriptor, so they can't keep the lock.
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as error:
        raise PreviewError(f"Can't lock {path}: {error.strerror}") from error
    try:
        yield descriptor
    finally:
        os.close(descriptor)
