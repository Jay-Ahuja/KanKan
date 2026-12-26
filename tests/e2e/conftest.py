import shlex
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "dist" / "bin" / "preview"

Run = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture
def state(tmp_path: Path) -> Path:
    """This test's own state folder. The command creates it."""
    return tmp_path / "state"


@pytest.fixture
def env(tmp_path: Path, state: Path) -> dict[str, str]:
    """A clean environment: temporary home and state, and the stand-in tailscale first on PATH."""
    programs = tmp_path / "bin"
    programs.mkdir()
    tailscale = programs / "tailscale"
    script = ROOT / "tests" / "fixtures" / "tailscale.py"
    tailscale.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"\n'
    )
    tailscale.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    return {
        "HOME": str(home),
        "PATH": f"{programs}:/usr/bin:/bin",
        "PREVIEW_STATE_DIR": str(state),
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
