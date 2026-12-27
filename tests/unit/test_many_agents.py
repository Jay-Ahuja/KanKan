"""Several previews at once: ports, the cap, restart, and a port taken by someone else."""

import contextlib
import json
import os
import re
import signal
import socket
import subprocess
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from kankan import ports, previews, processes, statuses, tailscale
from kankan.cli import main
from kankan.errors import PreviewError
from kankan.frameworks import App
from kankan.git import Worktree
from kankan.registry import Preview, open_registry
from seed import add_preview
from tests.fixtures.projects import add_worktree, git
from tests.fixtures.tailscale import NAME, SERVE_STATUS, STATUS, add_entry, write_config
from tests.fixtures.vite import Handler, Server
from tests.unit.conftest import rows, running

pytestmark = pytest.mark.usefixtures("tailscale_config", "servers")

APP = App("vite", "vite")
TAILNET = tailscale.Tailnet(NAME, ())


@pytest.fixture
def other(tmp_path: Path, worktree: Path) -> Path:
    """A second worktree of the same repository."""
    return add_worktree(tmp_path / "shop", tmp_path / "search", "search")


@pytest.fixture
def cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[int], None]:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    path = tmp_path / "home" / ".config" / "kankan" / "config.toml"
    path.parent.mkdir(parents=True)

    def write(number: int) -> None:
        path.write_text(f"max_running = {number}\n")

    return write


def pid(worktree: Path) -> str:
    return (worktree / "server.pid").read_text()


def reserve_at_once(state: Path, count: int, first: int = 0) -> list[int | PreviewError]:
    """Reserve ports for this many worktrees at the same moment. Each uses its own connection."""
    together = threading.Barrier(count)

    def reserve(number: int) -> int | PreviewError:
        worktree = Worktree(Path(f"/w/{number}"), Path("/p/shop"), "shop", f"branch-{number}")
        with open_registry(state) as registry:
            together.wait(timeout=10)
            try:
                return previews._reserve(registry, worktree, APP, None, TAILNET).port
            except PreviewError as error:
                return error

    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(reserve, range(first, first + count)))


def test_twenty_reservations_at_once_get_twenty_free_ports(
    state: Path, tailscale_config: Path, cap: Callable[[int], None]
) -> None:
    cap(20)
    busy = ports.pick(None, set(), [])
    registered = ports.pick(None, {busy}, [])
    configured = ports.pick(None, {busy, registered}, [])
    with open_registry(state) as registry:
        add_preview(registry, port=registered)
    serve = json.loads(json.dumps(SERVE_STATUS))
    add_entry(serve, NAME, configured, "http://127.0.0.1:9999")
    write_config(tailscale_config, serve=serve)
    with socket.create_server(("127.0.0.1", busy)):
        reserved = reserve_at_once(state, 20)
    assert all(isinstance(port, int) for port in reserved), reserved
    assert len(set(reserved)) == 20
    assert not {busy, registered, configured} & set(reserved)
    assert set(reserved) <= set(ports.PORTS)
    assert sorted(row.port for row in rows(state) if row.state == "starting") == sorted(
        port for port in reserved if isinstance(port, int)
    )


def test_starts_at_the_same_moment_cannot_exceed_the_cap(
    state: Path, cap: Callable[[int], None]
) -> None:
    cap(2)
    results = reserve_at_once(state, 6)
    refused = [result for result in results if isinstance(result, PreviewError)]
    assert len(refused) == 4
    assert all("cap on running previews (2)" in str(error) for error in refused)
    assert len(rows(state)) == 2


def test_at_the_cap_start_lists_what_runs_and_stops_nothing(
    worktree: Path,
    other: Path,
    state: Path,
    servers: list[subprocess.Popen[bytes]],
    cap: Callable[[int], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cap(2)
    leftover = previews.start(state).preview
    # The main process of the first is gone, but its child still runs.
    servers[0].kill()
    servers[0].wait()
    monkeypatch.chdir(other)
    first = previews.start(state)
    cap(1)
    monkeypatch.chdir(worktree)
    with pytest.raises(PreviewError) as failure:
        previews.start(state)
    message = str(failure.value)
    assert "The cap on running previews (1) is reached" in message
    assert f"{first.preview.id}  running  {other}" in message
    assert leftover.id not in message
    assert "kankan stop <id>" in message
    assert running(other)
    assert running(worktree, "child.pid")
    assert {row.state for row in rows(state)} == {"running"}
    # A preview that already runs is still found, and a stopped one makes room.
    monkeypatch.chdir(other)
    assert previews.start(state) == replace(first, already_running=True)
    previews.stop(state)
    monkeypatch.chdir(worktree)
    assert previews.start(state).preview.id == leftover.id


def test_at_the_cap_other_commands_can_write_while_the_message_is_made(
    other: Path, state: Path, cap: Callable[[int], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    cap(1)
    look = statuses.look

    def look_beside_another_command(seen: list[Preview]) -> list[statuses.Seen]:
        with open_registry(state) as another:
            add_preview(another, worktree=str(other), state="stopped")
        return look(seen)

    monkeypatch.setattr(statuses, "look", look_beside_another_command)
    # Reserved directly: the last place was taken after the first check of the cap.
    assert [type(result) for result in reserve_at_once(state, 1)] == [int]
    [refused] = reserve_at_once(state, 1, first=1)
    assert "The cap on running previews (1) is reached" in str(refused)


@pytest.mark.parametrize("start", ["cut off", "in progress", "just finished"])
def test_at_the_cap_start_suggests_cleanup_for_a_start_that_was_cut_off(
    worktree: Path,
    other: Path,
    state: Path,
    cap: Callable[[int], None],
    monkeypatch: pytest.MonkeyPatch,
    start: str,
) -> None:
    cap(1)
    with open_registry(state) as registry:
        starting = add_preview(registry, worktree=str(other), state="starting")
        in_progress: AbstractContextManager[None] = contextlib.nullcontext()
        if start == "in progress":
            in_progress = previews.alone(registry, str(other))
        if start == "just finished":
            look = statuses.look

            def look_before_it_finishes(seen: list[Preview]) -> list[statuses.Seen]:
                result = look(seen)
                registry.save(replace(starting, state="running", pid=1))
                return result

            monkeypatch.setattr(statuses, "look", look_before_it_finishes)
        with in_progress, pytest.raises(PreviewError) as failure:
            previews.start(state)
    message = str(failure.value)
    assert f"{starting.id}  starting  {other}" in message
    suggestion = f"The start of {starting.id} was cut off. To clear that, run `kankan cleanup`."
    assert (suggestion in message) == (start == "cut off")
    assert ("cleanup" in message) == (start == "cut off")


def test_restart_and_stop_without_an_id_touch_only_this_worktrees_preview(
    worktree: Path,
    other: Path,
    state: Path,
    tailscale_config: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = previews.start(state)
    monkeypatch.chdir(other)
    second = previews.start(state)
    before = pid(worktree), pid(other)
    restarted = previews.restart(state)
    assert (restarted.url, restarted.preview.id) == (second.url, second.preview.id)
    assert not restarted.already_running
    assert pid(worktree) == before[0]
    assert running(worktree)
    assert pid(other) != before[1]
    assert running(other)
    assert processes.find(int(before[1])) is None
    assert previews.stop(state) is not None
    assert not running(other)
    assert running(worktree)
    assert next(row for row in rows(state) if row.id == first.preview.id) == first.preview
    # With its ID it is reached from another worktree.
    assert previews.restart(state, first.preview.id).url == first.url
    assert pid(worktree) != before[0]
    assert not running(other)


def test_restart_uses_the_recorded_command_and_starts_a_stopped_preview(
    worktree: Path, state: Path
) -> None:
    with pytest.raises(PreviewError, match=r"no preview\. Run `kankan start`"):
        previews.restart(state)
    started = previews.start(state).preview
    previews.stop(state)
    command = f"{started.command} --strictPort"
    with open_registry(state) as registry:
        registry.save(replace(rows(state)[0], command=command))
    assert previews.restart(state).preview.command == command
    assert running(worktree)
    assert previews.restart(state).preview.command == command


@pytest.mark.parametrize("reason", ["disconnected", "cap", "folder", "not a worktree"])
def test_a_restart_that_cannot_succeed_stops_nothing(
    worktree: Path,
    other: Path,
    state: Path,
    tailscale_config: Path,
    cap: Callable[[int], None],
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    started = previews.start(state).preview
    monkeypatch.chdir(other)
    previews.start(state)
    before = pid(worktree)
    if reason == "disconnected":
        serve = json.loads(tailscale_config.read_text())["serve"]
        write_config(tailscale_config, status=STATUS | {"BackendState": "Stopped"}, serve=serve)
        expected = "not connected"
    elif reason == "cap":
        cap(1)
        expected = "The cap on running previews"
    else:
        expected = "no longer a Git worktree"
        if reason == "folder":
            worktree.rename(worktree.with_name("moved"))
        else:
            # Now a plain folder inside another repository.
            (worktree / ".git").unlink()
            git(worktree.parent, "init", "--quiet")
    with pytest.raises(PreviewError, match=expected):
        previews.restart(state, started.id)
    assert processes.find(int(before)) is not None
    assert started in rows(state)


def test_a_restart_keeps_its_place_under_the_cap(
    worktree: Path, state: Path, cap: Callable[[int], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    cap(1)
    previews.start(state)
    reserve = previews._reserve
    refused = []

    def reserve_while_another_starts(*args: Any) -> Preview:
        another = Worktree(Path("/w/another"), Path("/p/shop"), "shop", "another")
        with open_registry(state) as registry, pytest.raises(PreviewError, match="The cap") as no:
            reserve(registry, another, APP, None, TAILNET)
        refused.append(str(no.value))
        return reserve(*args)

    monkeypatch.setattr(previews, "_reserve", reserve_while_another_starts)
    previews.restart(state)
    assert len(refused) == 1
    assert running(worktree)


def test_without_a_free_port_a_start_records_nothing_and_a_restart_ends_as_stopped(
    worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def none_left(*_args: object) -> int:
        raise PreviewError("no port left")

    with monkeypatch.context() as patch:
        patch.setattr(ports, "pick", none_left)
        with pytest.raises(PreviewError, match="no port left"):
            previews.start(state)
    assert rows(state) == []
    previews.start(state)
    monkeypatch.setattr(ports, "pick", none_left)
    with pytest.raises(PreviewError, match="no port left"):
        previews.restart(state)
    assert not running(worktree)
    assert [(row.state, row.pid) for row in rows(state)] == [("stopped", None)]


@contextlib.contextmanager
def answering(port: int) -> Iterator[None]:
    with Server(("127.0.0.1", port), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def steal(monkeypatch: pytest.MonkeyPatch, worktree: Path) -> Iterator[Callable[..., list[int]]]:
    """Take the reserved port just before the server is launched, for the first `times` launches."""
    launch = processes.launch
    with contextlib.ExitStack() as held:

        def plan(times: int, answers: bool) -> list[int]:
            stolen: list[int] = []

            def steal_and_launch(*args: Any) -> subprocess.Popen[bytes]:
                mode = ""
                if len(stolen) < times:
                    port = int(args[2]["PORT"])
                    if answers:
                        held.enter_context(answering(port))
                        mode = "silent"  # our server hasn't noticed yet
                    else:
                        held.enter_context(socket.create_server(("127.0.0.1", port)))
                    stolen.append(port)
                (worktree / "mode").write_text(mode)
                return launch(*args)

            monkeypatch.setattr(processes, "launch", steal_and_launch)
            return stolen

        yield plan


@pytest.mark.parametrize("answers", [True, False])
def test_a_port_taken_just_before_the_launch_is_replaced(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    servers: list[subprocess.Popen[bytes]],
    steal: Callable[..., list[int]],
    answers: bool,
) -> None:
    stolen = steal(1, answers)
    started = previews.start(state, ready_timeout=4).preview
    assert started.port not in stolen
    assert len(stolen) == 1
    assert len(servers) == 2
    assert servers[0].poll() is not None
    assert str(servers[1].pid) == pid(worktree)
    assert rows(state) == [started]
    expected = json.loads(json.dumps(SERVE_STATUS))
    add_entry(expected, NAME, started.port, f"http://127.0.0.1:{started.port}")
    assert json.loads(tailscale_config.read_text())["serve"] == expected


def test_start_gives_up_after_three_more_ports(
    state: Path,
    tailscale_config: Path,
    servers: list[subprocess.Popen[bytes]],
    steal: Callable[..., list[int]],
) -> None:
    stolen = steal(9, answers=True)
    with pytest.raises(PreviewError, match="Another program uses port"):
        previews.start(state, ready_timeout=4)
    assert len(set(stolen)) == len(stolen) == len(servers) == 4
    assert all(server.poll() is not None for server in servers)
    assert [(row.state, row.pid) for row in rows(state)] == [("stopped", None)]
    assert json.loads(tailscale_config.read_text())["serve"] == SERVE_STATUS


def test_a_start_whose_undo_failed_is_not_tried_on_another_port(
    state: Path,
    servers: list[subprocess.Popen[bytes]],
    steal: Callable[..., list[int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(_port: int) -> None:
        raise PreviewError("no Tailscale")

    monkeypatch.setattr(tailscale, "remove_entry", refuse)
    steal(1, answers=True)
    with pytest.raises(PreviewError, match="Undoing the start failed too"):
        previews.start(state, ready_timeout=4)
    assert len(servers) == 1
    # The record still says which process to look for.
    assert rows(state)[0].pid == servers[0].pid


def test_an_answer_from_another_program_that_then_leaves_is_no_success(
    worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (worktree / "mode").write_text("silent")
    launch = processes.launch
    listeners = processes.listeners
    with contextlib.ExitStack() as held:

        def steal_and_launch(*args: Any) -> subprocess.Popen[bytes]:
            held.enter_context(answering(int(args[2]["PORT"])))
            return launch(*args)

        def look_and_leave(group: int) -> set[tuple[str, int]]:
            held.pop_all().close()
            return listeners(group)

        monkeypatch.setattr(processes, "launch", steal_and_launch)
        monkeypatch.setattr(processes, "listeners", look_and_leave)
        with pytest.raises(PreviewError, match=r"Another program answered on 127\.0\.0\.1"):
            previews.start(state, ready_timeout=4)
    assert not running(worktree)


@pytest.mark.parametrize("address", ["*", "192.168.1.5", "fe80:1::1", "2001:db8::1"])
def test_only_loopback_addresses_are_accepted(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    # How lsof writes addresses is checked in test_processes.
    found = {("127.0.0.1", 3100), ("::1", 3100)}
    monkeypatch.setattr(processes, "listeners", lambda _group: found)
    previews._check_listeners(1, 3100)
    found.add((address, 3200))
    with pytest.raises(PreviewError, match=re.escape(f"listens on {address}:3200,")):
        previews._check_listeners(1, 3100)


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_a_restart_interrupted_while_it_stops_the_server_finishes_stopping_it(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    servers: list[subprocess.Popen[bytes]],
    interrupted_while_ending: Callable[[signal.Signals], None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    number: signal.Signals,
) -> None:
    previews.start(state)
    interrupted_while_ending(number)
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))
    assert main(["restart"]) == 130
    assert capsys.readouterr().err == "kankan: Interrupted.\n"
    assert len(servers) == 1
    assert not running(worktree)
    assert json.loads(tailscale_config.read_text())["serve"] == SERVE_STATUS
    assert [(row.state, row.pid) for row in rows(state)] == [("stopped", None)]


def test_a_second_interruption_does_not_cut_off_the_undo(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    interrupted_while_ending: Callable[[signal.Signals], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    check = previews._check_listeners

    def check_then_interrupt(*args: int) -> None:
        check(*args)
        signal.raise_signal(signal.SIGINT)

    monkeypatch.setattr(previews, "_check_listeners", check_then_interrupt)
    interrupted_while_ending(signal.SIGINT)
    with pytest.raises(KeyboardInterrupt):
        previews.start(state)
    assert not running(worktree)
    assert not running(worktree, "child.pid")
    assert json.loads(tailscale_config.read_text())["serve"] == SERVE_STATUS
    assert [(row.state, row.pid) for row in rows(state)] == [("stopped", None)]


def test_a_first_start_interrupted_before_the_launch_keeps_no_place_under_the_cap(
    worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(*_args: object) -> None:
        assert [row.state for row in rows(state)] == ["starting"]
        raise KeyboardInterrupt

    monkeypatch.setattr(previews, "_launch", interrupt)
    with pytest.raises(KeyboardInterrupt):
        previews.start(state)
    assert [row.state for row in rows(state)] == ["stopped"]


@pytest.mark.parametrize("command", ["restart", "start", "start --json"])
def test_a_new_server_does_not_hide_that_its_old_entry_was_changed(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    servers: list[subprocess.Popen[bytes]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    old = previews.start(state).preview
    serve = json.loads(json.dumps(SERVE_STATUS))
    add_entry(serve, NAME, old.port, "http://127.0.0.1:9999")
    write_config(tailscale_config, serve=serve)
    if command != "restart":
        # It crashed, so start brings up a new one.
        os.killpg(servers[0].pid, signal.SIGKILL)
        servers[0].wait()
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))
    assert main(command.split()) == 0
    output = capsys.readouterr()
    [new] = rows(state)
    assert new.port != old.port
    assert f"https://{NAME}:{new.port}" in output.out
    assert "warning" not in output.out
    assert output.err == (
        f"kankan: warning: The Serve entry on port {old.port} was changed by someone else, "
        "so it was left alone.\n"
    )


def test_an_interrupted_restart_leaves_nothing_running(
    worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    previews.start(state)

    def interrupt(*_args: object) -> None:
        signal.raise_signal(signal.SIGINT)

    monkeypatch.setattr(previews, "_wait_until_ready", interrupt)
    with pytest.raises(KeyboardInterrupt):
        previews.restart(state)
    assert not running(worktree)
    assert rows(state)[0].state == "stopped"
