"""Cleanup's failure paths and races. tests/e2e/test_cleanup.py covers the usual cases."""

import contextlib
import json
import shutil
import signal
import sqlite3
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from kankan import logs, previews, processes
from kankan.cleanup import cleanup
from kankan.cli import main
from kankan.registry import FILE_NAME, Preview, Registry, open_registry
from seed import add_preview
from tests.fixtures.projects import add_worktree
from tests.fixtures.tailscale import NAME, SERVE_STATUS, add_entry, write_config
from tests.unit.conftest import rows, running

NO_SUCH_PID = 999_999  # macOS stops at 99998


@pytest.fixture(autouse=True)
def use_state(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KANKAN_STATE_DIR", str(state))


def serve(config: Path) -> Any:
    return json.loads(config.read_text())["serve"]


def with_entry(port: int, target: str) -> Any:
    entries = json.loads(json.dumps(SERVE_STATUS))
    add_entry(entries, NAME, port, target)
    return entries


STOPPED: dict[str, Any] = {
    "state": "stopped",
    "pid": None,
    "process_group": None,
    "process_started": None,
}


def add_ended(state_dir: Path, worktree: Path, **changes: Any) -> Preview:
    """A preview whose process is gone, with a log."""
    fields = {
        "worktree": str(worktree),
        "state": "running",
        "pid": NO_SUCH_PID,
        "process_group": NO_SUCH_PID,
        "process_started": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    with open_registry(state_dir) as registry:
        preview = add_preview(registry, **(fields | changes))
    log, _ = logs.of(state_dir, preview.id)
    log.parent.mkdir(exist_ok=True)
    log.write_text("last words\n")
    return preview


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({}, "which had crashed"),
        ({"process_started": "2020-01-01T00:00:00+00:00"}, "which ended when the Mac restarted"),
        (
            {"state": "starting", "pid": None, "process_group": None, "process_started": None},
            "whose start was cut off",
        ),
    ],
)
def test_leftovers_are_cleared_and_the_preview_stays(
    worktree: Path, state: Path, tailscale_config: Path, changes: dict[str, Any], reason: str
) -> None:
    preview = add_ended(state, worktree, **changes)
    entry = with_entry(preview.port, f"http://127.0.0.1:{preview.port}")
    write_config(tailscale_config, serve=entry)
    planned = cleanup(state, dry_run=True)
    assert planned.done == [f"Would clear what is left of {preview.id}, {reason}."]
    assert rows(state) == [preview]
    assert serve(tailscale_config) == entry
    done = cleanup(state)
    assert done.done == [f"Cleared what was left of {preview.id}, {reason}."]
    assert (done.warnings, done.problems) == ([], [])
    assert serve(tailscale_config) == SERVE_STATUS
    [row] = rows(state)
    assert (row.id, row.state, row.pid) == (preview.id, "stopped", None)
    assert logs.of(state, preview.id)[0].read_text() == "last words\n"
    assert cleanup(state).done == []


def test_an_entry_changed_by_someone_else_stays_with_a_warning(
    worktree: Path, state: Path, tailscale_config: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    preview = add_ended(state, worktree)
    entry = with_entry(preview.port, "http://127.0.0.1:9999")
    write_config(tailscale_config, serve=entry)
    for command in (["cleanup", "--dry-run"], ["cleanup"]):
        assert main(command) == 0
        output = capsys.readouterr()
        assert f"{preview.id}, which had crashed.\n" in output.out
        assert f"warning: The Serve entry on port {preview.port} was changed" in output.err
        assert serve(tailscale_config) == entry
    assert main(["cleanup"]) == 0
    output = capsys.readouterr()
    assert (output.out, output.err) == ("Nothing to clean up.\n", "")


def test_one_problem_does_not_keep_other_previews_from_being_cleaned(
    worktree: Path,
    state: Path,
    tmp_path: Path,
    tailscale_config: Path,
    servers: list[subprocess.Popen[bytes]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    started = previews.start(state).preview
    # Its child outlives the main process, and can't be proven ours.
    servers[0].kill()
    servers[0].wait()
    child = (worktree / "child.pid").read_text()
    other = add_worktree(tmp_path / "shop", tmp_path / "search", "search")
    add_ended(state, other, repository_name="z-last", port=3950)
    with monkeypatch.context() as patch:
        patch.setattr(processes, "_working_folders", lambda _pids: {})
        for command in (["cleanup", "--dry-run"], ["cleanup"]):
            assert main(command) == 1
            output = capsys.readouterr()
            assert "shop-main-1a2b, which had crashed." in output.out
            assert f"kankan: {started.id}: The main process is gone" in output.err
            assert f"left alone: {child}" in output.err
            assert running(worktree, "child.pid")
    assert started in rows(state)
    # Proven ours, it is ended.
    assert main(["cleanup"]) == 0
    assert capsys.readouterr().out == (
        f"Cleared what was left of {started.id}, which had crashed, and stopped its processes.\n"
    )
    assert not running(worktree, "child.pid")


def test_an_orphan_whose_entry_cannot_be_removed_is_kept_for_the_next_cleanup(
    worktree: Path, state: Path, tailscale_config: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    preview = add_ended(state, worktree)
    entry = with_entry(preview.port, f"http://127.0.0.1:{preview.port}")
    write_config(tailscale_config, serve=entry, serve_fails=True)
    shutil.rmtree(worktree)
    assert main(["cleanup"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "could not be removed" in output.err
    assert rows(state) == [preview]
    assert logs.of(state, preview.id)[0].exists()
    write_config(tailscale_config, serve=entry)
    assert main(["cleanup"]) == 0
    assert rows(state) == []
    assert not logs.of(state, preview.id)[0].exists()
    assert serve(tailscale_config) == SERVE_STATUS


def test_a_stopped_orphan_is_removed_without_tailscale(worktree: Path, state: Path) -> None:
    preview = add_ended(state, worktree, **STOPPED)
    assert cleanup(state).done == []
    shutil.rmtree(worktree)
    assert cleanup(state).done == [f"Removed {preview.id}, whose worktree {worktree} is gone."]
    assert rows(state) == []


@pytest.mark.parametrize("change", ["stopped", "removed"])
def test_a_preview_changed_while_cleanup_waited_for_it_is_left_alone(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    preview = add_ended(state, worktree)
    after = replace(preview, **STOPPED)
    alone = previews.alone

    @contextmanager
    def wait_for_another_command(registry: Registry, path: str) -> Iterator[None]:
        with alone(registry, path):
            if change == "removed":
                registry.delete(preview.id)
            else:
                registry.save(after)
            yield

    monkeypatch.setattr(previews, "alone", wait_for_another_command)
    report = cleanup(state)
    assert report.problems == []
    assert not any("crashed" in line for line in report.done)


def test_logs_of_no_preview_are_deleted_and_other_files_stay(
    worktree: Path, state: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    preview = add_ended(state, worktree, **STOPPED)
    current, previous = logs.of(state, preview.id)
    previous.write_text("before\n")
    strays = [log for name in ("gone", f"{preview.id}2") for log in logs.of(state, name)]
    notes = current.with_name("notes.txt")
    for path in (*strays, notes):
        path.write_text("text\n")
    assert main(["cleanup", "--dry-run"]) == 0
    assert capsys.readouterr().out.count("Would delete the log") == 4
    assert all(path.exists() for path in strays)
    assert main(["cleanup"]) == 0
    output = capsys.readouterr().out
    assert all(f"Deleted the log {path}, which belongs to no preview." in output for path in strays)
    assert sorted(current.parent.iterdir()) == sorted([current, previous, notes])
    # One that can't be deleted is a problem, and no crash.
    current.with_name("folder.log").mkdir()
    assert main(["cleanup"]) == 1
    assert "Can't delete the log" in capsys.readouterr().err


def test_no_preview_can_be_recorded_while_stray_logs_are_deleted(
    worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A start with the ID of a deleted log could otherwise lose its new one.
    add_ended(state, worktree, **STOPPED)
    stray, _ = logs.of(state, "gone")
    stray.write_text("text\n")
    delete = logs.delete
    refused = []

    def record_then_delete(log: Path) -> None:
        with contextlib.closing(sqlite3.connect(state / FILE_NAME, timeout=0)) as other:
            with pytest.raises(sqlite3.OperationalError, match="locked") as failure:
                other.execute("BEGIN IMMEDIATE")
            refused.append(failure)
        delete(log)

    monkeypatch.setattr(logs, "delete", record_then_delete)
    cleanup(state)
    assert len(refused) == 1
    assert not stray.exists()


def test_an_interrupted_cleanup_still_says_what_it_did(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    preview = add_ended(state, worktree)

    def interrupt(_state_dir: Path) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(logs, "folder", interrupt)
    monkeypatch.setattr(logs, "of", lambda *_args: ())
    assert main(["cleanup"]) == 130
    output = capsys.readouterr()
    assert output.out == f"Cleared what was left of {preview.id}, which had crashed.\n"
    assert output.err == "kankan: Interrupted.\n"


@pytest.mark.parametrize("orphaned", [False, True])
def test_a_cleanup_interrupted_while_it_ends_a_server_finishes_that_preview_and_reports_it(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    interrupted_while_ending: Callable[[signal.Signals], None],
    capsys: pytest.CaptureFixture[str],
    orphaned: bool,
) -> None:
    preview = add_ended(state, worktree)
    # Changed by someone else, so there is a warning to report too.
    write_config(tailscale_config, serve=with_entry(preview.port, "http://127.0.0.1:9999"))
    if orphaned:
        shutil.rmtree(worktree)
    interrupted_while_ending(signal.SIGINT)
    assert main(["cleanup"]) == 130
    output = capsys.readouterr()
    assert output.out == (
        f"Removed {preview.id}, whose worktree {worktree} is gone.\n"
        if orphaned
        else f"Cleared what was left of {preview.id}, which had crashed.\n"
    )
    assert f"warning: The Serve entry on port {preview.port} was changed" in output.err
    assert output.err.endswith("kankan: Interrupted.\n")
    assert [row.state for row in rows(state)] == ([] if orphaned else ["stopped"])
    assert logs.of(state, preview.id)[0].exists() is not orphaned


@pytest.mark.usefixtures("tailscale_config", "servers")
def test_a_running_previews_long_logs_are_trimmed_and_nothing_else(
    worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = previews.start(state).preview
    current, previous = logs.of(state, started.id)
    current.write_text("a line\n" * 100)
    previous.write_text("short\n")
    monkeypatch.setattr(logs, "LIMIT", 100)
    assert cleanup(state, dry_run=True).done == [f"Would trim the log {current}."]
    assert current.stat().st_size == 700
    assert cleanup(state).done == [f"Trimmed the log {current}."]
    assert current.read_text() == "a line\n" * 7
    assert previous.read_text() == "short\n"
    assert rows(state) == [started]
    assert running(worktree)
    previews.stop(state)
