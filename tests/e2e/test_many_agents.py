"""Several agents at the same moment, and starts that must leave nothing behind."""

import json
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tests.e2e.conftest import LAUNCHER, Run, alive, only_preview, serve_entries
from tests.fixtures.projects import add_worktree
from tests.fixtures.tailscale import NAME, SERVE_STATUS, add_entry


def begin(command: str, worktree: Path, env: dict[str, str]) -> subprocess.Popen[str]:
    """Run a command without waiting for it."""
    return subprocess.Popen(
        [str(LAUNCHER), *command.split()],
        cwd=worktree,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def wait_for_server(worktree: Path) -> None:
    deadline = time.monotonic() + 10
    while not (worktree / "launches").exists():
        assert time.monotonic() < deadline, "the server was never launched"
        time.sleep(0.05)


def test_two_starts_at_once_in_one_worktree_give_one_server_and_one_url(
    preview: Run, worktree: Path, env: dict[str, str]
) -> None:
    starts = [begin("start", worktree, env) for _ in range(2)]
    outputs = [start.communicate(timeout=30) for start in starts]
    assert [start.returncode for start in starts] == [0, 0], outputs
    url = only_preview(preview)["url"]
    assert [stdout.splitlines()[1] for stdout, _ in outputs] == [url, url]
    assert sorted("already" in stdout for stdout, _ in outputs) == [False, True]
    assert len((worktree / "launches").read_text().splitlines()) == 1
    assert alive(worktree, "server.pid")
    preview("stop", cwd=worktree)


def test_worktrees_started_and_stopped_at_once_all_get_and_lose_their_own_url(
    preview: Run, worktree: Path, env: dict[str, str], tmp_path: Path, tailscale_config: Path
) -> None:
    names = ("b", "c", "d", "e", "f")
    worktrees = [worktree, *(add_worktree(tmp_path / "shop", tmp_path / n, n) for n in names)]
    starts = [begin("start --json", folder, env) for folder in worktrees]
    outputs = [start.communicate(timeout=60) for start in starts]
    assert [start.returncode for start in starts] == [0] * 6, outputs
    assert [stderr for _, stderr in outputs] == [""] * 6
    ports = [json.loads(stdout)["port"] for stdout, _ in outputs]
    assert len(set(ports)) == 6
    expected = json.loads(json.dumps(SERVE_STATUS))
    for port in ports:
        add_entry(expected, NAME, port, f"http://127.0.0.1:{port}")
    assert serve_entries(tailscale_config) == expected

    stops = [begin("stop", folder, env) for folder in worktrees]
    outputs = [stop.communicate(timeout=60) for stop in stops]
    assert [stop.returncode for stop in stops] == [0] * 6, outputs
    assert serve_entries(tailscale_config) == SERVE_STATUS
    assert not any(alive(folder, "server.pid") for folder in worktrees)


def test_a_start_that_waited_for_an_interrupted_one_starts_the_server_itself(
    preview: Run, worktree: Path, env: dict[str, str]
) -> None:
    (worktree / "mode").write_text("silent")
    first = begin("start", worktree, env)
    wait_for_server(worktree)
    second = begin("start", worktree, env)
    assert second.stderr is not None
    assert second.stderr.readline() == (
        f"preview: Waiting for another preview command for {worktree} to finish.\n"
    )
    assert second.poll() is None
    (worktree / "mode").unlink()
    first.send_signal(signal.SIGTERM)
    assert first.communicate(timeout=20)[1] == "preview: Interrupted.\n"
    stdout, _ = second.communicate(timeout=20)
    assert second.returncode == 0
    assert "is running" in stdout
    first_server, second_server = (worktree / "launches").read_text().split()
    assert (worktree / "server.pid").read_text() == second_server != first_server
    assert only_preview(preview)["status"] == "running"
    preview("stop", cwd=worktree)


def test_a_server_left_by_a_killed_start_is_replaced_by_the_next_one(
    preview: Run, worktree: Path, env: dict[str, str]
) -> None:
    (worktree / "mode").write_text("silent")
    killed = begin("start", worktree, env)
    wait_for_server(worktree)
    killed.kill()
    killed.communicate()
    assert only_preview(preview)["status"] == "starting"
    left = (worktree / "server.pid").read_text()
    (worktree / "old.pid").write_text(left)
    assert alive(worktree, "old.pid")
    (worktree / "mode").unlink()
    result = preview("start", cwd=worktree)
    assert result.returncode == 0, result.stderr
    assert "is running" in result.stdout
    assert not alive(worktree, "old.pid")
    assert alive(worktree, "server.pid")
    preview("stop", cwd=worktree)


@pytest.mark.parametrize("mode", ["exposed", "exposed on another port"])
def test_a_server_that_listens_beyond_this_mac_is_stopped(
    preview: Run, worktree: Path, tailscale_config: Path, state: Path, mode: str
) -> None:
    (worktree / "mode").write_text(mode)
    result = preview("start", cwd=worktree)
    assert (result.returncode, result.stdout) == (1, "")
    port = only_preview(preview)["port"]
    if mode == "exposed on another port":
        [log] = (state / "logs").iterdir()
        port = log.read_text().partition("also on ")[2].split()[0]
    assert f"listens on *:{port}" in result.stderr
    assert "127.0.0.1 only" in result.stderr
    assert not alive(worktree, "server.pid")
    assert not alive(worktree, "child.pid")
    assert serve_entries(tailscale_config) == SERVE_STATUS
    assert only_preview(preview)["status"] == "stopped"
    # Once it listens on 127.0.0.1 only, it starts.
    (worktree / "mode").unlink()
    assert preview("start", cwd=worktree).returncode == 0
    preview("stop", cwd=worktree)


def test_a_server_that_never_answers_leaves_nothing_after_its_time_limit(
    preview: Run, worktree: Path, tailscale_config: Path
) -> None:
    # The default of 60 seconds is checked in tests/unit/test_settings.py.
    (worktree / "preview.toml").write_text("ready_timeout = 3\n")
    (worktree / "mode").write_text("silent")
    began = time.monotonic()
    result = preview("start", cwd=worktree)
    assert time.monotonic() - began > 3
    assert (result.returncode, result.stdout) == (1, "")
    item = only_preview(preview)
    assert f"Nothing answered on 127.0.0.1:{item['port']} within 3 seconds" in result.stderr
    assert not alive(worktree, "server.pid")
    assert not alive(worktree, "child.pid")
    assert serve_entries(tailscale_config) == SERVE_STATUS
    assert item["status"] == "stopped"


def test_restart_replaces_the_server_and_keeps_the_url(preview: Run, worktree: Path) -> None:
    none = preview("restart", cwd=worktree)
    assert (none.returncode, none.stdout) == (1, "")
    assert "This worktree has no preview. Run `preview start`." in none.stderr
    first = json.loads(preview("start", "--json", cwd=worktree).stdout)
    (worktree / "old.pid").write_text((worktree / "server.pid").read_text())
    restarted = preview("restart", cwd=worktree)
    assert restarted.returncode == 0, restarted.stderr
    assert restarted.stdout == f"{first['id']} is running.\n{first['url']}\n"
    assert not alive(worktree, "old.pid")
    assert alive(worktree, "server.pid")
    assert only_preview(preview) == first
    # With an ID, from anywhere.
    assert preview("restart", first["id"]).returncode == 0
    unknown = preview("restart", "nothing-here")
    assert unknown.returncode == 1
    assert "No preview has the ID nothing-here" in unknown.stderr
    preview("stop", cwd=worktree)


def test_the_cap_comes_from_the_machine_settings(
    preview: Run, worktree: Path, env: dict[str, str], tmp_path: Path
) -> None:
    settings = Path(env["HOME"]) / ".config" / "preview" / "config.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text("max_running = 1\n")
    other = add_worktree(tmp_path / "shop", tmp_path / "search", "search")
    first = json.loads(preview("start", "--json", cwd=worktree).stdout)
    refused = preview("start", cwd=other)
    assert (refused.returncode, refused.stdout) == (1, "")
    assert first["id"] in refused.stderr
    assert not (other / "launches").exists()
    assert alive(worktree, "server.pid")
    preview("stop", cwd=worktree)
    assert preview("start", cwd=other).returncode == 0
    preview("stop", cwd=other)
