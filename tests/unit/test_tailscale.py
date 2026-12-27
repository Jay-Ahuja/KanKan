from pathlib import Path

import pytest

from kankan import programs, tailscale
from kankan.errors import PreviewError
from tests.fixtures import tailscale as stand_in
from tests.fixtures.tailscale import NAME, SERVE_STATUS, STATUS, write_config


def write_tailscale(folder: Path, script: str) -> None:
    """Replace the stand-in with a program that misbehaves."""
    (folder / "bin" / "tailscale").write_text(f"#!/bin/sh\n{script}\n")


def test_a_connected_mac_gives_its_name_and_addresses(tailscale_config: Path) -> None:
    tailnet = tailscale.connected()
    assert tailnet == tailscale.Tailnet(NAME, ("100.64.0.1",))
    assert tailnet.url(3100) == f"https://{NAME}:3100"


def test_a_missing_name_is_reported(tailscale_config: Path) -> None:
    write_config(tailscale_config, status=STATUS | {"Self": {"DNSName": "", "Online": True}})
    with pytest.raises(PreviewError, match="no name for this Mac"):
        tailscale.connected()


def test_a_missing_failing_or_slow_tailscale_is_reported(
    tailscale_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert tailscale.tailnet().name == NAME
    write_tailscale(tmp_path, "echo 'daemon is not running' >&2; exit 1")
    with pytest.raises(PreviewError, match=r"`tailscale status --json` failed: daemon is not"):
        tailscale.tailnet()
    write_tailscale(tmp_path, "echo 'not json'")
    with pytest.raises(PreviewError, match="Can't read the answer of `tailscale status`"):
        tailscale.tailnet()
    monkeypatch.setattr(programs, "TIMEOUT", 0.2)
    write_tailscale(tmp_path, "exec sleep 20")
    with pytest.raises(PreviewError, match="didn't answer within"):
        tailscale.tailnet()
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    with pytest.raises(PreviewError, match="Can't find the tailscale command"):
        tailscale.tailnet()


def test_only_the_exact_private_entry_counts_as_ours() -> None:
    def entry(**changes: object) -> tailscale.ServeConfig:
        config = {"TCP": dict(SERVE_STATUS["TCP"]), "Web": dict(SERVE_STATUS["Web"])}
        stand_in.add_entry(config, NAME, 3100, "http://127.0.0.1:3100")
        return tailscale.ServeConfig(config | changes)

    assert entry().ports() == {443, 3100}
    assert entry().is_ours(3100)
    assert not entry().is_ours(3101)
    assert not entry().is_ours(443)
    site = f"{NAME}:3100"
    # AllowFunnel's shape is from Tailscale's source. It was never seen here: Funnel stays off.
    assert not entry(AllowFunnel={site: True}).is_ours(3100)
    assert entry(AllowFunnel={site: False}).is_ours(3100)
    assert not entry(TCP={"3100": {"HTTP": True}}).is_ours(3100)
    extra = {"/": {"Proxy": "http://127.0.0.1:3100"}, "/api": {"Proxy": "http://127.0.0.1:9000"}}
    assert not entry(Web={site: {"Handlers": extra}}).is_ours(3100)
    assert tailscale.ServeConfig({}).ports() == set()
    assert not tailscale.ServeConfig({}).is_ours(3100)
