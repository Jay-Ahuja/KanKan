import socket

import pytest

from preview import ports
from preview.errors import PreviewError


@pytest.mark.parametrize("address", ["127.0.0.1", "0.0.0.0", "::1", "::"])  # noqa: S104 - never listens
def test_a_port_in_use_on_any_local_address_is_skipped(address: str) -> None:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    with socket.socket(family) as other:
        other.bind((address, 0))
        port = other.getsockname()[1]
        assert ports.pick(port, set(), []) in ports.PORTS
    assert ports.pick(port, set(), []) == port


def test_a_port_in_use_on_the_tailscale_address_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ports, "_is_bound", lambda *at: at == ("100.64.0.1", 3000))
    assert ports.pick(None, set(), []) == 3000
    assert ports.pick(None, set(), ["100.64.0.1"]) == 3001


def test_an_address_this_mac_does_not_have_blocks_nothing() -> None:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    assert ports.pick(port, set(), ["100.64.0.1"]) == port


def test_a_port_whose_connections_just_closed_is_free() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port)) as client:
            accepted, _ = server.accept()
            accepted.close()  # The side that closes first keeps the port waiting.
            assert client.recv(1) == b""
    with socket.socket() as strict, pytest.raises(OSError, match="in use"):
        strict.bind(("127.0.0.1", port))
    assert ports.pick(port, set(), []) == port


def test_taken_ports_are_skipped_until_none_is_left() -> None:
    first = ports.pick(None, set(), [])
    assert ports.pick(None, {first}, []) > first
    assert ports.pick(first, {first}, []) != first
    with pytest.raises(PreviewError, match="Every port from 3000 to 3999 is taken"):
        ports.pick(first, set(ports.PORTS), [])
