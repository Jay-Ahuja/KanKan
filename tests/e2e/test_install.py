"""install.sh as a user runs it, in a temporary home, and the command it installs."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from tests.e2e.conftest import ROOT, serve_entries

# Run directly, as the README says: this fails if the script loses its executable bit.
SCRIPT = shlex.quote(str(ROOT / "install.sh"))


@pytest.fixture
def home(env: dict[str, str], tmp_path: Path) -> Path:
    """The home that install.sh sees, with a python3 that is new enough on PATH."""
    write_python(tmp_path, [sys.executable])
    # The installed command must find its state in this home by itself.
    del env["PREVIEW_STATE_DIR"]
    env["PATH"] = f"{env['HOME']}/.local/bin:{env['PATH']}"
    return Path(env["HOME"])


def write_python(tmp_path: Path, command: list[str]) -> Path:
    path = tmp_path / "bin" / "python3"
    path.write_text(f'#!/bin/sh\nexec {shlex.join(command)} "$@"\n')
    path.chmod(0o755)
    return path


def run(env: dict[str, str], cwd: Path, command: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["/bin/sh", "-c", command],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert "Traceback" not in result.stderr, result.stderr
    return result


def test_install_use_reinstall_and_uninstall(
    env: dict[str, str], home: Path, worktree: Path, tailscale_config: Path
) -> None:
    entries = serve_entries(tailscale_config)
    # From a worktree with a file that must not be imported.
    (worktree / "argparse.py").write_text("raise SystemExit('imported from the worktree')\n")
    installed = run(env, worktree, SCRIPT)
    assert installed.returncode == 0, installed.stderr
    assert (home / ".codex/AGENTS.md").is_file()

    started = run(env, worktree, "preview start --json")
    assert started.returncode == 0, started.stderr
    preview_id = json.loads(started.stdout)["id"]
    try:
        refused = run(env, worktree, f"{SCRIPT} --uninstall")
        assert refused.returncode == 1
        assert f"preview stop {preview_id}" in refused.stderr
        # Installing again doesn't disturb what runs. By sh, which must work too.
        again = run(env, worktree, f"/bin/sh {SCRIPT}")
        assert again.returncode == 0, again.stderr
        [item] = json.loads(run(env, worktree, "preview list --json").stdout)
        assert item["status"] == "running"
    finally:
        stopped = run(env, worktree, "preview stop")
    assert stopped.stdout == f"Stopped {preview_id}.\n"

    removed = run(env, worktree, f"{SCRIPT} --uninstall")
    assert removed.returncode == 0, removed.stderr
    assert run(env, worktree, "preview list").returncode == 127
    assert not (home / ".codex/AGENTS.md").exists()
    assert serve_entries(tailscale_config) == entries


def test_an_old_or_missing_python_is_refused(
    env: dict[str, str], home: Path, tmp_path: Path
) -> None:
    # The real check, run by a Python that says it is 3.10.
    pretend = "import sys; sys.version_info = (3, 10, 9); exec(sys.argv[2])"
    python = write_python(tmp_path, [sys.executable, "-c", pretend])
    old = run(env, tmp_path, SCRIPT)
    python.unlink()
    # Without /usr/bin, which has a python3. The script needs one other program from there.
    (python.parent / "dirname").symlink_to("/usr/bin/dirname")
    env["PATH"] = f"{python.parent}:/bin"
    missing = run(env, tmp_path, SCRIPT)
    for result in (old, missing):
        assert result.returncode == 1
        assert "needs Python 3.11 or newer" in result.stderr
    assert list(home.iterdir()) == []
