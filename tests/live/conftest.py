import json
import subprocess
from collections.abc import Iterator
from typing import Any

import pytest


def tailscale_json(*args: str) -> Any:
    result = subprocess.run(
        ["tailscale", *args, "--json"], capture_output=True, text=True, check=True
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="session", autouse=True)
def serve_config_is_left_as_it_was() -> Iterator[None]:
    """AC21: a live run ends with exactly the Serve configuration it started with."""
    before = tailscale_json("serve", "status")
    yield
    assert tailscale_json("serve", "status") == before
