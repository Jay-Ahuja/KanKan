"""Choosing a free port."""

import errno
import socket
from collections.abc import Collection

from preview.errors import PreviewError

PORTS = range(3000, 4000)
HOST = "127.0.0.1"


def pick(preferred: int | None, taken: Collection[int], tailnet_addresses: Collection[str]) -> int:
    """The preferred port if it is free, otherwise the lowest free one."""
    candidates = [*([preferred] if preferred else []), *PORTS]
    for port in candidates:
        if port not in taken and not in_use(port, tailnet_addresses):
            return port
    raise PreviewError(
        f"Every port from {PORTS[0]} to {PORTS[-1]} is taken. Stop something that uses one."
    )


def in_use(port: int, tailnet_addresses: Collection[str]) -> bool:
    """Whether any program listens on the port where it would clash with a preview."""
    # A listener on one address doesn't stop another address from being bound, so try each one
    # where a clash would matter.
    everywhere = ("0.0.0.0", "::")  # noqa: S104 - only bound for a moment, never listened on
    return any(
        _is_bound(address, port) for address in (HOST, "::1", *everywhere, *tailnet_addresses)
    )


def _is_bound(address: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        # Without this, connections that closed in the last minute make a port look busy. macOS
        # still refuses a port that something listens on at the same address.
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((address, port))
        except OSError as error:
            # An address this Mac doesn't have can't be in use.
            return error.errno != errno.EADDRNOTAVAIL
    return False
