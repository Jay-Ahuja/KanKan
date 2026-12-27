"""AC20: two worktrees of one repository run at once, and stopping one leaves the other running.

First with a sample app, then with daydreamer, from a temporary clone (spec decision 26). The
real repository is only cloned from, and its env files, which Git ignores, are never read.
"""

import json
import os
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from tests.fixtures.projects import VITE_PROJECT, git, make_repository
from tests.live.conftest import LAUNCHER, Run, open_url

DAYDREAMER = Path.home() / ".t3" / "projects" / "daydreamer"
# Vite and Next.js both serve the files in public/ as they are.
MARK = "which-worktree.txt"


def repository(name: str, folder: Path) -> Path:
    if name == "sample":
        page = {"index.html": "<!doctype html><title>Sample</title>"}
        return make_repository(folder / "main", VITE_PROJECT | page)
    git(folder, "clone", "--quiet", "--no-hardlinks", str(DAYDREAMER), "main")
    # Nothing that runs in the clone can find its way back.
    git(folder / "main", "remote", "remove", "origin")
    return folder / "main"


@pytest.fixture(params=["sample", "daydreamer"])
def two_worktrees(request: pytest.FixtureRequest) -> Iterator[list[Path]]:
    """Two worktrees, installed with the command that `preview start` prints. Always deleted."""
    with tempfile.TemporaryDirectory(prefix="preview-live-") as name:
        folder = Path(name).resolve()
        main = repository(request.param, folder)
        env = os.environ | {
            "PREVIEW_STATE_DIR": str(folder / "state"),
            "npm_config_cache": str(folder / "npm-cache"),
            "npm_config_audit": "false",
            "npm_config_fund": "false",
        }

        def install(branch: str) -> Path:
            worktree = folder / branch
            git(main, "worktree", "add", "--quiet", "-b", f"check/{branch}", str(worktree))
            refused = subprocess.run(
                [str(LAUNCHER), "start"], cwd=worktree, env=env, capture_output=True, text=True
            )
            assert "not installed" in refused.stderr, refused.stderr
            command = refused.stderr.splitlines()[-1].strip()
            if request.param == "daydreamer":
                assert command.endswith("npm ci")
            result = subprocess.run(
                ["/bin/sh", "-c", command], env=env, capture_output=True, text=True, timeout=400
            )
            assert result.returncode == 0, result.stderr
            (worktree / "public").mkdir(exist_ok=True)
            (worktree / "public" / MARK).write_text(branch)
            return worktree

        with ThreadPoolExecutor() as pool:
            yield list(pool.map(install, ["one", "two"]))


# `preview` comes last, so that its servers are stopped before the worktrees are deleted.
def test_two_worktrees_run_together_and_stop_apart(two_worktrees: list[Path], preview: Run) -> None:
    one, two = two_worktrees
    with ThreadPoolExecutor() as pool:
        started = list(pool.map(lambda worktree: preview(worktree, "start", "--json"), (one, two)))
    for result in started:
        assert result.returncode == 0, result.stderr
    first, second = (json.loads(result.stdout) for result in started)
    assert first["url"] != second["url"]

    def works(item: dict[str, str], worktree: Path) -> None:
        """Its page loads, and it is the one of this worktree."""
        assert open_url(item["url"])[0] == "200"
        assert open_url(f"{item['url']}/{MARK}") == ("200", worktree.name)

    def statuses() -> dict[str, str]:
        listed = json.loads(preview(one, "list", "--json").stdout)
        return {item["id"]: item["status"] for item in listed}

    works(first, one)
    works(second, two)
    assert statuses() == {first["id"]: "running", second["id"]: "running"}

    assert preview(one, "stop").stdout == f"Stopped {first['id']}.\n"
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", urlsplit(first["url"]).port or 0), timeout=5)
    works(second, two)
    assert statuses() == {first["id"]: "stopped", second["id"]: "running"}
