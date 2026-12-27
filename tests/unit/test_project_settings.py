"""Starts that follow preview.toml, `--dir` and `-- <command>`, with real processes."""

import json
import os
import shlex
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from preview import previews, processes
from preview.cli import main
from preview.errors import PreviewError
from preview.registry import FILE_NAME
from tests.fixtures.projects import FIXTURES, write_program
from tests.fixtures.tailscale import NAME, SERVE_STATUS
from tests.unit.conftest import rows, running

pytestmark = pytest.mark.usefixtures("tailscale_config", "servers")

SERVER = shlex.join([sys.executable, str(FIXTURES / "vite.py"), "dev"])
COMMAND = f"{SERVER} --host {{host}} --port {{port}}"

Run = Callable[..., tuple[int, str, str]]


@pytest.fixture
def run(state: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Run:
    monkeypatch.setenv("PREVIEW_STATE_DIR", str(state))

    def command(*args: str) -> tuple[int, str, str]:
        code = main(args)
        output = capsys.readouterr()
        return code, output.out, output.err

    return command


def environment(folder: Path) -> dict[str, str]:
    values = json.loads((folder / "environment.json").read_text())
    assert isinstance(values, dict)
    return values


def configure(worktree: Path, content: str) -> None:
    (worktree / "preview.toml").write_text(content)


def test_the_settings_apply_to_the_server(worktree: Path, state: Path) -> None:
    (worktree / "web").mkdir()
    configure(
        worktree,
        f"command = {json.dumps(COMMAND)}\ndir = 'web'\nready_path = '/health?full=1'\n"
        "env = { LOG_LEVEL = 'debug', PORT = '1', HOST = '0.0.0.0' }\n",
    )
    started = previews.start(state).preview
    assert (started.framework, started.command, started.app_dir) == ("custom", COMMAND, "web")
    assert running(worktree / "web")
    found = environment(worktree / "web")
    assert found["LOG_LEVEL"] == "debug"
    # preview's own values can't be replaced: the Serve entry leads to them.
    assert (found["PORT"], found["HOST"]) == (str(started.port), "127.0.0.1")
    assert (found["PWD"], found["BROWSER"]) == (str(worktree / "web"), "none")
    assert (worktree / "web" / "requests").read_text() == "/health?full=1\n"


def test_the_environments_order(
    worktree: Path, state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("A", "B", "C", "D", "E"):
        monkeypatch.setenv(name, "inherited")
    (tmp_path / "shop" / ".env.main").write_text("A=main\nB=main\nC=main\n")
    allowed_hosts = "__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS"
    (worktree / ".env").write_text(
        f"A=worktree\nB=worktree\nPORT=1\nBROWSER=safari\n{allowed_hosts}=.example.com\n"
    )
    configure(worktree, "env_files = ['.env', '.env.main']\nenv = { A = 'settings' }\n")
    port = previews.start(state).preview.port
    found = environment(worktree)
    assert [found[name] for name in "ABCD"] == ["settings", "worktree", "main", "inherited"]
    assert (found["PORT"], found["BROWSER"]) == (str(port), "safari")
    assert found[allowed_hosts] == NAME


def test_env_file_values_reach_only_the_server(
    worktree: Path, state: Path, tmp_path: Path, run: Run
) -> None:
    secret = "correct-horse-battery"  # noqa: S105 - made up
    (tmp_path / "shop" / ".env").write_text(f"PASSWORD={secret}\n")
    configure(worktree, "env_files = ['.env']\n")
    outputs = [run(*args) for args in (["start"], ["restart"], ["list", "--json"], ["url"])]
    assert [code for code, _, _ in outputs] == [0] * 4
    assert environment(worktree)["PASSWORD"] == secret
    (worktree / "mode").write_text("prints its password")
    outputs.append(run("restart"))
    assert outputs[-1][0] == 1
    assert "can't connect with ***" in outputs[-1][2]
    assert secret not in str(outputs)
    # The server's own log is left as the server wrote it.
    [log] = [path for path in (state / "logs").iterdir() if "previous" not in path.name]
    assert secret in log.read_text()
    assert f"The whole log, with those values: {log}" in outputs[-1][2]
    with sqlite3.connect(state / FILE_NAME) as connection:
        assert not any(secret in line for line in connection.iterdump())
    connection.close()
    assert secret.encode() not in (state / FILE_NAME).read_bytes()


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("env_files = ['.env.missing']", "neither in"),
        ("dir = '..'", "outside the repository"),
        ("ready_timeout = 'long'", "ready_timeout must be"),
    ],
)
def test_wrong_settings_launch_nothing_and_stop_nothing(
    worktree: Path, state: Path, content: str, problem: str
) -> None:
    configure(worktree, content)
    with pytest.raises(PreviewError, match=problem):
        previews.start(state)
    assert rows(state) == []
    configure(worktree, "")
    started = previews.start(state).preview
    server = (worktree / "server.pid").read_text()
    configure(worktree, content)
    if "dir" in content:
        # restart keeps the folder it was started in.
        assert previews.restart(state).preview.app_dir == "."
        return
    with pytest.raises(PreviewError, match=problem):
        previews.restart(state)
    assert running(worktree)
    assert (worktree / "server.pid").read_text() == server
    assert rows(state) == [started]
    # A running preview is still found.
    assert previews.start(state).already_running


def test_a_restart_without_its_dependencies_or_folder_stops_nothing(
    worktree: Path, state: Path
) -> None:
    web = worktree / "web"
    (web / "node_modules").mkdir(parents=True)
    (web / "package.json").write_text('{"dependencies": {"left-pad": "1"}}')
    configure(worktree, f"command = {json.dumps(COMMAND)}\ndir = 'web'\n")
    previews.start(state)
    (web / "node_modules").rmdir()
    (worktree / "node_modules").rename(worktree / "moved")
    with pytest.raises(PreviewError, match=r"(?s)not installed.*npm install"):
        previews.restart(state)
    assert running(web)
    web.rename(worktree / "elsewhere")
    with pytest.raises(PreviewError, match="no folder web"):
        previews.restart(state)
    assert running(worktree / "elsewhere")


@pytest.mark.parametrize("place", ["app folder", "PATH", "PATH from the settings"])
def test_a_restart_without_its_program_stops_nothing(
    worktree: Path, state: Path, tmp_path: Path, place: str
) -> None:
    (worktree / "web").mkdir()
    program = {
        "app folder": worktree / "web" / "serve",
        "PATH": tmp_path / "bin" / "serve",
        "PATH from the settings": tmp_path / "tools" / "serve",
    }[place]
    write_program(program, "vite.py")
    name = "./serve" if place == "app folder" else "serve"
    if place == "PATH from the settings":
        configure(worktree, f"env = {{ PATH = '{tmp_path / 'tools'}:/usr/bin:/bin' }}\n")
    command = [name, "dev", "--host", "{host}", "--port", "{port}"]
    started = previews.start(state, command=command, app_dir="web").preview
    program.chmod(0o644)
    with pytest.raises(PreviewError, match=f"Can't run {name}"):
        previews.restart(state)
    assert running(worktree / "web")
    assert rows(state) == [started]
    program.chmod(0o755)
    previews.restart(state)


def test_relative_folders_in_path_start_at_the_app_folder(worktree: Path, state: Path) -> None:
    program = worktree / "web" / "tools" / "serve"
    write_program(program, "vite.py")
    configure(worktree, "env = { PATH = 'tools:/usr/bin:/bin' }\n")
    command = ["serve", "dev", "--host", "{host}", "--port", "{port}"]
    # Run from the top of the worktree, where there is no `tools`.
    started = previews.start(state, command=command, app_dir="web").preview
    assert running(worktree / "web")
    # And the other way round: the caller's own `tools` doesn't count.
    write_program(worktree / "tools" / "serve", "vite.py")
    program.unlink()
    with pytest.raises(PreviewError, match="Can't run serve"):
        previews.restart(state)
    assert running(worktree / "web")
    assert rows(state) == [started]


def test_the_command_line_comes_before_the_settings(worktree: Path, state: Path, run: Run) -> None:
    for name in ("web", "api"):
        (worktree / name).mkdir()
    configure(worktree, "command = 'false'\ndir = 'web'\nenv = { FROM = 'settings' }\n")
    command = [*shlex.split(SERVER), "--host", "{host}", "--port", "{port}"]
    code, out, err = run("start", "--dir", "api", "--json", "--", *command)
    assert (code, err) == (0, "")
    [row] = rows(state)
    assert json.loads(out)["port"] == row.port
    assert (row.framework, row.app_dir, shlex.split(row.command)) == ("custom", "api", command)
    assert running(worktree / "api")
    assert environment(worktree / "api")["FROM"] == "settings"
    # restart keeps both.
    assert run("restart")[0] == 0
    [restarted] = rows(state)
    assert (restarted.command, restarted.app_dir) == (row.command, "api")


def test_other_braces_and_spaces_in_a_command_arrive_unchanged(worktree: Path, state: Path) -> None:
    write_program(worktree / "serve", "vite.py")
    script = 'echo "$1" > argument; exec ./serve dev --host "$HOST" --port "$PORT"'
    previews.start(state, command=["/bin/sh", "-c", script, "sh", '{"a": {}} {x} {port}'])
    port = rows(state)[0].port
    assert (worktree / "argument").read_text() == f'{{"a": {{}}}} {{x}} {port}\n'


def test_a_running_preview_says_that_another_command_was_ignored(
    worktree: Path, state: Path, run: Run
) -> None:
    (worktree / "web").mkdir()
    assert run("start")[0] == 0
    [row] = rows(state)
    for args in (["--dir", "web"], ["--dir", "missing"], ["--", "false"]):
        code, out, err = run("start", *args)
        assert code == 0
        assert "was already running" in out
        assert "warning" in err
        assert "`preview stop`" in err
    assert rows(state) == [row]
    # The same ones again are no reason to warn.
    same = ["--dir", ".", "--", *shlex.split(row.command)]
    assert run("start", *same)[2] == ""


def test_a_running_preview_is_found_after_its_folder_was_moved(worktree: Path, state: Path) -> None:
    (worktree / "web").mkdir()
    previews.start(state, command=shlex.split(COMMAND), app_dir="web")
    (worktree / "web").rename(worktree / "moved")
    found = previews.start(state)
    assert (found.already_running, found.warnings) == (True, ())


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        (["start", "--"], "a command after --"),
        (["start", "--", ""], "a command after --"),
        (["list", "--", "x"], "only start"),
        (["start", "x"], "unrecognized"),
    ],
)
def test_a_misused_command_line_is_refused(
    worktree: Path,
    args: list[str],
    problem: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as failure:
        main(args)
    assert failure.value.code == 2
    assert problem in capsys.readouterr().err
    assert not (worktree / "launches").exists()


def test_a_command_that_ignores_its_port_fails_with_the_expected_one(
    worktree: Path, state: Path
) -> None:
    configure(worktree, "ready_timeout = 1.5\n")
    with pytest.raises(PreviewError) as failure:
        previews.start(state, command=["/bin/sleep", "60"])
    port = rows(state)[0].port
    assert f"Nothing answered on 127.0.0.1:{port} within 1.5 seconds" in str(failure.value)
    assert "{port}" in str(failure.value)


def test_a_command_that_leaves_a_server_in_the_background_is_reported_once(
    worktree: Path,
    state: Path,
    tailscale_config: Path,
    servers: list[subprocess.Popen[bytes]],
) -> None:
    (worktree / "mode").write_text("daemon")
    try:
        with pytest.raises(PreviewError) as failure:
            previews.start(state, command=shlex.split(COMMAND))
        daemon = (worktree / "server.pid").read_text()
        # It left its process group, so it can't be proven ours: named, never signalled. And no
        # other port is tried, or there would be four of them.
        assert f"PID {daemon}" in str(failure.value)
        assert "in the foreground" in str(failure.value)
        assert running(worktree)
        assert len(servers) == 1
        assert not running(worktree, "child.pid")
        assert [(row.state, row.pid) for row in rows(state)] == [("stopped", None)]
        assert json.loads(tailscale_config.read_text())["serve"] == SERVE_STATUS
    finally:
        os.kill(int((worktree / "server.pid").read_text()), signal.SIGKILL)


@pytest.mark.parametrize("ours", [False, True])
def test_a_new_listener_is_ours_only_if_it_works_in_the_worktree_or_nowhere(
    worktree: Path,
    state: Path,
    tmp_path: Path,
    servers: list[subprocess.Popen[bytes]],
    monkeypatch: pytest.MonkeyPatch,
    ours: bool,
) -> None:
    # Someone starts a dev server on our port right after our launch. A daemon of ours would run
    # in the worktree, or in / as daemons do.
    folder = Path("/") if ours else tmp_path
    (worktree / "mode").write_text("silent")
    configure(worktree, "ready_timeout = 5\n")
    launch = processes.launch
    others: list[subprocess.Popen[bytes]] = []
    script = (
        "import socket, sys, time; s = socket.create_server(('127.0.0.1', int(sys.argv[1]))); "
        "print('listening', flush=True); time.sleep(60)"
    )

    def launch_then_lose_the_port(*args: Any) -> subprocess.Popen[bytes]:
        process = launch(*args)
        if not others:
            while not (worktree / "server.pid").exists():
                time.sleep(0.01)
            (worktree / "mode").unlink()
            port = args[2]["PORT"]
            other = subprocess.Popen(
                [sys.executable, "-c", script, port], cwd=folder, stdout=subprocess.PIPE
            )
            others.append(other)
            assert other.stdout is not None
            assert other.stdout.readline() == b"listening\n"
        return process

    monkeypatch.setattr(processes, "launch", launch_then_lose_the_port)
    try:
        if ours:
            with pytest.raises(PreviewError) as failure:
                previews.start(state)
            assert f"PID {others[0].pid}." in str(failure.value)
            assert len(servers) == 1
        else:
            started = previews.start(state).preview
            assert len(servers) == 2
            assert rows(state) == [started]
        assert others[0].poll() is None
    finally:
        for other in others:
            other.kill()
            other.communicate()


def test_a_command_that_ends_without_an_error_is_told_to_stay(worktree: Path, state: Path) -> None:
    with pytest.raises(PreviewError, match=r"(?s)exit code 0.*in the foreground"):
        previews.start(state, command=["/usr/bin/true"])
    with pytest.raises(PreviewError, match="exit code 1") as failure:
        previews.start(state, command=["/usr/bin/false"])
    assert "foreground" not in str(failure.value)


@pytest.fixture
def next_project(worktree: Path) -> Path:
    (worktree / "package.json").write_text('{"dependencies": {"next": "16"}}')
    write_program(worktree / "node_modules" / ".bin" / "next", "vite.py")
    (worktree / "next.config.js").write_text("module.exports = {}\n")
    return worktree


@pytest.mark.parametrize("command", [None, shlex.split(COMMAND)])
def test_next_without_the_allowed_origin_starts_with_the_line_to_add(
    next_project: Path, state: Path, run: Run, command: list[str] | None
) -> None:
    args = ["--", *command] if command else []
    code, out, err = run("start", *args)
    assert code == 0
    assert f"https://{NAME}:" in out
    assert "warning" in err
    line = f'  allowedDevOrigins: ["{NAME}"],\n'
    assert line in err
    assert (next_project / "next.config.js").read_text() == "module.exports = {}\n"
    assert line in run("restart")[2]
    # With that line there is nothing to say.
    (next_project / "next.config.js").write_text(f"module.exports = {{\n{line}}}\n")
    code, out, err = run("restart")
    assert (code, err) == (0, "")
    assert "/_next/" in (next_project / "requests").read_text()


def test_a_project_that_refuses_every_request_gets_no_next_warning(
    next_project: Path, state: Path
) -> None:
    assert previews.start(state).warnings != ()
    (next_project / "mode").write_text("refuses everyone")
    assert previews.restart(state).warnings == ()


def test_other_projects_are_not_asked_about_origins(worktree: Path, state: Path) -> None:
    assert previews.start(state).warnings == ()
    assert (worktree / "requests").read_text() == "/\n"
