"""Read-only checks against the real Tailscale on this machine."""

from tests.fixtures import tailscale as stand_in
from tests.live.conftest import tailscale_json


def test_the_stand_in_still_matches_the_real_status() -> None:
    real = tailscale_json("status")
    assert real["BackendState"] == "Running"
    assert real["Self"]["DNSName"].endswith(".ts.net.")
    assert stand_in.STATUS.keys() <= real.keys()
    assert {"DNSName", "Online"} <= real["Self"].keys()


def test_the_stand_in_still_matches_the_real_serve_status() -> None:
    real = tailscale_json("serve", "status")
    assert stand_in.SERVE_STATUS.keys() <= real.keys()
    assert real["TCP"]["443"] == {"HTTPS": True}
    [site] = [value for name, value in real["Web"].items() if name.endswith(":443")]
    assert site["Handlers"]["/"].keys() == {"Proxy"}


def test_funnel_is_off() -> None:
    assert not any(tailscale_json("serve", "status").get("AllowFunnel", {}).values())
