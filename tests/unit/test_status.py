"""What `list` and `url` say about a preview, and when a worktree counts as gone."""

import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from preview import git as preview_git
from preview import previews, processes
from preview.cli import main
from preview.errors import PreviewError
from preview.processes import Identity, Process
from preview.registry import open_registry
from seed import add_preview
from tests.fixtures.projects import add_worktree, git
from tests.unit.conftest import rows

NO_SUCH_PID = 999_999  # macOS stops at 99998
BEFORE_THE_RESTART = "2020-01-01T00:00:00+00:00"


@pytest.fixture(autouse=True)
def use_state(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PREVIEW_STATE_DIR", str(state))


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
    assert f"is crashed. To see why, run `preview logs {saved.id}`. Run `preview start`" in error
    shutil.rmtree(worktree)
    assert main(["url", saved.id]) == 1
    error = capsys.readouterr().err
    assert f"is orphaned: its worktree {worktree} is gone. Run `preview cleanup`" in error


@pytest.mark.usefixtures("tailscale_config", "servers")
def test_at_the_cap_start_suggests_cleanup_only_when_something_is_orphaned(
    worktree: Path, state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "home" / ".config" / "preview" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text("max_running = 1\n")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    first = previews.start(state).preview
    monkeypatch.chdir(add_worktree(tmp_path / "shop", tmp_path / "search", "search"))
    with pytest.raises(PreviewError, match=f"{first.id}  running  ") as failure:
        previews.start(state)
    assert "preview cleanup" not in str(failure.value)
    shutil.rmtree(worktree)
    with pytest.raises(PreviewError, match=f"(?s){first.id}  orphaned  .*`preview cleanup`"):
        previews.start(state)
