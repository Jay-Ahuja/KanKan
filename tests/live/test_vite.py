"""One real Vite worktree, reached through this Mac's real Tailscale."""

import http.client
import json
import os
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.fixtures.projects import git, make_repository
from tests.live.conftest import tailscale_json

LAUNCHER = Path(__file__).resolve().parents[2] / "dist" / "bin" / "preview"
Run = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    """A worktree with Vite installed from npm, as the spec's approved packages allow."""
    repository = make_repository(tmp_path / "shop")
    folder = tmp_path / "cart"
    git(repository, "worktree", "add", "--quiet", "-b", "feature/cart", str(folder))
    (folder / "index.html").write_text("<!doctype html><title>Live preview</title>")
    subprocess.run(
        ["npm", "install", "--no-audit", "--no-fund", "--cache", str(tmp_path / "npm-cache")],
        cwd=folder,
        check=True,
        capture_output=True,
        timeout=100,
    )
    return folder.resolve()


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    return os.environ | {"PREVIEW_STATE_DIR": str(tmp_path / "state")}


@pytest.fixture
def preview(worktree: Path, env: dict[str, str]) -> Iterator[Run]:
    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(LAUNCHER), *args],
            cwd=worktree,
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )

    yield run
    run("stop")


def open_url(url: str) -> tuple[str, str]:
    """Status and body, by curl: this Mac's python3 has no CA certificates."""
    result = subprocess.run(
        ["curl", "--silent", "--show-error", "--max-time", "30", "-w", "\n%{http_code}", url],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    body, _, status = result.stdout.rpartition("\n")
    return status, body


def test_a_vite_worktree_is_reachable_until_it_is_stopped(
    preview: Run, worktree: Path, env: dict[str, str]
) -> None:
    before = tailscale_json("serve", "status")
    # From a real terminal, which hangs up when the shell ends.
    started = subprocess.run(
        ["/usr/bin/script", "-q", "/dev/null", "/bin/sh", "-c", f'"{LAUNCHER}" start'],
        cwd=worktree,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=90,
    )
    [item] = json.loads(preview("list", "--json").stdout)
    assert item["status"] == "running", started.stdout
    url = item["url"]
    assert url in started.stdout
    assert preview("url").stdout == f"{url}\n"

    # The app and its Serve entry use the same port number, and Vite accepts the Tailscale name.
    status, page = open_url(url)
    assert status == "200"
    assert "<title>Live preview</title>" in page
    assert "/@vite/client" in page
    assert open_url(f"{url}/@vite/client")[0] == "200"
    # Vite's hostname check is still on for every other name.
    connection = http.client.HTTPConnection("127.0.0.1", item["port"], timeout=10)
    connection.request("GET", "/", headers={"Host": "elsewhere.example.com"})
    assert connection.getresponse().status == 403
    connection.close()

    assert tailscale_json("serve", "status") != before
    stopped = preview("stop")
    assert (stopped.returncode, stopped.stdout) == (0, f"Stopped {item['id']}.\n")
    assert tailscale_json("serve", "status") == before
    with pytest.raises(ConnectionRefusedError):
        http.client.HTTPConnection("127.0.0.1", item["port"], timeout=5).connect()
    # The port is free at once, so the same preview comes back at the same URL.
    assert json.loads(preview("start", "--json").stdout) == item
    assert open_url(url)[0] == "200"
    restarted = preview("restart")
    assert restarted.stdout == f"{item['id']} is running.\n{url}\n", restarted.stderr
    assert open_url(url)[0] == "200"
