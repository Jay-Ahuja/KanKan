import base64
import json
import os
import socket
import ssl
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

LAUNCHER = Path(__file__).resolve().parents[2] / "dist" / "bin" / "kankan"
# Run in a worktree: run(worktree, "start").
Run = Callable[..., subprocess.CompletedProcess[str]]
PING = "(ping)"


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
    return os.environ | {"KANKAN_STATE_DIR": str(tmp_path / "state")}


@pytest.fixture
def kankan(env: dict[str, str]) -> Iterator[Run]:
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


@contextmanager
def live_reload(url: str, path: str, *headers: str) -> Iterator[tuple[int, Iterator[str]]]:
    """Open a live-reload connection as a page opened at this URL does.

    Gives the status of the answer (101 when accepted) and the messages that follow, with PING
    for each ping that was answered. `headers` are sent besides the usual ones.
    """
    host = urlsplit(url).hostname or ""
    # macOS keeps its CA certificates here. This Mac's python3 doesn't look there by itself.
    context = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    plain = socket.create_connection((host, urlsplit(url).port or 0), timeout=30)
    with context.wrap_socket(plain, server_hostname=host) as connection:
        request = [
            f"GET {path} HTTP/1.1",
            f"Host: {urlsplit(url).netloc}",
            f"Origin: {url}",
            "Connection: Upgrade",
            "Upgrade: websocket",
            "Sec-WebSocket-Version: 13",
            f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}",
            *headers,
        ]
        connection.sendall("\r\n".join([*request, "", ""]).encode())
        with connection.makefile("rb") as stream:
            status = int(stream.readline().split()[1])
            while stream.readline().strip():
                pass

            def messages() -> Iterator[str]:
                while True:
                    start = stream.read(2)
                    assert len(start) == 2, "the server dropped the connection"
                    kind, size = start[0] & 0x0F, start[1]
                    if size >= 126:
                        size = int.from_bytes(stream.read(2 if size == 126 else 8))
                    content = stream.read(size)
                    assert kind != 0x8, f"the server closed the connection: {content!r}"
                    if kind == 0x9:
                        # As a browser does: servers drop a page that doesn't answer. The four
                        # zeros are the key that a client must mask its content with.
                        connection.sendall(bytes([0x8A, 0x80 | size, 0, 0, 0, 0]) + content)
                        yield PING
                    else:
                        yield content.decode(errors="replace")

            yield status, messages()
