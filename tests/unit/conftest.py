import os
import signal
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from kankan import ports, processes, programs
from kankan.registry import Preview, open_registry
from tests.fixtures import tailscale
from tests.fixtures.projects import add_worktree, make_repository, write_program


@pytest.fixture(autouse=True)
def no_real_user_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that forgets to inject its state folder fails instead of using the real one."""
    for name in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, "/missing-in-tests")
    monkeypatch.delenv("KANKAN_STATE_DIR", raising=False)
    # Without the stand-in on PATH there is no tailscale, so a test can't reach the real one.
    monkeypatch.setenv("PATH", "/usr/bin:/bin")


@pytest.fixture
def tailscale_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put the stand-in tailscale on PATH. Returns the file it answers from, and changes."""
    # Every start needs this fixture. scripts/run_tests.py gives each group its own ports.
    if first := os.environ.get("TEST_PORTS_FROM"):
        monkeypatch.setattr(ports, "PORTS", range(int(first), ports.PORTS.stop))
    path = tmp_path / "tailscale.json"
    tailscale.write_config(path)
    write_program(tmp_path / "bin" / "tailscale", "tailscale.py")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("STAND_IN_TAILSCALE", str(path))
    return path


@pytest.fixture
def worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The current folder: a worktree of the repository `shop`, on branch `feature/cart`."""
    folder = add_worktree(make_repository(tmp_path / "shop"), tmp_path / "cart", "feature/cart")
    monkeypatch.chdir(folder)
    return folder


@pytest.fixture
def state(tmp_path: Path) -> Path:
    return tmp_path / "state"


@pytest.fixture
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


@pytest.fixture
def interrupted_while_ending(monkeypatch: pytest.MonkeyPatch) -> Callable[[signal.Signals], None]:
    """Send this process a signal each time it is about to end a server."""
    end_group = processes.end_group

    def plan(number: signal.Signals) -> None:
        def interrupt_and_end(*args: Any) -> bool:
            os.kill(os.getpid(), number)
            return end_group(*args)

        monkeypatch.setattr(processes, "end_group", interrupt_and_end)

    return plan


@pytest.fixture
def misbehaving(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str, str], None]:
    """Make `lsof`, `ps` or `git` hang, end by a signal, or fail as the real lsof does."""
    # Seen from lsof 4.91 on 2026-12-27, with a service name it doesn't know. It ends with 1 also
    # when it finds nothing, but then says nothing.
    ways = {
        "fails": "echo 'lsof: unknown service nosuchname for tcp' >&2; exit 1",
        "hangs": "exec /bin/sleep 10",
        "is killed": "kill -KILL $$",
    }

    def replace(program: str, way: str) -> None:
        path = tmp_path / "misbehaving" / program
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/bin/sh\n{ways[way]}\n")
        path.chmod(0o755)
        if way == "hangs":
            # Long enough for the others, which still work, on a busy Mac.
            monkeypatch.setattr(programs, "TIMEOUT", 2)
        if program == "git":
            monkeypatch.setenv("PATH", f"{path.parent}:{os.environ['PATH']}")
        else:
            monkeypatch.setattr(processes, program.upper(), str(path))

    return replace


def rows(state: Path) -> list[Preview]:
    with open_registry(state) as registry:
        return registry.all()


def running(worktree: Path, name: str = "server.pid") -> bool:
    return processes.find(int((worktree / name).read_text())) is not None
