"""Start and stop with real processes, the stand-in Vite and the stand-in tailscale."""

import json
import os
import signal
import subprocess
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from preview import previews, processes, tailscale
from preview.cli import main
from preview.errors import PreviewError
from preview.git import Worktree
from preview.registry import Preview, open_registry
from seed import add_preview
from tests.fixtures.tailscale import NAME, SERVE_STATUS, STATUS, add_entry, write_config


@pytest.fixture
def state(tmp_path: Path) -> Path:
    return tmp_path / "state"


@pytest.fixture
def bystander(tmp_path: Path) -> Iterator[subprocess.Popen[bytes]]:
    """A process that isn't a preview, leading a group of its own."""
    process = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
    yield process
    process.kill()
    process.wait()


def rows(state: Path) -> list[Preview]:
    with open_registry(state) as registry:
        return registry.all()


def serve(config: Path) -> Any:
    return json.loads(config.read_text())["serve"]


def with_entry(port: int, target: str) -> Any:
    entries = json.loads(json.dumps(SERVE_STATUS))
    add_entry(entries, NAME, port, target)
    return entries


def running(worktree: Path, name: str = "server.pid") -> bool:
    return processes.find(int((worktree / name).read_text())) is not None


@pytest.fixture(autouse=True)
def servers(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[subprocess.Popen[bytes]]]:
    """The servers launched here. The real command exits before them, but this process stays, so
    it must end and collect them."""
    launched = []
    launch = processes.launch

    def launch_and_keep(*args: Any) -> subprocess.Popen[bytes]:
        launched.append(launch(*args))
        return launched[-1]

    monkeypatch.setattr(processes, "launch", launch_and_keep)
    yield launched
    for process in launched:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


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
            process_started="2026-01-01T09:00:00+00:00",
        )
    assert previews.status(saved) == "crashed"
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
    monkeypatch.setenv("PREVIEW_STATE_DIR", str(state))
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
    with pytest.raises(PreviewError, match=f"(?s)could not be removed.*preview stop {started.id}"):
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
    assert previews.status(rows(state)[0]) == "crashed"


@pytest.mark.parametrize("cut_off", [False, True])
def test_a_server_that_could_not_be_recorded_is_ended_with_its_children(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    monkeypatch: pytest.MonkeyPatch,
    cut_off: bool,
) -> None:
    def find_nothing(_pid: int) -> None:
        while not (worktree / "server.pid").exists():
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


def test_list_works_without_tailscale_and_warns_about_urls(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    started = previews.start(state)
    monkeypatch.setenv("PREVIEW_STATE_DIR", str(state))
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
