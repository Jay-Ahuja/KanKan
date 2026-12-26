import os
from pathlib import Path

import pytest

from tests.fixtures import tailscale
from tests.fixtures.projects import add_worktree, make_repository, write_program


@pytest.fixture(autouse=True)
def no_real_user_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that forgets to inject its state folder fails instead of using the real one."""
    for name in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, "/missing-in-tests")
    monkeypatch.delenv("PREVIEW_STATE_DIR", raising=False)
    # Without the stand-in on PATH there is no tailscale, so a test can't reach the real one.
    monkeypatch.setenv("PATH", "/usr/bin:/bin")


@pytest.fixture
def tailscale_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put the stand-in tailscale on PATH. Returns the file it answers from, and changes."""
    path = tmp_path / "tailscale.json"
    tailscale.write_config(path)
    write_program(tmp_path / "bin" / "tailscale", "tailscale.py")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("STAND_IN_TAILSCALE", str(path))
    return path


@pytest.fixture
def worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The current folder: a worktree of the repository `shop`, on branch `feature/cart`."""
    folder = add_worktree(make_repository(tmp_path / "shop"), tmp_path / "cart", "feature/cart")
    monkeypatch.chdir(folder)
    return folder
