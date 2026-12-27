"""Launching a server, proving that a process is ours, and ending it.

Nothing is signalled unless it is proven ours (spec decisions 17 and 24).
"""

import contextlib
import os
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from kankan import programs
from kankan.errors import PreviewError

PS = "/bin/ps"
LSOF = "/usr/sbin/lsof"
# How long a group gets to end after TERM, and then after KILL.
TERM_TIMEOUT = 10.0
KILL_TIMEOUT = 5.0


@dataclass(frozen=True)
class Identity:
    """What the registry records about a server's main process. All three must match."""

    pid: int
    group: int
    started: str  # ISO 8601, UTC, whole seconds: sorts by time


@dataclass(frozen=True)
class Process:
    identity: Identity
    user: int
    memory: int  # resident, in bytes


def launch(
    command: Sequence[str], folder: Path, env: Mapping[str, str], log: Path
) -> subprocess.Popen[bytes]:
    """Start a server in its own session, so that it outlives this terminal."""
    try:
        log.parent.mkdir(mode=0o700, exist_ok=True)
        # A new file, never an emptied one: whoever follows the log takes that for a trimmed one.
        log.unlink(missing_ok=True)
        descriptor = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND, 0o600)
    except OSError as error:
        raise PreviewError(f"Can't write the log {log}: {error.strerror}") from error
    try:
        return subprocess.Popen(
            command,
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=descriptor,
            stderr=descriptor,
            start_new_session=True,
        )
    except OSError as error:
        raise PreviewError(f"Can't run {command[0]}: {error.strerror}") from error
    finally:
        os.close(descriptor)


def snapshot() -> list[Process]:
    """Every process on this Mac, without those that have ended but were not collected yet."""
    result = programs.run(
        [PS, "-axo", "pid=,pgid=,uid=,rss=,stat=,lstart="],
        # Start times are printed in the local language and time zone. Fix both.
        env={"LC_ALL": "C", "TZ": "UTC"},
    )
    if result.returncode != 0:
        raise PreviewError(f"Can't list processes: {result.stderr.strip()}")
    processes = []
    for line in result.stdout.splitlines():
        pid, group, user, kilobytes, status, started = line.split(None, 5)
        if status.startswith("Z"):
            continue
        moment = datetime.strptime(started.strip(), "%a %b %d %H:%M:%S %Y").replace(tzinfo=UTC)
        identity = Identity(int(pid), int(group), moment.isoformat())
        processes.append(Process(identity, int(user), int(kilobytes) * 1024))
    return processes


def boot_time(processes: Sequence[Process]) -> str:
    """When this Mac started, written like Identity.started: its first process is as old."""
    return min(process.identity.started for process in processes)


def find(pid: int) -> Identity | None:
    return next((p.identity for p in snapshot() if p.identity.pid == pid), None)


def remains(identity: Identity, worktree: Path) -> bool:
    """Whether a server's process group still has processes, all of them proven ours.

    Fails when some can't be proven ours.
    """
    processes = snapshot()
    if identity.started < boot_time(processes):
        # The Mac restarted since. Whoever has its numbers now is someone else, even in the
        # same worktree.
        return False
    main = next((p.identity for p in processes if p.identity.pid == identity.pid), None)
    if main is not None:
        if main != identity:
            # The PID was reused. macOS never reuses one while its old group has members, so
            # nothing of ours is left.
            return False
    else:
        remaining = [p for p in processes if p.identity.group == identity.group]
        if not remaining:
            return False
        unproven = _unproven(remaining, identity, worktree)
        if unproven:
            raise PreviewError(
                "The main process is gone, and these processes of its group can't be proven to "
                f"belong to it, so they were left alone: {', '.join(map(str, unproven))}. "
                "Check them, and end them yourself if they are yours."
            )
    return True


def end_group(identity: Identity, worktree: Path) -> bool:
    """End a server's whole process group. False if it had already ended.

    Fails without signalling anything when processes remain that can't be proven ours.
    """
    if not remains(identity, worktree):
        return False
    # A group number can't be reused while the group has members, so KILL, which is only sent
    # while some remain, reaches the same group that TERM did.
    for number, timeout in ((signal.SIGTERM, TERM_TIMEOUT), (signal.SIGKILL, KILL_TIMEOUT)):
        _signal(identity.group, number)
        deadline = time.monotonic() + timeout
        while _has_members(identity.group):
            if time.monotonic() > deadline:
                break
            time.sleep(0.05)
        else:
            return True
    raise PreviewError(f"Process group {identity.group} is still running after KILL.")


def _unproven(remaining: Sequence[Process], identity: Identity, worktree: Path) -> list[int]:
    """PIDs of a group without its main process that don't pass every check of decision 24."""
    folders = _working_folders([p.identity.pid for p in remaining])
    unproven = [
        p.identity.pid
        for p in remaining
        if p.user != os.getuid()
        or p.identity.started < identity.started
        or not folders.get(p.identity.pid, Path("/")).is_relative_to(worktree)
    ]
    # One that ended meanwhile has no folder any more, and needs no proof.
    current = {p.identity.pid for p in snapshot()}
    return [pid for pid in unproven if pid in current]


def _working_folders(pids: Sequence[int]) -> dict[int, Path]:
    if not pids:
        return {}  # lsof would take an empty list for every process
    return {pid: Path(name) for pid, name in _lsof("-d", "cwd", "-p", ",".join(map(str, pids)))}


def listeners(group: int) -> set[tuple[str, int]]:
    """Every address and TCP port that a process group listens on. `*` means all addresses."""
    # Written as <address>:<port>, with IPv6 in brackets.
    names = [name for _, name in _lsof("-g", str(group), "-iTCP", "-sTCP:LISTEN")]
    pairs = [name.rpartition(":") for name in names]
    return {(address.strip("[]"), int(port)) for address, _, port in pairs}


def left_listening(port: int, moment: str, worktree: Path) -> list[int]:
    """Processes on a port that a server launched at this moment has probably left there.

    They started no earlier (`moment` is written like Identity.started), and work in the worktree
    or, as daemons do, in the root folder. This is a hint for the user, never proof enough to
    signal anything.
    """
    pids = {pid for pid, _ in _lsof(f"-iTCP:{port}", "-sTCP:LISTEN")}
    new = [p.identity.pid for p in snapshot() if p.identity.started >= moment]
    return sorted(
        pid
        for pid, folder in _working_folders([pid for pid in new if pid in pids]).items()
        if folder == Path("/") or folder.is_relative_to(worktree)
    )


def _lsof(*selection: str) -> list[tuple[int, str]]:
    """The open files that match all of the selection: the PID and the file's name for each."""
    result = programs.run(
        [LSOF, "-w", "-nP", "-a", *selection, "-Fpn"],
        env={"LC_CTYPE": "UTF-8"},  # otherwise it escapes other letters than ASCII
    )
    # It ends with 1 when it finds nothing, too, but then has nothing to say.
    if result.returncode not in (0, 1) or (result.returncode == 1 and result.stderr.strip()):
        reason = result.stderr.strip() or f"it ended with {result.returncode}"
        raise PreviewError(f"Can't look up with lsof what processes use: {reason}")
    files = []
    pid = 0
    # Fields come one to a line: p<pid>, f<descriptor>, n<name>.
    for line in result.stdout.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n"):
            files.append((pid, line[1:]))
    return files


def _has_members(group: int) -> bool:
    return any(p.identity.group == group for p in snapshot())


def _signal(group: int, number: signal.Signals) -> None:
    # It may have ended first (macOS says "not permitted" for a group of ended processes). If any
    # member really remains, the caller sees it and reports it.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(group, number)
