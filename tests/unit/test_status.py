"""What `list` and `url` say about a preview, and when a worktree counts as gone."""

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from kankan import git as preview_git
from kankan import previews, processes, statuses
from kankan.cli import main
from kankan.errors import PreviewError
from kankan.processes import Identity, Process
from kankan.registry import open_registry
from seed import add_preview
from tests.fixtures.projects import FIXTURES, add_worktree, git
from tests.unit.conftest import rows, running

NO_SUCH_PID = 999_999  # macOS stops at 99998
BEFORE_THE_RESTART = "2020-01-01T00:00:00+00:00"


@pytest.fixture(autouse=True)
def use_state(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))


def ended(started: str) -> dict[str, Any]:
    """The record of a preview whose process is gone."""
    return {
        "state": "running",
        "pid": NO_SUCH_PID,
        "process_group": NO_SUCH_PID,
        "process_started": started,
    }


def listed(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    assert main(["list", "--json"]) == 0
    return {item["id"]: item for item in json.loads(capsys.readouterr().out)}


@pytest.mark.usefixtures("tailscale_config", "servers")
def test_list_tells_running_stopped_crashed_rebooted_and_orphaned_apart(
    worktree: Path, state: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    running = previews.start(state).preview
    now = datetime.now(UTC).isoformat(timespec="seconds")
    records: dict[str, dict[str, Any]] = {
        "stopped": {},
        "crashed": ended(now),
        "rebooted": ended(BEFORE_THE_RESTART),
        "starting": {"state": "starting"},
        "orphaned": {},
        "orphaned-crashed": ended(now),
    }
    with open_registry(state) as registry:
        for number, (name, fields) in enumerate(records.items()):
            folder = add_worktree(tmp_path / "shop", tmp_path / name, name)
            add_preview(registry, id=name, worktree=str(folder), port=3900 + number, **fields)
            if name.startswith("orphaned"):
                shutil.rmtree(folder)
    items = listed(capsys)
    assert {name: item["status"] for name, item in items.items()} == {
        running.id: "running",
        "stopped": "stopped",
        "crashed": "crashed",
        "rebooted": "stopped",
        "starting": "starting",
        "orphaned": "orphaned",
        "orphaned-crashed": "orphaned",
    }
    assert items[running.id]["memory"] > 0
    assert {item["memory"] for name, item in items.items() if name != running.id} == {None}
    assert main(["list"]) == 0
    header, *lines = capsys.readouterr().out.splitlines()
    assert header.split()[-3:] == ["URL", "MEMORY", "WORKTREE"]
    [line] = [line for line in lines if line.startswith(running.id)]
    assert line.split()[-2:] == ["MB", str(worktree)]
    # A server that still runs in a deleted worktree is orphaned, not running.
    shutil.rmtree(worktree)
    item = listed(capsys)[running.id]
    assert (item["status"], item["url"]) == ("orphaned", None)
    assert item["memory"] > 0


def test_memory_is_that_of_the_whole_process_group(
    worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def process(pid: int, group: int, megabytes: int) -> Process:
        return Process(Identity(pid, group, "2026-01-02T00:00:00+00:00"), 501, megabytes * 1024**2)

    found = [process(1, 1, 7), process(50, 50, 100), process(51, 50, 20), process(60, 60, 3)]
    monkeypatch.setattr(processes, "snapshot", lambda: found)
    with open_registry(state) as registry:
        fields = ended("2026-01-02T00:00:00+00:00") | {"pid": 50, "process_group": 50}
        add_preview(registry, worktree=str(worktree), **fields)
    [item] = listed(capsys).values()
    assert item["memory"] == 120 * 1024**2
    main(["list"])
    assert "120 MB" in capsys.readouterr().out
    # Its children alone don't make it a running preview.
    del found[1]
    [item] = listed(capsys).values()
    assert (item["status"], item["memory"]) == ("crashed", None)


@pytest.mark.usefixtures("tailscale_config", "servers")
def test_list_and_url_show_the_current_branch(
    worktree: Path, state: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    previews.start(state)
    git(worktree, "switch", "--quiet", "-c", "feature/checkout")
    assert rows(state)[0].branch == "feature/cart"
    [item] = listed(capsys).values()
    assert item["branch"] == "feature/checkout"
    for command in ("url", "start"):
        assert main([command, "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["branch"] == "feature/checkout"
    git(worktree, "switch", "--quiet", "--detach")
    [item] = listed(capsys).values()
    assert item["branch"] == git(worktree, "rev-parse", "--short", "HEAD")
    # Showing a branch doesn't record it.
    assert rows(state)[0].branch == "feature/cart"


@pytest.mark.parametrize("reason", ["deleted", "unregistered", "part of another repository"])
def test_a_worktree_is_gone_once_git_no_longer_has_it(
    worktree: Path, tmp_path: Path, reason: str
) -> None:
    assert not preview_git.is_gone(worktree)
    assert not preview_git.is_gone(tmp_path.resolve() / "shop")
    if reason == "deleted":
        shutil.rmtree(worktree)
    elif reason == "unregistered":
        shutil.rmtree(tmp_path / "shop" / ".git" / "worktrees")
    else:
        (worktree / ".git").unlink()
        git(tmp_path, "init", "--quiet")
    assert preview_git.is_gone(worktree)


def test_a_worktree_that_git_cannot_read_is_not_gone(worktree: Path, tmp_path: Path) -> None:
    config = tmp_path / "shop" / ".git" / "config"
    before = config.read_text()
    config.write_text("[broken\n")
    refused = subprocess.run(["git", "-C", str(worktree), "status"], capture_output=True)
    assert refused.returncode != 0
    assert not preview_git.is_gone(worktree)
    config.write_text(before)
    closed = tmp_path / "closed"
    inside = add_worktree(tmp_path / "shop", closed / "inside", "inside")
    closed.chmod(0)
    try:
        with pytest.raises(PermissionError):
            inside.stat()
        assert not preview_git.is_gone(inside)
    finally:
        closed.chmod(0o700)


@pytest.mark.parametrize("reason", ["closed", "moved", "damaged"])
def test_a_worktree_whose_repository_cannot_be_opened_is_not_gone(
    worktree: Path, tmp_path: Path, reason: str
) -> None:
    repository = tmp_path.resolve() / "shop"
    looked_at = worktree
    if reason == "closed":
        (repository / ".git").chmod(0)
    elif reason == "moved":
        repository.rename(repository.with_name("elsewhere"))
    else:
        looked_at = repository  # its .git is a folder, no file
        (repository / ".git" / "HEAD").unlink()
    try:
        refused = subprocess.run(
            ["git", "-C", str(looked_at), "rev-parse"], capture_output=True, text=True
        )
        # The same message as for a folder that is no worktree at all.
        assert "not a git repository" in refused.stderr
        assert not preview_git.is_gone(looked_at)
    finally:
        if reason == "closed":
            (repository / ".git").chmod(0o700)


def test_inside_a_git_hook_other_worktrees_are_still_recognised(
    worktree: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = add_worktree(tmp_path / "shop", tmp_path / "search", "search")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "shop" / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path / "shop"))
    assert not preview_git.is_gone(other)
    assert preview_git.branch_at(other) == "search"
    assert preview_git.current_worktree().path == worktree


def test_url_says_what_to_do_about_an_orphaned_or_crashed_preview(
    worktree: Path, state: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_registry(state) as registry:
        now = datetime.now(UTC).isoformat(timespec="seconds")
        saved = add_preview(registry, worktree=str(worktree), **ended(now))
    assert main(["url", saved.id]) == 1
    error = capsys.readouterr().err
    assert f"is crashed. To see why, run `kankan logs {saved.id}`. To start it again" in error
    shutil.rmtree(worktree)
    assert main(["url", saved.id]) == 1
    error = capsys.readouterr().err
    assert f"is orphaned: its worktree {worktree} is gone. Run `kankan cleanup`" in error


def recreate(worktree: Path, repository: Path, server_started: str) -> None:
    """Delete a worktree and make another one at the same path, in a later second than this."""
    shutil.rmtree(worktree)
    git(repository, "worktree", "prune")
    while datetime.now(UTC).isoformat(timespec="seconds") <= server_started:
        time.sleep(0.05)
    add_worktree(repository, worktree, "feature/search")


@pytest.mark.usefixtures("tailscale_config")
def test_a_new_worktree_at_the_same_path_does_not_get_the_old_ones_server(
    worktree: Path,
    state: Path,
    tmp_path: Path,
    servers: list[subprocess.Popen[bytes]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    old = previews.start(state).preview
    assert listed(capsys)[old.id]["status"] == "running"
    assert old.process_started is not None
    recreate(worktree, tmp_path / "shop", old.process_started)
    os.chdir(worktree)  # the current folder was the deleted one
    assert servers[0].poll() is None
    item = listed(capsys)[old.id]
    assert (item["status"], item["url"]) == ("orphaned", None)
    assert main(["url"]) == 1
    assert "is orphaned" in capsys.readouterr().err
    # Its env files are gone too, so what must be masked in its log is unknown.
    assert main(["logs"]) == 1
    assert "could not be hidden" in capsys.readouterr().err
    started = previews.start(state)
    assert not started.already_running
    assert started.preview.pid != old.pid
    assert servers[0].poll() is not None
    assert running(worktree)
    item = listed(capsys)[started.preview.id]
    assert (item["status"], item["branch"]) == ("running", "feature/search")
    assert previews.start(state).already_running


@pytest.mark.usefixtures("tailscale_config")
def test_cleanup_ends_the_server_of_a_worktree_that_was_replaced(
    worktree: Path,
    state: Path,
    tmp_path: Path,
    servers: list[subprocess.Popen[bytes]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    old = previews.start(state).preview
    assert main(["cleanup"]) == 0
    assert "Nothing to clean up." in capsys.readouterr().out
    assert old.process_started is not None
    recreate(worktree, tmp_path / "shop", old.process_started)
    assert main(["cleanup"]) == 0
    assert "and stopped its processes" in capsys.readouterr().out
    assert servers[0].poll() is not None
    assert rows(state) == []


@pytest.mark.usefixtures("tailscale_config", "servers")
def test_a_running_preview_whose_folder_cannot_be_read_is_not_orphaned(
    state: Path, tmp_path: Path, worktree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed = tmp_path / "closed"
    inside = add_worktree(tmp_path / "shop", closed / "inside", "inside")
    monkeypatch.chdir(inside)
    preview = previews.start(state).preview
    monkeypatch.chdir(worktree)
    closed.chmod(0)
    try:
        with pytest.raises(PermissionError):
            inside.stat()
        assert statuses.of(preview) == "running"
    finally:
        closed.chmod(0o700)


@pytest.mark.usefixtures("tailscale_config")
@pytest.mark.parametrize("status", ["crashed", "stopped"])
def test_url_advises_what_brings_a_preview_back_with_its_own_command(
    worktree: Path,
    state: Path,
    servers: list[subprocess.Popen[bytes]],
    capsys: pytest.CaptureFixture[str],
    status: str,
) -> None:
    (worktree / "web").mkdir()
    server = [sys.executable, str(FIXTURES / "vite.py"), "dev", "--host", "{host}"]
    first = previews.start(state, [*server, "--port", "{port}"], "web").preview
    if status == "crashed":
        os.killpg(servers[0].pid, signal.SIGKILL)
        servers[0].wait()
    else:
        previews.stop(state)
    assert main(["url"]) == 1
    error = capsys.readouterr().err
    assert f"{first.id} is {status}." in error
    advice = f"kankan restart {first.id}"
    assert error.rstrip().endswith(f"To start it again, run `{advice}`.")
    assert main(shlex.split(advice)[1:]) == 0
    [row] = rows(state)
    assert (row.state, row.command, row.app_dir) == ("running", first.command, "web")
    assert running(worktree / "web")


def test_url_of_a_starting_preview_never_advises_restart(
    worktree: Path, state: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A start may still be busy with it: `start` waits for that one, `restart` would undo it.
    with open_registry(state) as registry:
        saved = add_preview(registry, worktree=str(worktree), state="starting")
    assert main(["url", saved.id]) == 1
    error = capsys.readouterr().err
    assert f"{saved.id} is starting. Run `kankan start` in its worktree." in error


@pytest.mark.usefixtures("tailscale_config", "servers")
def test_at_the_cap_start_suggests_cleanup_only_when_something_is_orphaned(
    worktree: Path, state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "home" / ".config" / "kankan" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text("max_running = 1\n")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    first = previews.start(state).preview
    monkeypatch.chdir(add_worktree(tmp_path / "shop", tmp_path / "search", "search"))
    with pytest.raises(PreviewError, match=f"{first.id}  running  ") as failure:
        previews.start(state)
    assert "kankan cleanup" not in str(failure.value)
    shutil.rmtree(worktree)
    with pytest.raises(PreviewError, match=f"(?s){first.id}  orphaned  .*`kankan cleanup`"):
        previews.start(state)


@pytest.mark.usefixtures("tailscale_config", "servers")
def test_a_git_that_hangs_neither_stops_list_nor_makes_a_preview_orphaned(
    worktree: Path,
    state: Path,
    misbehaving: Callable[[str, str], None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    preview = previews.start(state).preview
    git(worktree, "switch", "--quiet", "-c", "renamed")
    assert listed(capsys)[preview.id]["branch"] == "renamed"
    path = os.environ["PATH"]
    misbehaving("git", "hangs")
    before = time.monotonic()
    item = listed(capsys)[preview.id]
    # One wait, not one for each question.
    assert time.monotonic() - before < 3.9
    assert (item["status"], item["branch"]) == ("running", "feature/cart")
    assert main(["cleanup"]) == 0
    assert capsys.readouterr().out == "Nothing to clean up.\n"
    assert running(worktree)
    # What can't do without Git says so.
    assert main(["start"]) == 1
    assert "rev-parse --show-toplevel` didn't answer within 2 seconds" in capsys.readouterr().err
    monkeypatch.setenv("PATH", path)
    assert main(["stop"]) == 0
