import http.client
import json
import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tests.e2e.conftest import LAUNCHER, Run, alive, only_preview, serve_entries
from tests.fixtures.projects import add_worktree
from tests.fixtures.tailscale import NAME, SERVE_STATUS, add_entry, write_config


def http_status(port: int, host: str) -> int:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", "/", headers={"Host": host})
        return connection.getresponse().status
    finally:
        connection.close()


def test_start_url_list_and_stop_one_worktree(
    kankan: Run, worktree: Path, tailscale_config: Path, state: Path
) -> None:
    started = kankan("start", cwd=worktree)
    assert started.returncode == 0, started.stderr
    item = only_preview(kankan)
    port = item["port"]
    assert isinstance(port, int)
    url = f"https://{NAME}:{port}"
    assert url in started.stdout.splitlines()
    assert item == {
        "id": item["id"],
        "repository": "shop",
        "branch": "feature/cart",
        "status": "running",
        "port": port,
        "url": url,
        "worktree": str(worktree),
    }
    assert str(item["id"]).startswith("shop-feature-cart-")

    # Reached through the Tailscale name, and nothing else that isn't local.
    assert http_status(port, f"{NAME}:{port}") == 200
    assert http_status(port, "elsewhere.example.com") == 403
    expected = json.loads(json.dumps(SERVE_STATUS))
    add_entry(expected, NAME, port, f"http://127.0.0.1:{port}")
    assert serve_entries(tailscale_config) == expected

    assert kankan("url", cwd=worktree).stdout == f"{url}\n"
    assert json.loads(kankan("url", "--json", cwd=worktree).stdout) == item
    row = kankan("list").stdout.splitlines()[1].split()
    assert row[:6] == [item["id"], "shop", "feature/cart", "running", str(port), url]
    assert int(row[6]) > 0
    assert row[7:] == ["MB", str(worktree)]
    [log] = (state / "logs").iterdir()
    assert "stand-in vite: starting" in log.read_text()
    assert (log.stat().st_mode & 0o777, log.parent.stat().st_mode & 0o777) == (0o600, 0o700)

    assert alive(worktree, "server.pid")
    assert alive(worktree, "child.pid")
    stopped = kankan("stop", cwd=worktree)
    assert (stopped.returncode, stopped.stdout) == (0, f"Stopped {item['id']}.\n")
    assert not alive(worktree, "server.pid")
    assert not alive(worktree, "child.pid")
    assert serve_entries(tailscale_config) == SERVE_STATUS
    assert only_preview(kankan) == item | {"status": "stopped", "url": None}
    no_url = kankan("url", cwd=worktree)
    assert (no_url.returncode, no_url.stdout) == (1, "")
    assert "is stopped" in no_url.stderr

    again = kankan("stop", cwd=worktree)
    assert (again.returncode, again.stdout) == (0, f"{item['id']} is not running.\n")


def test_a_second_start_finds_the_running_server_and_a_new_one_keeps_its_port(
    kankan: Run, worktree: Path
) -> None:
    first = json.loads(kankan("start", "--json", cwd=worktree).stdout)
    server = (worktree / "server.pid").read_text()
    second = kankan("start", cwd=worktree / "node_modules")
    assert second.returncode == 0
    assert second.stdout == f"{first['id']} was already running.\n{first['url']}\n"
    assert (worktree / "server.pid").read_text() == server

    kankan("stop", cwd=worktree)
    third = json.loads(kankan("start", "--json", cwd=worktree).stdout)
    assert third == first
    assert (worktree / "server.pid").read_text() != server
    # An ID works from anywhere, a worktree or not.
    assert kankan("url", first["id"]).stdout == f"{first['url']}\n"
    assert kankan("stop", first["id"]).returncode == 0
    assert not alive(worktree, "server.pid")


def test_two_worktrees_of_one_repository_do_not_affect_each_other(
    kankan: Run, worktree: Path, tmp_path: Path
) -> None:
    other = add_worktree(tmp_path / "shop", tmp_path / "search", "search")
    first = json.loads(kankan("start", "--json", cwd=worktree).stdout)
    second = json.loads(kankan("start", "--json", cwd=other).stdout)
    assert first["port"] != second["port"]
    kankan("stop", cwd=worktree)
    assert not alive(worktree, "server.pid")
    assert http_status(second["port"], f"{NAME}:{second['port']}") == 200
    kankan("stop", cwd=other)


def test_the_server_outlives_the_terminal_that_started_it(
    kankan: Run, worktree: Path, env: dict[str, str], tmp_path: Path
) -> None:
    # `script` gives the shell a real terminal. When the shell ends, the terminal hangs up on
    # every process of its session: `canary` shows that it does.
    canary = tmp_path / "canary.pid"
    show_terminals = f'/bin/ps -o tty= -p "$(cat server.pid)" -p "$(cat "{canary}")"'
    command = f'/bin/sleep 60 & echo $! > "{canary}"; "{LAUNCHER}" start; {show_terminals}'
    result = subprocess.run(
        ["/usr/bin/script", "-q", "/dev/null", "/bin/sh", "-c", command],
        cwd=worktree,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert NAME in result.stdout
    # The canary belongs to the terminal, and the server to none ("??").
    terminals = sorted(line.strip() for line in result.stdout.splitlines()[-2:])
    assert terminals[0] == "??"
    assert terminals[1].startswith("ttys")
    deadline = time.monotonic() + 5
    while alive(tmp_path, "canary.pid") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not alive(tmp_path, "canary.pid")
    port = only_preview(kankan)["port"]
    assert isinstance(port, int)
    assert http_status(port, f"{NAME}:{port}") == 200
    assert only_preview(kankan)["status"] == "running"
    kankan("stop", cwd=worktree)


def test_a_server_that_ends_at_once_leaves_nothing_and_shows_its_log(
    kankan: Run, worktree: Path, tailscale_config: Path
) -> None:
    (worktree / "mode").write_text("exits")
    result = kankan("start", cwd=worktree)
    assert (result.returncode, result.stdout) == (1, "")
    assert "ended with exit code 1" in result.stderr
    assert "stand-in vite: broken config" in result.stderr
    assert not alive(worktree, "child.pid")
    assert serve_entries(tailscale_config) == SERVE_STATUS
    assert only_preview(kankan)["status"] == "stopped"


def test_a_refused_serve_entry_stops_the_server_again(
    kankan: Run, worktree: Path, tailscale_config: Path
) -> None:
    write_config(tailscale_config, serve_fails=True)
    result = kankan("start", cwd=worktree)
    assert result.returncode == 1
    assert "told to fail" in result.stderr
    assert not alive(worktree, "server.pid")
    assert only_preview(kankan)["status"] == "stopped"


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_an_interrupted_start_is_undone(
    kankan: Run,
    worktree: Path,
    env: dict[str, str],
    tailscale_config: Path,
    number: signal.Signals,
) -> None:
    (worktree / "mode").write_text("silent")
    start = subprocess.Popen(
        [str(LAUNCHER), "start"], cwd=worktree, env=env, stderr=subprocess.PIPE, text=True
    )
    deadline = time.monotonic() + 10
    while not (worktree / "server.pid").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert only_preview(kankan)["status"] == "starting"
    assert alive(worktree, "server.pid")

    start.send_signal(number)
    _, stderr = start.communicate(timeout=20)
    assert (start.returncode, stderr) == (130, "kankan: Interrupted.\n")
    assert not alive(worktree, "server.pid")
    assert serve_entries(tailscale_config) == SERVE_STATUS
    assert only_preview(kankan)["status"] == "stopped"


def test_a_crashed_preview_is_reported_and_started_again(
    kankan: Run, worktree: Path, tailscale_config: Path
) -> None:
    first = json.loads(kankan("start", "--json", cwd=worktree).stdout)
    os.killpg(int((worktree / "server.pid").read_text()), signal.SIGKILL)
    deadline = time.monotonic() + 5
    while alive(worktree, "server.pid") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert only_preview(kankan)["status"] == "crashed"
    result = kankan("url", cwd=worktree)
    assert result.returncode == 1
    assert "is crashed" in result.stderr
    assert f"kankan logs {first['id']}" in result.stderr
    assert json.loads(kankan("start", "--json", cwd=worktree).stdout) == first
    # A second crash, cleared by stop instead.
    os.killpg(int((worktree / "server.pid").read_text()), signal.SIGKILL)
    while alive(worktree, "server.pid"):
        time.sleep(0.05)
    stopped = kankan("stop", cwd=worktree)
    assert stopped.returncode == 0
    assert "had already ended" in stopped.stdout
    assert serve_entries(tailscale_config) == SERVE_STATUS


@pytest.mark.parametrize("command", ["start", "stop", "url"])
def test_outside_a_git_worktree_commands_say_so(kankan: Run, command: str) -> None:
    result = kankan(command)
    assert result.returncode == 1
    assert "Not inside a Git worktree" in result.stderr


def test_an_unknown_id_and_a_worktree_without_a_preview(kankan: Run, worktree: Path) -> None:
    for command in ("stop", "url"):
        result = kankan(command, "nothing-here")
        assert result.returncode == 1
        assert "No preview has the ID nothing-here" in result.stderr
    assert kankan("url", cwd=worktree).returncode == 1
    stopped = kankan("stop", cwd=worktree)
    assert (stopped.returncode, stopped.stdout) == (0, "This worktree has no preview.\n")
