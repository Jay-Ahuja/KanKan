"""Real worktrees of every framework but Vite, reached through this Mac's real Tailscale.

They are installed in temporary folders with the very command that `kankan start` prints. The
spec approves these packages for sample apps.
"""

import json
import os
import re
import socket
import socketserver
import subprocess
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from tests.fixtures.projects import git, make_repository
from tests.live.conftest import LAUNCHER, PING, Run, live_reload, open_url

PAGE = "export default function Page() {{ return <h1>{}</h1> }}\n"
REACT_PACKAGE = {
    "dependencies": {"react": "^19", "react-dom": "^19", "react-scripts": "5.0.1"},
    # As in every project that Create React App makes. Without it, react-scripts adds one itself.
    "browserslist": ["last 1 chrome version"],
}
PROJECTS = {
    "next": {
        "package.json": json.dumps(
            {"dependencies": {"next": "16.5.3", "react": "^19", "react-dom": "^19"}}
        ),
        "app/layout.js": "export default function Layout({ children }) "
        "{ return <html><body>{children}</body></html> }\n",
        "app/page.js": PAGE.format("Hello from Next.js"),
        "next.config.js": "module.exports = {}\n",
    },
    "cra": {
        "package.json": json.dumps(REACT_PACKAGE),
        "public/index.html": "<!doctype html><title>Create React App</title>"
        '<div id="root"></div>\n',
        "src/index.js": 'import { createRoot } from "react-dom/client";\n\n'
        'createRoot(document.getElementById("root")).render(<h1>Hello from React</h1>);\n',
    },
    "flask": {
        "requirements.txt": "flask>=3,<4\n",
        "app.py": "from flask import Flask\n\napp = Flask(__name__)\n\n\n"
        "@app.get('/')\ndef home():\n    return 'Hello from Flask'\n\n\n"
        "@app.get('/broken')\ndef broken():\n    raise RuntimeError('on purpose')\n",
    },
    "fastapi": {
        "requirements.txt": "fastapi<1\nuvicorn<1\n",
        "main.py": "from fastapi import FastAPI\n\napp = FastAPI()\n\n\n"
        "@app.get('/')\ndef home():\n    return 'Hello from FastAPI'\n",
    },
}


@pytest.fixture(scope="module")
def worktrees(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """One worktree per framework, all installed at the same time to save minutes."""
    folder = tmp_path_factory.mktemp("frameworks")
    env = os.environ | {
        "KANKAN_STATE_DIR": str(folder / "state"),
        "npm_config_cache": str(folder / "npm-cache"),
        "npm_config_audit": "false",
        "npm_config_fund": "false",
        "PIP_CACHE_DIR": str(folder / "pip-cache"),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }

    def install(name: str) -> Path:
        repository = make_repository(folder / name / "main", PROJECTS[name])
        worktree = folder / name / "worktree"
        git(repository, "worktree", "add", "--quiet", "-b", "feature", str(worktree))
        refused = subprocess.run(
            [str(LAUNCHER), "start"], cwd=worktree, env=env, capture_output=True, text=True
        )
        assert refused.returncode == 1
        assert "not installed" in refused.stderr
        command = refused.stderr.splitlines()[-1].strip()
        result = subprocess.run(
            ["/bin/sh", "-c", command], env=env, capture_output=True, text=True, timeout=240
        )
        assert result.returncode == 0, result.stderr
        return worktree.resolve()

    with ThreadPoolExecutor() as pool:
        return dict(zip(PROJECTS, pool.map(install, PROJECTS), strict=True))


def start(kankan: Run, worktree: Path) -> tuple[str, str]:
    """The URL, and what was printed besides it."""
    started = kankan(worktree, "start", "--json")
    assert started.returncode == 0, started.stderr
    return json.loads(started.stdout)["url"], started.stderr


@pytest.mark.parametrize(
    ("name", "file", "text"),
    [("flask", "app.py", "Hello from Flask"), ("fastapi", "main.py", "Hello from FastAPI")],
)
def test_a_python_worktree_is_reachable_and_reloads(
    kankan: Run, worktrees: dict[str, Path], name: str, file: str, text: str
) -> None:
    worktree = worktrees[name]
    url, warnings = start(kankan, worktree)
    assert warnings == ""
    status, page = open_url(url)
    assert (status, text in page) == ("200", True)
    if name == "flask":
        # Errors are shown without the debugger, in which any visitor could run code.
        status, page = open_url(f"{url}/broken")
        assert status == "500"
        assert "EVALEX" not in page
        assert "debugger" not in page.lower()
        assert open_url(f"{url}/?__debugger__=yes&cmd=resource&f=debugger.js")[1] == text
    source = worktree / file
    source.write_text(source.read_text().replace("Hello from", "Changed in"))
    deadline = time.monotonic() + 30
    while (
        "Changed in"
        not in subprocess.run(["curl", "-s", url], capture_output=True, text=True).stdout
    ):
        assert time.monotonic() < deadline, "the change never showed"
        time.sleep(0.5)
    assert kankan(worktree, "stop").returncode == 0
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", urlsplit(url).port or 0), timeout=5)


def live_reload_path(url: str) -> str:
    """Where the page's own scripts connect to for live reload. Next.js versions differ."""
    page = open_url(url)[1]
    scripts = set(re.findall(r'"(/_next/static/[^"\\]+\.js[^"\\]*)"', page))
    assert scripts, page
    text = "\n".join(open_url(f"{url}{script}")[1] for script in sorted(scripts))
    paths: set[str] = set(re.findall(r"/_next/[\w-]*hmr\b[\w-]*", text))
    assert len(paths) == 1, (paths, set(re.findall(r".{0,60}hmr.{0,60}", text)))
    request = re.search(r'__next_r\s*=\s*"([^"]+)"', page)
    return paths.pop() + (f"?id={request[1]}" if request else "")


def test_next_live_reload_works_once_the_printed_line_is_added(
    kankan: Run, worktrees: dict[str, Path]
) -> None:
    worktree = worktrees["next"]
    url, warnings = start(kankan, worktree)
    status, page = open_url(url)
    assert (status, "Hello from Next.js" in page) == ("200", True)
    line = warnings.splitlines()[-1].strip()
    assert line == f'allowedDevOrigins: ["{urlsplit(url).hostname}"],'
    from_page = f"Origin: {url}"
    probe = f"{url}/_next/static/anything.js"
    assert (open_url(probe, from_page)[0], open_url(probe)[0]) == ("403", "404")
    with live_reload(url, live_reload_path(url)) as (answer, _):
        # Next.js hangs up instead of answering, which Tailscale turned into 502 on 2026-12-26.
        assert answer != 101

    (worktree / "next.config.js").write_text(f"module.exports = {{\n  {line}\n}}\n")
    restarted = kankan(worktree, "restart")
    assert (restarted.returncode, restarted.stderr) == (0, "")
    assert "Hello from Next.js" in open_url(url)[1]
    assert open_url(probe, from_page)[0] == "404"
    with live_reload(url, live_reload_path(url)) as (answer, messages):
        assert answer == 101
        (worktree / "app" / "page.js").write_text(PAGE.format("Changed in Next.js"))
        seen = []
        for message in messages:
            seen.append(message)
            if "serverComponentChanges" in message:
                break
            assert len(seen) < 100, seen
    assert "Changed in Next.js" in open_url(url)[1]


@pytest.fixture
def react_worktree(worktrees: dict[str, Path]) -> Path:
    """The Create React App worktree as it was committed, whatever an earlier test changed."""
    worktree = worktrees["cra"]
    git(worktree, "checkout", "--quiet", "--", ".")
    (worktree / "kankan.toml").unlink(missing_ok=True)
    return worktree


def test_a_create_react_app_worktree_is_reachable_and_reloads(
    kankan: Run, react_worktree: Path
) -> None:
    worktree = react_worktree
    url, warnings = start(kankan, worktree)
    assert warnings == ""
    status, page = open_url(url)
    assert (status, "<title>Create React App</title>" in page) == ("200", True)
    [script] = re.findall(r'src="(/static/js/[^"]+)"', page)
    assert "Hello from React" in open_url(f"{url}{script}")[1]
    with live_reload(url, "/ws") as (answer, messages):
        assert answer == 101
        # A page stays connected for as long as it answers. Without answers it is gone by now.
        for _ in range(3):
            assert PING in messages
        source = worktree / "src" / "index.js"
        source.write_text(source.read_text().replace("Hello from", "Changed in"))
        seen = []
        for message in messages:
            if message == PING:
                continue
            seen.append(message)
            # Every connection starts with an "ok". The one after "invalid" is for the change.
            if '"ok"' in message and any('"invalid"' in earlier for earlier in seen):
                break
            assert len(seen) < 100, seen
    assert "Changed in React" in open_url(f"{url}{script}")[1]
    assert kankan(worktree, "stop").returncode == 0
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", urlsplit(url).port or 0), timeout=5)


class Backend(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()
        self.wfile.write(f"The backend got {self.path}".encode())


@pytest.fixture
def backend() -> Iterator[str]:
    """The URL of a running server for `proxy` to lead to."""
    # Not HTTPServer, which looks up this Mac's name first: slow here (see Gotchas).
    with socketserver.TCPServer(("127.0.0.1", 0), Backend) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        yield f"http://127.0.0.1:{server.server_address[1]}"
        server.shutdown()
        thread.join()


def test_create_react_app_with_a_proxy_works_once_the_printed_line_is_added(
    kankan: Run, react_worktree: Path, backend: str
) -> None:
    worktree = react_worktree
    package = REACT_PACKAGE | {"proxy": backend}
    (worktree / "package.json").write_text(json.dumps(package))
    refused = kankan(worktree, "start")
    assert refused.returncode == 1
    line = refused.stderr.splitlines()[-1].strip()
    assert line == 'env = { DANGEROUSLY_DISABLE_HOST_CHECK = "true" }'
    (worktree / "kankan.toml").write_text(f"{line}\n")

    # The line is needed: this server doesn't get to see it, and can't start.
    without = "unset DANGEROUSLY_DISABLE_HOST_CHECK; exec node_modules/.bin/react-scripts start"
    unaided = kankan(worktree, "start", "--", "sh", "-c", without)
    assert unaided.returncode == 1, unaided.stdout
    assert "ended with exit code 1 before it answered" in unaided.stderr
    assert "options.allowedHosts[0] should be a non-empty string" in unaided.stderr

    url, warnings = start(kankan, worktree)
    assert warnings == ""
    status, page = open_url(url)
    assert (status, "<title>Create React App</title>" in page) == ("200", True)
    assert open_url(f"{url}/api/cart") == ("200", "The backend got /api/cart")
    with live_reload(url, "/ws") as (answer, _):
        assert answer == 101
