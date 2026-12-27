"""Real processes, `ps` and `lsof`. Only one that hangs or fails is faked."""

import contextlib
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from kankan import processes
from kankan.errors import PreviewError
from kankan.previews import _kill_unrecorded
from kankan.processes import Identity, end_group, find

Launch = Callable[[str, Path], tuple[subprocess.Popen[bytes], Identity]]


def is_running(identity: Identity) -> bool:
    return identity in {process.identity for process in processes.snapshot()}


@pytest.fixture
def launch(tmp_path: Path) -> Iterator[Launch]:
    """Launch a shell script as a server would be. Whatever is left ends with the test."""
    launched = []

    def run(script: str, folder: Path) -> tuple[subprocess.Popen[bytes], Identity]:
        process = processes.launch(
            ["/bin/sh", "-c", script], folder, os.environ, tmp_path / "logs" / "test.log"
        )
        launched.append(process)
        identity = find(process.pid)
        assert identity is not None
        return process, identity

    yield run
    for process in launched:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def leave_child_behind(launch: Launch, folder: Path) -> tuple[Identity, int]:
    """A group whose main process has ended while its child still runs."""
    script = "/bin/sleep 60 & echo $! > child; until [ -e release ]; do /bin/sleep 0.02; done"
    process, identity = launch(script, folder)
    (folder / "release").touch()
    process.wait(timeout=10)
    child = int((folder / "child").read_text())
    assert find(process.pid) is None
    assert find(child) is not None
    return identity, child


def test_a_process_is_ours_only_if_pid_start_time_and_group_all_match(
    launch: Launch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, identity = launch("exec /bin/sleep 60", tmp_path)
    assert identity.group == identity.pid
    assert is_running(identity)
    assert not is_running(replace(identity, started="2020-01-01T00:00:00+00:00"))
    assert not is_running(replace(identity, group=identity.group + 1))
    assert not is_running(replace(identity, pid=os.getpid()))
    # The recorded time doesn't depend on the settings of the terminal that asks.
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    assert is_running(identity)


@pytest.mark.parametrize(
    "difference", [{"started": "2020-01-01T00:00:00+00:00"}, {"group": 999_999}]
)
def test_a_reused_pid_is_never_signalled(
    launch: Launch, tmp_path: Path, difference: dict[str, str]
) -> None:
    process, identity = launch("exec /bin/sleep 60", tmp_path)
    assert end_group(replace(identity, **difference), tmp_path) is False  # type: ignore[arg-type]
    assert process.poll() is None
    assert is_running(identity)
    # The same call with the right identity does end it.
    assert end_group(identity, tmp_path) is True
    assert process.wait(timeout=5) == -signal.SIGTERM
    assert end_group(identity, tmp_path) is False


def test_a_group_that_ignores_term_is_killed(
    launch: Launch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(processes, "TERM_TIMEOUT", 0.3)
    process, identity = launch("trap '' TERM; echo up > up; /bin/sleep 60; /bin/sleep 60", tmp_path)
    wait_for(tmp_path / "up")
    assert end_group(identity, tmp_path) is True
    assert process.wait(timeout=5) == -signal.SIGKILL


def test_a_group_that_survives_kill_is_reported(
    launch: Launch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(processes, "TERM_TIMEOUT", 0.1)
    monkeypatch.setattr(processes, "KILL_TIMEOUT", 0.1)
    sent: list[int] = []
    monkeypatch.setattr(processes, "_signal", lambda _group, number: sent.append(number))
    _, identity = launch("exec /bin/sleep 60", tmp_path)
    with pytest.raises(PreviewError, match="still running after KILL"):
        end_group(identity, tmp_path)
    assert sent == [signal.SIGTERM, signal.SIGKILL]


def test_children_left_behind_in_the_worktree_are_ended(launch: Launch, tmp_path: Path) -> None:
    worktree = tmp_path / "wörktree"
    worktree.mkdir()
    identity, child = leave_child_behind(launch, worktree)
    assert end_group(identity, worktree) is True
    assert find(child) is None


def test_after_a_restart_of_the_mac_a_group_with_the_same_number_is_someone_elses(
    launch: Launch, tmp_path: Path
) -> None:
    # Everything decision 24 asks for is true of this child, except that its group is a new one.
    identity, child = leave_child_behind(launch, tmp_path)
    before_the_restart = replace(identity, started="2020-01-01T00:00:00+00:00")
    assert end_group(before_the_restart, tmp_path) is False
    assert find(child) is not None
    assert end_group(identity, tmp_path) is True
    assert find(child) is None


def test_children_whose_worktree_was_deleted_can_still_be_ended(
    launch: Launch, tmp_path: Path
) -> None:
    worktree = tmp_path.resolve() / "worktree"
    worktree.mkdir()
    identity, child = leave_child_behind(launch, worktree)
    shutil.rmtree(worktree)
    assert end_group(identity, worktree) is True
    assert find(child) is None


@pytest.mark.parametrize("reason", ["folder", "start time", "account"])
def test_children_that_are_not_proven_ours_are_only_reported(
    launch: Launch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    folder = tmp_path.resolve() / "worktree"
    folder.mkdir()
    identity, child = leave_child_behind(launch, folder)
    recorded, worktree = identity, folder
    if reason == "folder":
        worktree = tmp_path.resolve() / "work"  # the start of the name matches, the folder doesn't
    elif reason == "start time":
        recorded = replace(identity, started="2099-01-01T00:00:00+00:00")
    else:
        monkeypatch.setattr(os, "getuid", lambda: 0)
    with pytest.raises(PreviewError, match=f"left alone: {child}"):
        end_group(recorded, worktree)
    assert find(child) is not None
    monkeypatch.undo()
    assert end_group(identity, folder) is True


def test_a_child_that_ends_during_the_check_needs_no_proof(
    launch: Launch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity, child = leave_child_behind(launch, tmp_path)

    def end_child(_pids: object) -> dict[int, Path]:
        os.kill(child, signal.SIGKILL)
        while find(child):
            time.sleep(0.02)
        return {}

    monkeypatch.setattr(processes, "_working_folders", end_child)
    end_group(identity, tmp_path)
    assert find(child) is None


def test_a_group_that_ended_just_before_the_signal_is_no_failure(
    launch: Launch, tmp_path: Path
) -> None:
    process, _ = launch("until [ -e release ]; do /bin/sleep 0.02; done; exit 3", tmp_path)
    (tmp_path / "release").touch()
    deadline = time.monotonic() + 5
    while find(process.pid):
        assert time.monotonic() < deadline, "an ended process still counts as running"
        time.sleep(0.02)
    # Ended but not collected: macOS refuses the signal.
    with pytest.raises(PermissionError):
        os.killpg(process.pid, signal.SIGTERM)
    processes._signal(process.pid, signal.SIGTERM)
    assert _kill_unrecorded(process) == 3
    # Collected: the group is gone altogether.
    with pytest.raises(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    processes._signal(process.pid, signal.SIGTERM)


LISTEN = """
import pathlib, socket, subprocess, sys
sockets = [
    socket.create_server((sys.argv[1], 0), family=socket.AF_INET),
    socket.create_server(("127.0.0.1", 0)),
    socket.create_server(("::1", 0), family=socket.AF_INET6),
]
ports = " ".join(str(s.getsockname()[1]) for s in sockets)
# The first socket is held by a child only, as by a server that reloads itself.
child = subprocess.Popen(["/bin/sleep", "60"], pass_fds=[sockets[0].fileno()])
sockets[0].close()
pathlib.Path("new").write_text(ports)
pathlib.Path("new").rename("ports")
child.wait()
"""


def test_listeners_are_those_of_the_whole_group_and_no_one_else(
    launch: Launch, tmp_path: Path
) -> None:
    everywhere = "0.0.0.0"  # noqa: S104 - nothing accepts, and it ends with the test
    script = shlex.join([sys.executable, "-c", LISTEN, everywhere])
    _, identity = launch(f"exec {script}", tmp_path)
    _, other = launch("exec /bin/sleep 60", tmp_path)
    wait_for(tmp_path / "ports")
    first, second, third = map(int, (tmp_path / "ports").read_text().split())
    assert processes.listeners(identity.group) == {
        ("*", first),
        ("127.0.0.1", second),
        ("::1", third),
    }
    assert processes.listeners(other.group) == set()


@pytest.mark.parametrize(
    ("way", "reason"),
    [("fails", "unknown service"), ("hangs", "within 2 seconds"), ("is killed", "ended with -9")],
)
def test_an_lsof_that_cannot_tell_is_never_taken_for_nothing_found(
    launch: Launch,
    tmp_path: Path,
    misbehaving: Callable[[str, str], None],
    monkeypatch: pytest.MonkeyPatch,
    way: str,
    reason: str,
) -> None:
    identity, child = leave_child_behind(launch, tmp_path)
    # The real one finds nothing here, which is no failure.
    assert processes.listeners(identity.group) == set()
    assert processes.left_listening(1, identity.started, tmp_path) == []
    misbehaving("lsof", way)
    with pytest.raises(PreviewError, match=reason):
        processes.listeners(identity.group)
    with pytest.raises(PreviewError, match=reason):
        processes.left_listening(1, identity.started, tmp_path)
    with pytest.raises(PreviewError, match=reason):
        end_group(identity, tmp_path)
    assert find(child) is not None
    monkeypatch.undo()
    assert end_group(identity, tmp_path) is True


def test_a_ps_that_hangs_after_term_is_no_proof_that_the_server_ended(
    launch: Launch,
    tmp_path: Path,
    misbehaving: Callable[[str, str], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, identity = launch("trap '' TERM; echo up > up; /bin/sleep 60; /bin/sleep 60", tmp_path)
    wait_for(tmp_path / "up")
    send = processes._signal

    def send_then_hang(group: int, number: signal.Signals) -> None:
        send(group, number)
        misbehaving("ps", "hangs")

    monkeypatch.setattr(processes, "_signal", send_then_hang)
    with pytest.raises(PreviewError, match="didn't answer within"):
        end_group(identity, tmp_path)
    monkeypatch.undo()
    assert is_running(identity)


def test_a_program_that_cannot_run_is_reported(tmp_path: Path) -> None:
    with pytest.raises(PreviewError, match="Can't run /missing/program: No such file"):
        processes.launch(["/missing/program"], tmp_path, os.environ, tmp_path / "logs" / "a.log")


def wait_for(path: Path) -> None:
    deadline = time.monotonic() + 5
    while not path.exists():
        assert time.monotonic() < deadline, f"{path} never appeared"
        time.sleep(0.02)
