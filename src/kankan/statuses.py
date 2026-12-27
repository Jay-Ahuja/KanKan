"""What a preview's status is now. It is worked out when asked, and nothing here changes anything.

The registry holds a state: what the last command recorded. The status also looks at the processes
on this Mac and at the worktree.
"""

from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from kankan import git, locks, processes
from kankan.processes import Identity, Process
from kankan.programs import TooSlowError
from kankan.registry import Preview, Registry

Status = Literal["starting", "running", "stopped", "crashed", "orphaned"]


@dataclass(frozen=True)
class Seen:
    """A preview as it is now, next to what the registry says."""

    preview: Preview
    status: Status
    branch: str
    memory: int | None  # of its whole process group, in bytes. None without a main process


def look(previews: Sequence[Preview]) -> list[Seen]:
    """Look once at the processes on this Mac, and at each preview's worktree."""
    now = processes.snapshot()
    alive = _alive(previews, now)
    # Each worktree takes a few runs of Git. Together they stay well under a second.
    with ThreadPoolExecutor(max_workers=8) as pool:
        branches = list(pool.map(_current_branch, previews))
    return [
        Seen(
            preview,
            "orphaned"
            if branch is None or (preview.id in alive and _is_replaced(preview))
            else state,
            branch or preview.branch,
            sum(p.memory for p in now if p.identity.group == preview.process_group)
            if preview.id in alive
            else None,
        )
        for preview, state, branch in zip(previews, _states(previews, now), branches, strict=True)
    ]


def of(preview: Preview) -> Status:
    [seen] = look([preview])
    return seen.status


def _current_branch(preview: Preview) -> str | None:
    """None if its worktree is gone."""
    path = Path(preview.worktree)
    try:
        return None if git.is_gone(path) else git.branch_at(path) or preview.branch
    except TooSlowError:
        return preview.branch  # the last known one. Nothing says that the worktree is gone.


def _is_replaced(preview: Preview) -> bool:
    """Whether a running server's worktree was deleted, and its path now has a newer folder.

    The server still works in the deleted one, so it isn't that of the new worktree.
    """
    try:
        created = Path(preview.worktree).stat().st_birthtime
    except OSError:
        return False  # unknown, and `cleanup` acts on the answer
    # Whole seconds, as in the record.
    moment = datetime.fromtimestamp(int(created), UTC).isoformat()
    return preview.process_started is not None and moment > preview.process_started


def _alive(previews: Iterable[Preview], now: Iterable[Process]) -> set[str]:
    """The IDs of the previews whose main process runs."""
    identities = {process.identity for process in now}
    return {preview.id for preview in previews if identity(preview) in identities}


def _states(previews: Sequence[Preview], now: Sequence[Process]) -> list[Status]:
    """Each preview's status, except that an orphaned one isn't recognised."""
    alive = _alive(previews, now)
    booted = processes.boot_time(now)

    def state(preview: Preview) -> Status:
        main = identity(preview)
        if main is None or preview.id in alive:
            return preview.state
        # A restart of the Mac ends every server, which is no crash.
        return "stopped" if main.started < booted else "crashed"

    return [state(preview) for preview in previews]


def active(previews: Sequence[Preview]) -> list[Preview]:
    """Those that take up a place under the cap."""
    states = _states(previews, processes.snapshot())
    return [
        preview
        for preview, state in zip(previews, states, strict=True)
        if state in ("starting", "running")
    ]


def was_cut_off(registry: Registry, preview: Preview) -> bool:
    """Whether a preview is recorded as starting without a server, and no start is at work on it."""
    with locks.is_free(registry.state_dir, locks.name_for(preview.worktree)) as free:
        # Read again: the start may have finished since.
        now = registry.by_worktree(preview.worktree) if free else None
        return now is not None and now.is_only_reserved


def identity(preview: Preview) -> Identity | None:
    """A preview's main process as recorded. None if none is on record."""
    if preview.pid is None or preview.process_group is None or preview.process_started is None:
        return None
    return Identity(preview.pid, preview.process_group, preview.process_started)
