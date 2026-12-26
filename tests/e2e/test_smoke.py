import json
import subprocess
from pathlib import Path

from preview import __version__
from preview.registry import FILE_NAME, open_registry
from seed import add_preview
from tests.e2e.conftest import Run


def test_version_and_help_work(preview: Run) -> None:
    assert preview("--version").stdout == f"preview {__version__}\n"
    result = preview()
    assert result.returncode == 0
    assert "show every preview" in result.stdout


def test_list_shows_a_preview_added_after_the_first_look(preview: Run, state: Path) -> None:
    before = preview("list")
    assert (before.returncode, before.stdout) == (0, "No previews.\n")
    with open_registry(state) as registry:
        added = add_preview(registry, branch="feature/long-branch-name", port=3456)
    after = preview("list")
    assert after.returncode == 0
    header, row = after.stdout.splitlines()
    assert header.split() == ["ID", "REPOSITORY", "BRANCH", "STATUS", "PORT", "URL", "WORKTREE"]
    assert row.split() == [
        added.id,
        "shop",
        "feature/long-branch-name",
        "stopped",
        "3456",
        "-",
        added.worktree,
    ]


def test_a_damaged_registry_fails_with_a_message(preview: Run, state: Path) -> None:
    state.mkdir()
    (state / FILE_NAME).write_text("this is not a database, " * 50)
    result = preview("list")
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("preview: Can't use the registry")


def test_files_in_the_current_folder_are_never_imported(preview: Run, tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    for name in ("sqlite3.py", "argparse.py", "preview.py"):
        (project / name).write_text("raise SystemExit('imported from the worktree')\n")
    result = preview("list", cwd=project)
    assert (result.returncode, result.stdout) == (0, "No previews.\n")


def test_commands_find_the_stand_in_tailscale(env: dict[str, str]) -> None:
    found = subprocess.run(
        ["/bin/sh", "-c", "tailscale status --json"], env=env, capture_output=True, check=True
    )
    assert json.loads(found.stdout)["Self"]["DNSName"] == "test-mac.example.ts.net."
    refused = subprocess.run(
        ["/bin/sh", "-c", "tailscale serve reset"], env=env, capture_output=True, text=True
    )
    assert refused.returncode == 2
    assert "unsupported command" in refused.stderr
