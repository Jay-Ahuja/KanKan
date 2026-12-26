"""Checks that the stand-in still behaves like the real Tailscale on this machine."""

import copy
import subprocess

from tests.fixtures import tailscale as stand_in
from tests.live.conftest import tailscale_json


def test_the_stand_in_still_matches_the_real_status() -> None:
    real = tailscale_json("status")
    assert real["BackendState"] == "Running"
    assert real["Self"]["DNSName"].endswith(".ts.net.")
    assert stand_in.STATUS.keys() <= real.keys()
    assert stand_in.STATUS["Self"].keys() <= real["Self"].keys()
    assert any(address.startswith("100.") for address in real["Self"]["TailscaleIPs"])


def test_the_stand_in_still_matches_the_real_serve_status() -> None:
    real = tailscale_json("serve", "status")
    assert stand_in.SERVE_STATUS.keys() <= real.keys()
    assert real["TCP"]["443"] == {"HTTPS": True}
    [site] = [value for name, value in real["Web"].items() if name.endswith(":443")]
    assert site["Handlers"]["/"].keys() == {"Proxy"}


def test_funnel_is_off() -> None:
    assert not any(tailscale_json("serve", "status").get("AllowFunnel", {}).values())


def serve(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["tailscale", "serve", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_adding_and_removing_an_entry_matches_the_stand_in() -> None:
    before = tailscale_json("serve", "status")
    name = tailscale_json("status")["Self"]["DNSName"].rstrip(".")
    port = next(port for port in range(3999, 2999, -1) if str(port) not in before["TCP"])
    try:
        added = serve("--bg", f"--https={port}", f"http://127.0.0.1:{port}")
        during = tailscale_json("serve", "status")
    finally:
        removed = serve(f"--https={port}", "off")
    assert added.returncode == 0, added.stderr
    assert removed.returncode == 0, removed.stderr
    assert tailscale_json("serve", "status") == before

    expected = copy.deepcopy(before)
    stand_in.add_entry(expected, name, port, f"http://127.0.0.1:{port}")
    assert during == expected
    stand_in.remove_entry(expected, name, port)
    assert expected == before

    missing = serve(f"--https={port}", "off")
    assert missing.returncode == 1
    assert stand_in.NO_ENTRY in missing.stderr
