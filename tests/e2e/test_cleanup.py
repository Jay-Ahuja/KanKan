"""`cleanup`, `logs` and the statuses, through the built command."""

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

from preview.registry import open_registry
from seed import add_preview
from tests.e2e.conftest import LAUNCHER, Run, alive, serve_entries
from tests.fixtures.projects import add_worktree
from tests.fixtures.tailscale import NAME, SERVE_STATUS, add_entry


def statuses(preview: Run) -> dict[str, str]:
    return {item["id"]: item["status"] for item in json.loads(preview("list", "--json").stdout)}


def test_cleanup_removes_orphans_and_leftovers_and_nothing_else(
    preview: Run, worktree: Path, tmp_path: Path, state: Path, tailscale_config: Path
) -> None:
    repository = tmp_path / "shop"
    folders = {
        name: add_worktree(repository, tmp_path / name, name) for name in ("orphan", "crash")
    }
    healthy, orphan, crash = (
        json.loads(preview("start", "--json", cwd=folder).stdout)
        for folder in (worktree, *folders.values())
    )
    # PIDs that can be looked up once the worktree is gone.
    pids = tmp_path / "pids"
    pids.mkdir()
    for name in ("server.pid", "child.pid"):
        shutil.copy(folders["orphan"] / name, pids / name)
    shutil.rmtree(folders["orphan"])
    os.killpg(int((folders["crash"] / "server.pid").read_text()), signal.SIGKILL)
    # Someone else's process in the deleted folder's place, not started by preview.
    bystander = subprocess.Popen(["/bin/sleep", "60"], cwd=tmp_path, start_new_session=True)
    stray = state / "logs" / "gone.log"
    stray.write_text("old\n")
    deadline = time.monotonic() + 5
    while alive(folders["crash"], "server.pid") and time.monotonic() < deadline:
        time.sleep(0.05)
    try:
        before = statuses(preview)
        assert before == {
            healthy["id"]: "running",
            orphan["id"]: "orphaned",
            crash["id"]: "crashed",
        }
        entries = serve_entries(tailscale_config)
        with open_registry(state) as registry:
            records = registry.all()
        files = {path: path.read_text() for path in (state / "logs").iterdir()}

        planned = preview("cleanup", "--dry-run")
        assert (planned.returncode, planned.stderr) == (0, "")
        assert planned.stdout.splitlines() == [
            f"Would clear what is left of {crash['id']}, which had crashed.",
            f"Would remove {orphan['id']}, whose worktree {folders['orphan']} is gone, "
            "and stop its processes.",
            f"Would delete the log {stray}, which belongs to no preview.",
        ]
        assert statuses(preview) == before
        assert serve_entries(tailscale_config) == entries
        with open_registry(state) as registry:
            assert registry.all() == records
        assert {path: path.read_text() for path in (state / "logs").iterdir()} == files
        assert alive(pids, "server.pid")

        cleaned = preview("cleanup")
        assert (cleaned.returncode, cleaned.stderr) == (0, "")
        assert cleaned.stdout.splitlines() == [
            f"Cleared what was left of {crash['id']}, which had crashed.",
            f"Removed {orphan['id']}, whose worktree {folders['orphan']} is gone, "
            "and stopped its processes.",
            f"Deleted the log {stray}, which belongs to no preview.",
        ]
        assert not alive(pids, "server.pid")
        assert not alive(pids, "child.pid")
        assert statuses(preview) == {healthy["id"]: "running", crash["id"]: "stopped"}
        expected = json.loads(json.dumps(SERVE_STATUS))
        add_entry(expected, NAME, healthy["port"], f"http://127.0.0.1:{healthy['port']}")
        assert serve_entries(tailscale_config) == expected
        assert sorted(path.stem for path in (state / "logs").iterdir()) == sorted(
            [healthy["id"], crash["id"]]
        )
        assert alive(worktree, "server.pid")
        assert bystander.poll() is None
        assert preview("cleanup").stdout == "Nothing to clean up.\n"
        # Both can start again.
        assert preview("start", cwd=folders["crash"]).returncode == 0
    finally:
        bystander.kill()
        bystander.wait()
        for folder in (worktree, folders["crash"]):
            preview("stop", cwd=folder)


def test_logs_shows_and_follows_a_server_across_a_restart(
    preview: Run, worktree: Path, state: Path, env: dict[str, str]
) -> None:
    started = json.loads(preview("start", "--json", cwd=worktree).stdout)
    log = state / "logs" / f"{started['id']}.log"
    with log.open("a") as file:
        file.write("\N{RIGHTWARDS ARROW} ready\n")
    shown = preview("logs", cwd=worktree)
    assert (shown.returncode, shown.stderr) == (0, "")
    # In between is the request that start made.
    assert shown.stdout.startswith("stand-in vite: starting\n")
    assert shown.stdout.endswith("\n\N{RIGHTWARDS ARROW} ready\n")
    follower = subprocess.Popen(
        [str(LAUNCHER), "logs", started["id"], "-n", "1", "--follow"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert follower.stdout is not None
    assert follower.stdout.readline() == "\N{RIGHTWARDS ARROW} ready\n"
    with log.open("a") as file:
        file.write("request\n")
    assert follower.stdout.readline() == "request\n"
    assert preview("restart", cwd=worktree).returncode == 0
    assert follower.stdout.readline() == "stand-in vite: starting\n"
    assert '"GET / HTTP/1.1" 200' in follower.stdout.readline()
    follower.send_signal(signal.SIGINT)
    rest, error = follower.communicate(timeout=10)
    assert (follower.returncode, rest, error) == (0, "", "")
    # Still there after the server has stopped.
    preview("stop", cwd=worktree)
    assert "stand-in vite: starting" in preview("logs", cwd=worktree).stdout


def test_a_reader_that_leaves_early_is_no_failure(
    preview: Run, worktree: Path, state: Path, env: dict[str, str]
) -> None:
    started = json.loads(preview("start", "--json", cwd=worktree).stdout)
    preview("stop", cwd=worktree)
    (state / "logs" / f"{started['id']}.log").write_text("a line\n" * 200_000)
    # The pipe holds much less than this, so writing goes on after `head` has left.
    command = f'"{LAUNCHER}" logs {started["id"]} -n 200000; echo "exit $?" >&2'
    result = subprocess.run(
        ["/bin/sh", "-c", f"({command}) | /usr/bin/head -n 1"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert (result.stdout, result.stderr) == ("a line\n", "exit 0\n")
    # A short text is still in Python's buffer when the reader turns out to be gone.
    reader, writer = os.pipe()
    os.close(reader)
    short = subprocess.run(
        [str(LAUNCHER), "logs", started["id"], "-n", "1"],
        env=env,
        stdout=writer,
        stderr=subprocess.PIPE,
        text=True,
        timeout=30,
    )
    os.close(writer)
    assert (short.returncode, short.stderr) == (0, "")


@pytest.mark.parametrize("command", ["list", "url"])
def test_list_and_url_answer_within_a_second(
    preview: Run, worktree: Path, tmp_path: Path, state: Path, command: str
) -> None:
    first = json.loads(preview("start", "--json", cwd=worktree).stdout)
    with open_registry(state) as registry:
        for number in range(12):
            name = f"w{number}"
            folder = add_worktree(tmp_path / "shop", tmp_path / name, name)
            add_preview(registry, id=name, worktree=str(folder), port=3900 + number)
    times = []
    for _ in range(3):
        began = time.monotonic()
        result = preview(command, cwd=worktree)
        times.append(time.monotonic() - began)
        assert first["url"] in result.stdout
    # The best of three: other programs can slow any single one down.
    assert min(times) < 1, times
    preview("stop", cwd=worktree)
