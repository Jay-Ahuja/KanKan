"""Stand-in for the `tailscale` program.

Output shapes were read from the real 1.106.7 CLI on 2026-12-26; tests/live checks they still
match. It answers only the read commands seen so far and fails on everything else, so a new
command must be added here from real output first.
"""

import json
import sys

STATUS = {
    "BackendState": "Running",
    "Self": {"DNSName": "test-mac.example.ts.net.", "Online": True},
}
# Entries that belong to someone else and must never change.
SERVE_STATUS = {
    "TCP": {"443": {"HTTPS": True}},
    "Web": {"test-mac.example.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:4320"}}}},
}


def main(argv: list[str]) -> int:
    if argv == ["status", "--json"]:
        print(json.dumps(STATUS))
        return 0
    if argv == ["serve", "status", "--json"]:
        print(json.dumps(SERVE_STATUS))
        return 0
    print(f"stand-in tailscale: unsupported command: {argv}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
