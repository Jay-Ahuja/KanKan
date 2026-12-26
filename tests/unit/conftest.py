import pytest


@pytest.fixture(autouse=True)
def no_real_user_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that forgets to inject its state folder fails instead of using the real one."""
    for name in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, "/missing-in-tests")
    monkeypatch.delenv("PREVIEW_STATE_DIR", raising=False)
