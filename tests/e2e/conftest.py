import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.fixtures import tailscale
from tests.fixtures.projects import add_worktree, make_repository, write_program

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "dist" / "bin" / "preview"

Run = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture
def state(tmp_path: Path) -> Path:
    """This test's own state folder. The command creates it."""
    return tmp_path / "state"


@pytest.fixture
def tailscale_config(tmp_path: Path) -> Path:
    """What the stand-in tailscale answers from, and changes."""
    path = tmp_path / "tailscale.json"
    tailscale.write_config(path)
    return path


@pytest.fixture
def env(tmp_path: Path, state: Path, tailscale_config: Path) -> dict[str, str]:
    """A clean environment: temporary home and state, and the stand-in tailscale first on PATH."""
    programs = tmp_path / "bin"
    write_program(programs / "tailscale", "tailscale.py")
    home = tmp_path / "home"
    home.mkdir()
    return {
        "HOME": str(home),
        "PATH": f"{programs}:/usr/bin:/bin",
        "PREVIEW_STATE_DIR": str(state),
        "STAND_IN_TAILSCALE": str(tailscale_config),
    }


@pytest.fixture
def preview(tmp_path: Path, env: dict[str, str]) -> Run:
    """Run the built command as a user would. A stack trace fails the test."""

    def run(*args: str, cwd: Path = tmp_path) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [str(LAUNCHER), *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=30
        )
        assert "Traceback" not in result.stderr, result.stderr
        return result

    return run


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    """A worktree of the repository `shop`, on branch `feature/cart`."""
    return add_worktree(make_repository(tmp_path / "shop"), tmp_path / "cart", "feature/cart")


def serve_entries(tailscale_config: Path) -> Any:
    return json.loads(tailscale_config.read_text())["serve"]


def alive(worktree: Path, name: str) -> bool:
    """Whether the process whose PID the stand-in wrote to this file still runs."""
    pid = (worktree / name).read_text()
    result = subprocess.run(["/bin/ps", "-o", "stat=", "-p", pid], capture_output=True, text=True)
    return result.stdout.strip() not in ("", "Z")


def only_preview(preview: Run) -> dict[str, object]:
    """What `list` says about the only preview, without its memory: that keeps changing."""
    [item] = json.loads(preview("list", "--json").stdout)
    assert isinstance(item, dict)
    del item["memory"]
    return item
