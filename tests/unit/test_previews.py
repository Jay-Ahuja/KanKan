"""Start and stop with real processes, the stand-in Vite and the stand-in tailscale."""

import json
import os
import signal
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from kankan import ports, previews, processes, statuses, tailscale
from kankan.cli import _signals_as_interrupts, main
from kankan.errors import PreviewError
from kankan.git import Worktree
from kankan.registry import open_registry
from seed import add_preview
from tests.fixtures.tailscale import NAME, SERVE_STATUS, STATUS, add_entry, write_config
from tests.unit.conftest import rows, running

pytestmark = pytest.mark.usefixtures("servers")


@pytest.fixture
def bystander(tmp_path: Path) -> Iterator[subprocess.Popen[bytes]]:
    """A process that isn't a preview, leading a group of its own."""
    process = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
    yield process
    process.kill()
    process.wait()


def serve(config: Path) -> Any:
    return json.loads(config.read_text())["serve"]


def with_entry(port: int, target: str) -> Any:
    entries = json.loads(json.dumps(SERVE_STATUS))
    add_entry(entries, NAME, port, target)
    return entries


@pytest.mark.parametrize(
    "status",
    [
        STATUS | {"BackendState": "Stopped"},
        STATUS | {"Self": STATUS["Self"] | {"Online": False}},
    ],
)
def test_start_launches_nothing_while_tailscale_is_disconnected(
    worktree: Path, state: Path, tailscale_config: Path, status: dict[str, Any]
) -> None:
    write_config(tailscale_config, status=status)
    with pytest.raises(PreviewError, match="Tailscale is not connected"):
        previews.start(state)
    assert not (worktree / "server.pid").exists()
    assert rows(state) == []
    assert not (state / "logs").exists()
    # The same project does start once Tailscale is connected.
    write_config(tailscale_config)
    previews.start(state)
    assert running(worktree)
    # Stopping needs no connection.
    config = json.loads(tailscale_config.read_text())
    write_config(tailscale_config, status=status, serve=config["serve"])
    stopped = previews.stop(state)
    assert stopped is not None
    assert stopped.was == "running"
    assert not running(worktree)
    assert serve(tailscale_config) == SERVE_STATUS


def test_stop_never_signals_a_reused_pid(
    worktree: Path, state: Path, tailscale_config: Path, bystander: subprocess.Popen[bytes]
) -> None:
    write_config(tailscale_config, serve=with_entry(3100, "http://127.0.0.1:3100"))
    with open_registry(state) as registry:
        saved = add_preview(
            registry,
            worktree=str(worktree),
            state="running",
            pid=bystander.pid,
            process_group=bystander.pid,
            # Another time than the bystander's, and after this Mac's last restart.
            process_started="2099-01-01T09:00:00+00:00",
        )
    assert statuses.of(saved) == "crashed"
    stopped = previews.stop(state)
    assert stopped is not None
    assert stopped.was == "crashed"
    assert bystander.poll() is None
    assert serve(tailscale_config) == SERVE_STATUS
    assert rows(state) == [
        replace(saved, state="stopped", pid=None, process_group=None, process_started=None)
    ]


def test_an_entry_changed_by_someone_else_is_left_alone(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    started = previews.start(state).preview
    changed = with_entry(started.port, "http://127.0.0.1:9999")
    write_config(tailscale_config, serve=changed)
    with pytest.raises(PreviewError, match="someone else changed the Serve entry"):
        previews.start(state)
    assert running(worktree)
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))
    assert main(["stop"]) == 0
    output = capsys.readouterr()
    assert output.out == f"Stopped {started.id}.\n"
    assert "warning: The Serve entry on port" in output.err
    assert serve(tailscale_config) == changed
    # The port now leads elsewhere, so the next start moves to another one.
    assert previews.start(state).preview.port != started.port
    previews.stop(state)


def test_start_restores_a_running_previews_missing_entry(
    worktree: Path, state: Path, tailscale_config: Path
) -> None:
    started = previews.start(state)
    added = serve(tailscale_config)
    write_config(tailscale_config)
    assert previews.start(state) == replace(started, already_running=True)
    assert serve(tailscale_config) == added
    # Stop has nothing to warn about when the entry is already gone.
    write_config(tailscale_config)
    stopped = previews.stop(state)
    assert stopped is not None
    assert (stopped.was, stopped.warning) == ("running", None)


def test_a_failed_removal_is_kept_for_the_next_stop(
    worktree: Path, state: Path, tailscale_config: Path
) -> None:
    started = previews.start(state).preview
    config = json.loads(tailscale_config.read_text())
    write_config(tailscale_config, serve=config["serve"], serve_fails=True)
    with pytest.raises(PreviewError, match=f"(?s)could not be removed.*kankan stop {started.id}"):
        previews.stop(state)
    assert not running(worktree)
    assert rows(state) == [started]
    write_config(tailscale_config, serve=config["serve"])
    assert previews.stop(state) is not None
    assert serve(tailscale_config) == SERVE_STATUS
    assert rows(state)[0].state == "stopped"


def test_processes_that_cannot_be_proven_ours_are_reported_by_stop_and_start(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    servers: list[subprocess.Popen[bytes]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = previews.start(state).preview
    # A child outlives the main process, and its working folder can't be read.
    servers[0].kill()
    servers[0].wait()
    child = (worktree / "child.pid").read_text()
    for command in (previews.stop, previews.start):
        with monkeypatch.context() as patch:
            patch.setattr(processes, "_working_folders", lambda _pids: {})
            with pytest.raises(PreviewError, match=f"left alone: {child}"):
                command(state)
        assert running(worktree, "child.pid")
        # Its URL is gone all the same, and the record stays for another try.
        assert serve(tailscale_config) == SERVE_STATUS
        assert rows(state) == [started]
    assert len(servers) == 1
    previews.stop(state)
    assert not running(worktree, "child.pid")


def test_a_server_that_never_answers_is_stopped(
    worktree: Path, state: Path, tailscale_config: Path
) -> None:
    (worktree / "mode").write_text("silent")
    with pytest.raises(PreviewError) as failure:
        previews.start(state, ready_timeout=1)
    [row] = rows(state)
    assert f"Nothing answered on 127.0.0.1:{row.port} within 1 seconds" in str(failure.value)
    assert "Last log lines:\nstand-in vite: starting" in str(failure.value)
    assert (row.state, row.pid) == ("stopped", None)
    assert not running(worktree)
    assert not running(worktree, "child.pid")
    assert serve(tailscale_config) == SERVE_STATUS


def test_a_failed_undo_is_reported_with_the_first_failure(
    worktree: Path, state: Path, tailscale_config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(port: int) -> None:
        raise PreviewError("no Tailscale")

    monkeypatch.setattr(tailscale, "remove_entry", refuse)
    (worktree / "mode").write_text("exits")
    with pytest.raises(PreviewError, match=r"(?s)ended with exit code 1.*too.*no Tailscale"):
        previews.start(state, ready_timeout=5)
    assert statuses.of(rows(state)[0]) == "crashed"


def test_a_failed_undo_after_an_interruption_is_reported_too(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def interrupt(*_args: object) -> None:
        raise KeyboardInterrupt

    def refuse(port: int) -> None:
        raise PreviewError("no Tailscale")

    monkeypatch.setattr(previews, "_wait_until_ready", interrupt)
    monkeypatch.setattr(tailscale, "remove_entry", refuse)
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))
    handlers = [signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGHUP)]
    assert main(["start"]) == 130
    assert handlers == [signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGHUP)]
    error = capsys.readouterr().err
    assert error.startswith("kankan: Interrupted.\nUndoing the start failed too.")
    assert "no Tailscale" in error
    assert "Run `kankan stop" in error


def test_an_ignored_hangup_stays_ignored_during_a_start() -> None:
    def interrupted_by(number: signal.Signals) -> bool:
        try:
            with _signals_as_interrupts():
                os.kill(os.getpid(), number)
        except KeyboardInterrupt:
            return True
        return False

    before = signal.signal(signal.SIGHUP, signal.SIG_IGN)  # what nohup does
    try:
        assert not interrupted_by(signal.SIGHUP)
        assert interrupted_by(signal.SIGTERM)
    finally:
        signal.signal(signal.SIGHUP, before)
    assert interrupted_by(signal.SIGHUP)


def test_an_entry_added_by_someone_else_during_a_start_is_left_alone(
    worktree: Path, state: Path, tailscale_config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wait = previews._wait_until_ready

    def wait_and_add(process: Any, port: int, timeout: float, path: str) -> None:
        wait(process, port, timeout, path)
        write_config(tailscale_config, serve=with_entry(port, "http://127.0.0.1:9999"))

    monkeypatch.setattr(previews, "_wait_until_ready", wait_and_add)
    with pytest.raises(PreviewError, match="someone else added a Serve entry"):
        previews.start(state)
    [row] = rows(state)
    assert row.state == "stopped"
    assert not running(worktree)
    assert serve(tailscale_config) == with_entry(row.port, "http://127.0.0.1:9999")


def test_a_log_that_cannot_be_written_is_reported(
    worktree: Path, state: Path, tailscale_config: Path
) -> None:
    state.mkdir()
    (state / "logs").touch()
    with pytest.raises(PreviewError, match="Can't write the log"):
        previews.start(state)
    assert not (worktree / "server.pid").exists()
    assert rows(state)[0].state == "stopped"


@pytest.mark.parametrize("cut_off", [False, True])
def test_a_server_that_could_not_be_recorded_is_ended_with_its_children(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    monkeypatch: pytest.MonkeyPatch,
    cut_off: bool,
) -> None:
    def find_nothing(_pid: int) -> None:
        # Its content, not just the file: that is empty for a moment.
        while not (worktree / "server.pid").exists() or not (worktree / "server.pid").read_text():
            pass
        if cut_off:
            raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(processes, "find", find_nothing)
        with pytest.raises(KeyboardInterrupt if cut_off else PreviewError):
            previews.start(state)
    assert not running(worktree)
    assert not running(worktree, "child.pid")
    assert rows(state)[0].state == "stopped"


@pytest.fixture
def unrecorded(worktree: Path, state: Path, tailscale_config: Path) -> Iterator[int]:
    """The PID of a server whose start was killed before it could record that PID."""

    def kill_this_start(_pid: int) -> None:
        while not (worktree / "server.pid").exists() or not (worktree / "server.pid").read_text():
            pass
        os.kill(os.getpid(), signal.SIGKILL)

    start = os.fork()
    if start == 0:
        try:
            processes.find = kill_this_start  # type: ignore[assignment]
            previews.start(state)
        finally:
            os._exit(1)  # never go on as a second pytest
    assert os.waitstatus_to_exitcode(os.waitpid(start, 0)[1]) == -signal.SIGKILL
    [row] = rows(state)
    assert (row.state, row.pid) == ("starting", None)
    server = int((worktree / "server.pid").read_text())
    try:
        deadline = time.monotonic() + 10
        while previews._answer(row.port, "/", 1) is None:
            assert time.monotonic() < deadline
        yield server
    finally:
        os.killpg(server, signal.SIGKILL)


@pytest.mark.parametrize(
    "command", [["stop"], ["cleanup", "--dry-run"], ["cleanup"], ["start"], ["restart"]]
)
def test_a_server_that_a_killed_start_left_unrecorded_is_named_but_not_signalled(
    worktree: Path,
    state: Path,
    unrecorded: int,
    servers: list[subprocess.Popen[bytes]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
) -> None:
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))
    [before] = rows(state)
    assert main(command) == 0
    output = capsys.readouterr()
    assert f"PID {unrecorded} listens on its port {before.port}" in output.err
    assert "had already ended" not in output.out
    if command == ["stop"]:
        assert output.out == (
            f"The start of {before.id} was cut off before a server was recorded, "
            "so nothing was signalled.\n"
        )
    assert processes.find(unrecorded) is not None
    [after] = rows(state)
    if servers:  # a new one was started, on another port
        assert after.state == "running"
        assert after.port != before.port
        previews.stop(state)
    else:
        assert after.state == ("starting" if "--dry-run" in command else "stopped")


def test_stopping_a_cut_off_start_without_a_server_names_no_process(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))
    with open_registry(state) as registry:
        add_preview(registry, worktree=str(worktree), state="starting")
    assert main(["stop"]) == 0
    output = capsys.readouterr()
    assert "was cut off before a server was recorded" in output.out
    assert output.err == ""
    assert rows(state)[0].state == "stopped"


def test_list_works_without_tailscale_and_warns_about_urls(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    started = previews.start(state)
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))
    assert main(["list"]) == 0
    assert started.url in capsys.readouterr().out
    with monkeypatch.context() as patch:
        patch.setenv("PATH", "/usr/bin:/bin")
        assert main(["list"]) == 0
    output = capsys.readouterr()
    assert started.preview.id in output.out
    assert started.url not in output.out
    assert "warning: No URLs shown. Can't find the tailscale command" in output.err
    previews.stop(state)


def test_ids_are_readable_stable_and_unique() -> None:
    worktree = Worktree(Path("/w/cart"), Path("/p/My Shop"), "My Shop", "Feature/Cart_2")
    first = previews._new_id(worktree, set())
    assert first.startswith("my-shop-feature-cart-2-")
    assert previews._new_id(worktree, set()) == first
    second = previews._new_id(worktree, {first})
    assert second.startswith(first)
    assert len(second) == len(first) + 1
    assert previews._new_id(replace(worktree, path=Path("/w/other")), set()) != first
    assert not previews._new_id(replace(worktree, repository_name="店"), set()).startswith("-")


@pytest.mark.parametrize(
    ("way", "reason"), [("fails", "unknown service"), ("hangs", "within 2 seconds")]
)
def test_a_start_whose_listeners_cannot_be_checked_is_undone_and_says_why(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    servers: list[subprocess.Popen[bytes]],
    misbehaving: Callable[[str, str], None],
    way: str,
    reason: str,
) -> None:
    misbehaving("lsof", way)
    with pytest.raises(PreviewError) as failure:
        previews.start(state)
    [process] = servers  # it tried no other port
    [row] = rows(state)
    message = str(failure.value)
    assert "Another program" not in message
    assert f"Can't tell whether it left a server on port {row.port} in the background" in message
    assert message.count(reason) == 2
    assert "Last log lines:" in message
    assert not running(worktree)
    assert process.poll() is not None
    assert row.state == "stopped"


def test_a_cut_off_start_is_not_forgotten_while_lsof_cannot_tell(
    worktree: Path,
    state: Path,
    unrecorded: int,
    misbehaving: Callable[[str, str], None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))
    [before] = rows(state)
    lsof = processes.LSOF
    misbehaving("lsof", "fails")
    for command in (["stop"], ["cleanup", "--dry-run"], ["cleanup"], ["start"], ["restart"]):
        assert main(command) == 1
        assert "unknown service" in capsys.readouterr().err
        assert rows(state) == [before]
    monkeypatch.setattr(processes, "LSOF", lsof)
    assert main(["stop"]) == 0
    assert f"PID {unrecorded} listens" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["stop", "start"])
def test_a_cut_off_start_is_not_forgotten_when_its_entry_cannot_be_removed(
    worktree: Path,
    state: Path,
    unrecorded: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))
    [before] = rows(state)

    def fail(_port: int) -> None:
        raise PreviewError("no answer")

    with monkeypatch.context() as patch:
        patch.setattr(tailscale, "remove_entry", fail)
        assert main([command]) == 1
    error = capsys.readouterr().err
    assert f"The Serve entry on port {before.port} could not be removed. no answer" in error
    assert f"PID {unrecorded} listens on its port {before.port}" in error
    # So the retry that it suggests has something to work on.
    assert rows(state) == [before]
    assert main(["stop"]) == 0
    assert f"PID {unrecorded} listens" in capsys.readouterr().err


@pytest.mark.parametrize("step", ["reserve", "launch"])
def test_a_start_that_fails_still_names_the_server_of_the_cut_off_one_before(
    worktree: Path,
    state: Path,
    unrecorded: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    step: str,
) -> None:
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))
    if step == "reserve":
        monkeypatch.setattr(ports, "PORTS", range(rows(state)[0].port, rows(state)[0].port + 1))
        expected = "Every port from"
    else:
        (worktree / "node_modules" / ".bin" / "vite").write_text("#!/bin/sh\nexit 3\n")
        expected = "ended with exit code 3"
    assert main(["start"]) == 1
    error = capsys.readouterr().err
    assert expected in error
    assert f"PID {unrecorded} listens on its port" in error
    assert rows(state)[0].state == "stopped"


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
@pytest.mark.parametrize("lsof", ["works", "fails"])
def test_a_cut_off_start_is_not_forgotten_by_one_that_is_interrupted_while_it_looks(
    worktree: Path,
    state: Path,
    unrecorded: int,
    misbehaving: Callable[[str, str], None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    number: signal.Signals,
    lsof: str,
) -> None:
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))
    [before] = rows(state)
    look = processes.left_listening

    def interrupt_and_look(*args: Any) -> list[int]:
        os.kill(os.getpid(), number)
        return look(*args)

    with monkeypatch.context() as patch:
        patch.setattr(processes, "left_listening", interrupt_and_look)
        program = processes.LSOF
        if lsof == "fails":
            misbehaving("lsof", "fails")
        assert main(["start"]) == 130
    monkeypatch.setattr(processes, "LSOF", program)
    assert "Interrupted" in capsys.readouterr().err
    assert rows(state) == [before]
    assert main(["stop"]) == 0
    assert f"PID {unrecorded} listens" in capsys.readouterr().err
