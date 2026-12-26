"""Temporary Git repositories with a small project, and the programs they run."""

import json
import shlex
import subprocess
import sys
from collections.abc import Mapping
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


VITE_PROJECT = {"package.json": json.dumps({"devDependencies": {"vite": "8.4.6"}})}


def make_repository(folder: Path, files: Mapping[str, str] = VITE_PROJECT) -> Path:
    """A main checkout on branch `main` with these files committed, and nothing installed."""
    folder.mkdir(parents=True)
    git(folder, "init", "--quiet", "--initial-branch=main")
    for name, content in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content)
    (folder / ".gitignore").write_text("node_modules\n.venv\n")
    git(folder, "add", ".")
    git(folder, "commit", "--quiet", "-m", "start")
    return folder.resolve()


def add_worktree(repository: Path, folder: Path, branch: str) -> Path:
    """A worktree with the stand-in Vite installed."""
    git(repository, "worktree", "add", "--quiet", "-b", branch, str(folder))
    write_program(folder / "node_modules" / ".bin" / "vite", "vite.py")
    return folder.resolve()
