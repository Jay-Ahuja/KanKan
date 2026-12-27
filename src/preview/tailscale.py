"""The few `tailscale` commands preview uses.

Never `funnel`, never `serve reset`, and only single `--https=<port>` entries on preview's ports.
"""

import json
import subprocess
from dataclasses import dataclass
from typing import Any

from preview.errors import PreviewError

# Adding an entry can wait for a person to approve HTTPS in a browser. Don't wait with it.
TIMEOUT = 20


@dataclass(frozen=True)
class Tailnet:
    """This Mac's place on the tailnet."""

    name: str
    addresses: tuple[str, ...]

    def url(self, port: int) -> str:
        return f"https://{self.name}:{port}"


def connected() -> Tailnet:
    """This Mac's name and addresses. Fails unless Tailscale is connected."""
    status = _json("status")
    self_ = status.get("Self") or {}
    state = status.get("BackendState")
    if state != "Running" or not self_.get("Online"):
        detail = "offline" if state == "Running" else state
        raise PreviewError(
            f"Tailscale is not connected ({detail}). Connect it, then run this again."
        )
    return _tailnet(status)


def tailnet() -> Tailnet:
    """This Mac's name and addresses, connected or not."""
    return _tailnet(_json("status"))


@dataclass(frozen=True)
class ServeConfig:
    raw: dict[str, Any]

    def ports(self) -> set[int]:
        return {int(port) for port in self.raw.get("TCP") or {}}

    def is_ours(self, port: int) -> bool:
        """Whether the port's Serve entry is exactly the one preview adds, and private."""
        sites = {
            name: site
            for name, site in (self.raw.get("Web") or {}).items()
            if name.endswith(f":{port}")
        }
        public = self.raw.get("AllowFunnel") or {}
        return (
            (self.raw.get("TCP") or {}).get(str(port)) == {"HTTPS": True}
            and list(sites.values()) == [{"Handlers": {"/": {"Proxy": _target(port)}}}]
            and not any(public.get(name) for name in sites)
        )


def serve_config() -> ServeConfig:
    return ServeConfig(_json("serve", "status"))


def add_entry(port: int) -> None:
    """Add the port's Serve entry. Fails if it has one: adding would replace it."""
    if port in serve_config().ports():
        raise PreviewError(
            f"In the meantime someone else added a Serve entry on port {port}. "
            "Run `preview start` again to use another port."
        )
    _run("serve", "--bg", f"--https={port}", _target(port))


def remove_entry(port: int) -> str | None:
    """Remove the port's Serve entry if it is ours. Returns a warning if it isn't."""
    config = serve_config()
    if port not in config.ports():
        return None
    if warning := foreign_entry(config, port):
        return warning
    _run("serve", f"--https={port}", "off")
    return None


def foreign_entry(config: ServeConfig, port: int) -> str | None:
    """A warning if the port has a Serve entry that isn't ours, and so has to stay."""
    if port not in config.ports() or config.is_ours(port):
        return None
    return f"The Serve entry on port {port} was changed by someone else, so it was left alone."


def _target(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def _tailnet(status: dict[str, Any]) -> Tailnet:
    self_ = status.get("Self") or {}
    name = str(self_.get("DNSName") or "").rstrip(".")
    if not name:
        raise PreviewError("Tailscale has no name for this Mac. Sign in to Tailscale first.")
    return Tailnet(name, tuple(self_.get("TailscaleIPs") or ()))


def _json(*args: str) -> dict[str, Any]:
    output = _run(*args, "--json")
    try:
        value = json.loads(output)
    except ValueError as error:
        raise PreviewError(f"Can't read the answer of `tailscale {' '.join(args)}`.") from error
    return value if isinstance(value, dict) else {}


def _run(*args: str) -> str:
    command = f"tailscale {' '.join(args)}"
    try:
        result = subprocess.run(
            ["tailscale", *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
        )
    except FileNotFoundError as error:
        raise PreviewError("Can't find the tailscale command. Check your PATH.") from error
    except subprocess.TimeoutExpired as error:
        raise PreviewError(f"`{command}` didn't answer within {TIMEOUT} seconds.") from error
    if result.returncode != 0:
        raise PreviewError(f"`{command}` failed: {result.stderr.strip() or 'no message'}")
    return result.stdout
