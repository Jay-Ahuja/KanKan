"""One real Vite worktree, reached through this Mac's real Tailscale."""

import http.client
import json
import re
import subprocess
from pathlib import Path

import pytest

from tests.fixtures.projects import git, make_repository
from tests.live.conftest import LAUNCHER, Run, live_reload, open_url, tailscale_json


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


def test_a_vite_worktree_is_reachable_until_it_is_stopped(
    kankan: Run, worktree: Path, env: dict[str, str]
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
    [item] = json.loads(kankan(worktree, "list", "--json").stdout)
    assert item["status"] == "running", started.stdout
    assert item.pop("memory") > 0  # start doesn't print it
    url = item["url"]
    assert url in started.stdout
    assert kankan(worktree, "url").stdout == f"{url}\n"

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
    stopped = kankan(worktree, "stop")
    assert (stopped.returncode, stopped.stdout) == (0, f"Stopped {item['id']}.\n")
    assert tailscale_json("serve", "status") == before
    with pytest.raises(ConnectionRefusedError):
        http.client.HTTPConnection("127.0.0.1", item["port"], timeout=5).connect()
    # The port is free at once, so the same preview comes back at the same URL.
    assert json.loads(kankan(worktree, "start", "--json").stdout) == item
    assert open_url(url)[0] == "200"
    restarted = kankan(worktree, "restart")
    assert restarted.stdout == f"{item['id']} is running.\n{url}\n", restarted.stderr
    assert open_url(url)[0] == "200"


def test_vite_live_reload_works_through_the_url(kankan: Run, worktree: Path) -> None:
    started = kankan(worktree, "start", "--json")
    assert (started.returncode, started.stderr) == (0, "")
    url = json.loads(started.stdout)["url"]
    assert "<title>Live preview</title>" in open_url(url)[1]
    # The page's script knows the token, without which Vite refuses a browser.
    [token] = re.findall(r'wsToken = "([^"]+)"', open_url(f"{url}/@vite/client")[1])
    protocol = "Sec-WebSocket-Protocol: vite-hmr"
    with live_reload(url, "/?token=wrong", protocol) as (answer, _):
        assert answer != 101
    with live_reload(url, f"/?token={token}", protocol) as (answer, messages):
        assert answer == 101
        assert json.loads(next(messages)) == {"type": "connected"}
        (worktree / "index.html").write_text("<!doctype html><title>Changed page</title>")
        seen = []
        for message in messages:
            seen.append(message)
            if '"full-reload"' in message:
                break
            assert len(seen) < 100, seen
    assert "<title>Changed page</title>" in open_url(url)[1]
