"""Locks between `preview` commands that run at the same moment.

Each lock is a file in the state folder. The command that holds it is the only one that sets it,
and macOS clears it when that command ends, however it ends. A second one waits. The files are
never deleted: a waiting command would then hold a lock on a file that nobody else sees.
"""

import fcntl
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from preview.errors import PreviewError


@contextmanager
def hold(state_dir: Path, name: str, waiting: str | None = None) -> Iterator[None]:
    """Hold a lock, after waiting for whoever has it. `waiting` is printed if that is needed."""
    path = state_dir / "locks" / f"{name}.lock"
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Launched servers don't inherit the descriptor, so they can't keep the lock.
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as error:
        raise PreviewError(f"Can't lock {path}: {error.strerror}") from error
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if waiting:
                print(f"preview: {waiting}", file=sys.stderr, flush=True)
            fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)
