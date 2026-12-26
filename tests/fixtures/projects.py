"""Temporary Git repositories with a Vite project, and the programs they run."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent


def write_program(path: Path, script: str) -> None:
    """Make path run one of the stand-ins in this folder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    command = shlex.join([sys.executable, str(FIXTURES / script)])
    path.write_text(f'#!/bin/sh\nexec {command} "$@"\n')
    path.chmod(0o755)


def git(folder: Path, *args: str) -> str:
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
    result = subprocess.run(
        ["git", *identity, *args], cwd=folder, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def make_repository(folder: Path) -> Path:
    """A main checkout on branch `main` with a committed Vite project, not installed."""
    folder.mkdir(parents=True)
    git(folder, "init", "--quiet", "--initial-branch=main")
    (folder / "package.json").write_text(json.dumps({"devDependencies": {"vite": "8.4.6"}}))
    (folder / ".gitignore").write_text("node_modules\n")
    git(folder, "add", ".")
    git(folder, "commit", "--quiet", "-m", "start")
    return folder.resolve()


def add_worktree(repository: Path, folder: Path, branch: str) -> Path:
    """A worktree with the stand-in Vite installed."""
    git(repository, "worktree", "add", "--quiet", "-b", branch, str(folder))
    write_program(folder / "node_modules" / ".bin" / "vite", "vite.py")
    return folder.resolve()
