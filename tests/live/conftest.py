import json
import os
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

LAUNCHER = Path(__file__).resolve().parents[2] / "dist" / "bin" / "preview"
# Run in a worktree: run(worktree, "start").
Run = Callable[..., subprocess.CompletedProcess[str]]


def tailscale_json(*args: str) -> Any:
    result = subprocess.run(
        ["tailscale", *args, "--json"], capture_output=True, text=True, check=True
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="session", autouse=True)
def serve_config_is_left_as_it_was() -> Iterator[None]:
    """AC21: a live run ends with exactly the Serve configuration it started with."""
    before = tailscale_json("serve", "status")
    # The two entries that others on this Mac depend on. Without them this would prove little.
    assert before["TCP"].keys() >= {"443", "10443"}
    yield
    after = tailscale_json("serve", "status")
    assert after == before
    assert not any(after.get("AllowFunnel", {}).values())


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    return os.environ | {"PREVIEW_STATE_DIR": str(tmp_path / "state")}


@pytest.fixture
def preview(env: dict[str, str]) -> Iterator[Run]:
    """Run the built command in a worktree. Every preview it started is stopped at the end."""
    used = set()

    def run(worktree: Path, *args: str) -> subprocess.CompletedProcess[str]:
        used.add(worktree)
        return subprocess.run(
            [str(LAUNCHER), *args],
            cwd=worktree,
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )

    yield run
    for worktree in list(used):
        run(worktree, "stop")


def open_url(url: str, *headers: str) -> tuple[str, str]:
    """Status and body, by curl: this Mac's python3 has no CA certificates."""
    options = [option for header in headers for option in ("--header", header)]
    result = subprocess.run(
        [
            *("curl", "--silent", "--show-error", "--max-time", "30", "-w", "\n%{http_code}"),
            *(*options, url),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    body, _, status = result.stdout.rpartition("\n")
    return status, body
