"""Each server's output: its current log and the one before it, in the state folder.

Servers write to their log themselves, so nothing of `preview` runs to keep it small. `start` and
`cleanup` trim one that is over the limit.
"""

import os
import time
from collections.abc import Callable, Collection, Iterator
from io import FileIO
from pathlib import Path

from preview import settings
from preview.errors import PreviewError

LIMIT = 20 * 1024 * 1024  # bytes. A log over it is trimmed to its last half.
BLOCK = 64 * 1024
POLL = 0.2  # seconds between two looks at a log that is followed


def folder(state_dir: Path) -> Path:
    return state_dir / "logs"


def of(state_dir: Path, preview_id: str) -> tuple[Path, Path]:
    """A preview's current log and the one before it. IDs contain no dots."""
    return (
        folder(state_dir) / f"{preview_id}.log",
        folder(state_dir) / f"{preview_id}.previous.log",
    )


def rotate(state_dir: Path, preview_id: str) -> None:
    """Keep the current log as the previous one, before a new server writes its own."""
    current, previous = of(state_dir, preview_id)
    try:
        current.replace(previous)
    except FileNotFoundError:
        return
    except OSError as error:
        raise PreviewError(f"Can't write the log {current}: {error.strerror}") from error
    trim(previous)


def is_over_limit(log: Path) -> bool:
    try:
        return log.stat().st_size > LIMIT
    except FileNotFoundError:
        return False


def trim(log: Path) -> None:
    """Cut a log that is over the limit down to its last lines, also while a server writes to it.

    The end is copied to the start of the same file, which is then cut off, because the server
    keeps its file open. It appends, so it goes on at the new end. What it writes between the last
    copy and the cut is lost.
    """
    if not is_over_limit(log):
        return
    keep = LIMIT // 2
    try:
        descriptor = os.open(log, os.O_RDWR)
        try:
            start = os.fstat(descriptor).st_size - keep
            # Start with a whole line, unless that leaves nothing of a very long one.
            line_end = os.pread(descriptor, keep, start - 1).find(b"\n")
            if line_end >= 0:
                start += line_end
            copied = 0
            while chunk := os.pread(descriptor, BLOCK, start + copied):
                copied += os.pwrite(descriptor, chunk, copied)
            os.ftruncate(descriptor, copied)
        finally:
            os.close(descriptor)
    except OSError as error:
        raise PreviewError(f"Can't trim the log {log}: {error.strerror}") from error


def delete(log: Path) -> None:
    try:
        log.unlink(missing_ok=True)
    except OSError as error:
        raise PreviewError(f"Can't delete the log {log}: {error.strerror}") from error


def read(
    log: Path, count: int, follow: bool, secrets: Callable[[], Collection[str]]
) -> Iterator[str]:
    """The last lines of a log and, with `follow`, every new one. Each text holds whole lines.

    Secrets are masked. They are asked for again when a new server starts, which may have others.
    """
    hidden = set(secrets())

    def masked(lines: list[bytes]) -> Iterator[str]:
        if lines:
            yield settings.mask(b"\n".join(lines).decode(errors="replace"), hidden)

    file = _open(log)
    try:
        *lines, rest = _end_of(file, count).split(b"\n")
        if rest and not follow:
            lines.append(rest)
        yield from masked(lines[max(len(lines) - count, 0) :])
        while follow:
            # Look before reading: what the old server wrote until then is still read below.
            replaced = _is_replaced(log, file)
            if os.fstat(file.fileno()).st_size < file.tell():
                # Trimmed. What is left was printed before, except for an unfinished last line.
                rest = _end_of(file, 0).rpartition(b"\n")[2]
            # A line is printed once it is whole: half a secret wouldn't be recognised.
            *lines, rest = (rest + file.read()).split(b"\n")
            if replaced and rest:
                lines.append(rest)
            yield from masked(lines)
            if replaced:
                file.close()
                file = _open(log)
                rest = b""
                hidden |= set(secrets())
            else:
                time.sleep(POLL)
    finally:
        file.close()


def _open(log: Path) -> FileIO:
    try:
        return FileIO(log)
    except FileNotFoundError:
        raise PreviewError(f"There is no log at {log}. `preview start` begins a new one.") from None
    except OSError as error:
        raise PreviewError(f"Can't read the log {log}: {error.strerror}") from error


def _end_of(file: FileIO, count: int) -> bytes:
    """The end of a file with at least this many whole lines, if it has them.

    Leaves the position at the end of what was read.
    """
    end = file.seek(0, os.SEEK_END)
    size = BLOCK
    while True:
        start = file.seek(max(end - size, 0))
        data = file.read(end - start)
        if start == 0 or data.count(b"\n") > count:
            return data
        size *= 4


def _is_replaced(log: Path, file: FileIO) -> bool:
    """Whether the log is another file by now. While there is none, a new one may still come."""
    try:
        return not os.path.samestat(log.stat(), os.fstat(file.fileno()))
    except FileNotFoundError:
        return False
