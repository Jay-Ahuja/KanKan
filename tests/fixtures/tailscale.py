"""Stand-in for the `tailscale` program.

Output shapes were read from the real 1.106.7 CLI on 2026-12-26; tests/live checks they still
match. It answers only the commands seen so far and fails on everything else, so a new command
must be added here from real output first.

Its configuration lives in the file named by STAND_IN_TAILSCALE, written by `write_config`.
"""

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

NAME = "test-mac.example.ts.net"
STATUS: dict[str, Any] = {
    "BackendState": "Running",
    # Not an address of this machine: nothing here can listen on it.
    "Self": {"DNSName": f"{NAME}.", "Online": True, "TailscaleIPs": ["100.64.0.1"]},
}
# Entries that belong to someone else and must never change.
SERVE_STATUS: dict[str, Any] = {
    "TCP": {"443": {"HTTPS": True}},
    "Web": {f"{NAME}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:4320"}}}},
}
NO_ENTRY = "handler does not exist"


def add_entry(serve: dict[str, Any], name: str, port: int, target: str) -> None:
    serve["TCP"][str(port)] = {"HTTPS": True}
    serve["Web"][f"{name}:{port}"] = {"Handlers": {"/": {"Proxy": target}}}


def remove_entry(serve: dict[str, Any], name: str, port: int) -> None:
    del serve["TCP"][str(port)]
    del serve["Web"][f"{name}:{port}"]


def write_config(path: Path, **changes: Any) -> None:
    """Start from the usual configuration. `serve_fails=True` refuses every change to it."""
    path.write_text(json.dumps({"status": STATUS, "serve": SERVE_STATUS} | changes))


def main(argv: list[str]) -> int:
    path = Path(os.environ["STAND_IN_TAILSCALE"])
    config = json.loads(path.read_text())
    serve = config["serve"]
    if argv == ["status", "--json"]:
        print(json.dumps(config["status"]))
        return 0
    if argv == ["serve", "status", "--json"]:
        print(json.dumps(serve))
        return 0
    command = " ".join(argv)
    added = re.fullmatch(r"serve --bg --https=(\d+) (http://127\.0\.0\.1:\d+)", command)
    removed = re.fullmatch(r"serve --https=(\d+) off", command)
    if not added and not removed:
        print(f"stand-in tailscale: unsupported command: {argv}", file=sys.stderr)
        return 2
    if config.get("serve_fails"):
        print("stand-in tailscale: told to fail", file=sys.stderr)
        return 1
    if added:
        add_entry(serve, NAME, int(added[1]), added[2])
    elif removed:
        if removed[1] not in serve["TCP"]:
            print(f"error: failed to remove web serve: {NO_ENTRY}", file=sys.stderr)
            return 1
        remove_entry(serve, NAME, int(removed[1]))
    # In one step, so that a command reading it meanwhile never sees half a file.
    new = path.with_suffix(f".{os.getpid()}")
    new.write_text(json.dumps(config))
    new.replace(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
