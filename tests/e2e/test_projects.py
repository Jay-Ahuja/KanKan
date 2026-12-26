"""Other projects than Vite, through the built command: settings, commands and guidance."""

import json
import shlex
import sys
from pathlib import Path

from tests.e2e.conftest import Run, alive, only_preview
from tests.fixtures.projects import FIXTURES, write_program
from tests.fixtures.tailscale import NAME

SERVER = shlex.join([sys.executable, str(FIXTURES / "vite.py"), "dev"])


def environment(folder: Path) -> dict[str, str]:
    values = json.loads((folder / "environment.json").read_text())
    assert isinstance(values, dict)
    return values


def test_a_project_with_its_own_command_folder_and_env_file(
    preview: Run, worktree: Path, tmp_path: Path, state: Path
) -> None:
    (worktree / "package.json").unlink()
    (worktree / "web").mkdir()
    unknown = preview("start", cwd=worktree)
    assert (unknown.returncode, unknown.stdout) == (1, "")
    assert "preview start -- <command>" in unknown.stderr

    (worktree / "preview.toml").write_text(
        f"command = {json.dumps(SERVER + ' --host {host} --port {port}')}\n"
        "dir = 'web'\nenv_files = ['.env.local']\nenv = { LEVEL = 'debug' }\n"
    )
    missing = preview("start", cwd=worktree)
    assert missing.returncode == 1
    assert ".env.local" in missing.stderr
    secret = "correct-horse-battery"  # noqa: S105 - made up
    (tmp_path / "shop" / ".env.local").write_text(f"PASSWORD='{secret}'\nLEVEL=info\n")
    started = preview("start", cwd=worktree)
    assert started.returncode == 0, started.stderr
    item = only_preview(preview)
    assert f"https://{NAME}:{item['port']}" in started.stdout
    found = environment(worktree / "web")
    assert (found["PASSWORD"], found["LEVEL"]) == (secret, "debug")
    assert (found["PORT"], found["HOST"]) == (str(item["port"]), "127.0.0.1")
    # The file stays where it was, and its values are in no file of preview's.
    assert not (worktree / ".env.local").exists()
    assert secret not in started.stdout + started.stderr
    kept = [path for path in state.rglob("*") if path.is_file()]
    assert len(kept) >= 3
    assert not any(secret.encode() in path.read_bytes() for path in kept)
    preview("stop", cwd=worktree)
    assert not alive(worktree / "web", "server.pid")


def test_a_command_given_to_start_is_used_again_by_restart(preview: Run, worktree: Path) -> None:
    command = [*shlex.split(SERVER), "--host", "{host}", "--port", "{port}"]
    (worktree / "web").mkdir()
    started = preview("start", "--dir", "web", "--json", "--", *command, cwd=worktree)
    assert started.returncode == 0, started.stderr
    first = (worktree / "web" / "server.pid").read_text()
    assert preview("restart", cwd=worktree).returncode == 0
    assert (worktree / "web" / "server.pid").read_text() != first
    assert only_preview(preview) == json.loads(started.stdout)
    preview("stop", cwd=worktree)


def test_next_starts_with_the_line_its_config_needs(preview: Run, worktree: Path) -> None:
    (worktree / "package.json").write_text('{"dependencies": {"next": "16"}}')
    (worktree / "next.config.js").write_text("module.exports = {}\n")
    (worktree / "pnpm-lock.yaml").touch()
    refused = preview("start", cwd=worktree)
    assert refused.returncode == 1
    install = f"cd {shlex.quote(str(worktree))} && pnpm install --frozen-lockfile"
    assert refused.stderr.splitlines()[-1].strip() == install
    write_program(worktree / "node_modules" / ".bin" / "next", "vite.py")
    started = preview("start", "--json", cwd=worktree)
    # The warning stays out of the JSON.
    assert json.loads(started.stdout) == only_preview(preview)
    line = f'allowedDevOrigins: ["{NAME}"],'
    assert started.stderr.splitlines()[-1].strip() == line
    (worktree / "next.config.js").write_text(f"module.exports = {{ {line} }}\n")
    assert preview("restart", cwd=worktree).stderr == ""
    preview("stop", cwd=worktree)


def test_help_explains_the_command_after_two_dashes(preview: Run) -> None:
    text = preview("start", "--help").stdout
    assert "[-- COMMAND ...]" in text
    assert "{port}" in text
    assert "--dir" in text
