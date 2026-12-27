"""Which worktree, repository and branch a command is run in."""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from preview.errors import PreviewError

REPOSITORY_VARIABLES = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"}


@dataclass(frozen=True)
class Worktree:
    path: Path
    repository_path: Path
    repository_name: str
    branch: str


def current_worktree() -> Worktree:
    worktree = _worktree_around(Path())
    if worktree is None:
        raise PreviewError(
            "Not inside a Git worktree. Run this from a worktree, or name a preview by its ID."
        )
    return worktree


def worktree_at(path: Path) -> Worktree | None:
    """The worktree whose top folder is this path, or None if there is none any more."""
    worktree = _worktree_around(path)
    # A plain folder inside another repository belongs to that one's worktree.
    return worktree if worktree and worktree.path == path else None


def is_gone(path: Path) -> bool:
    """Whether a worktree was deleted, or Git no longer knows this folder as one.

    Cleanup removes previews on this answer, so any failure that doesn't prove it means no.
    """
    try:
        path.stat()
        result = _run(path, "rev-parse", "--show-toplevel")
        if result.returncode == 0:
            # A plain folder inside another repository belongs to that one's worktree.
            return not path.samefile(result.stdout.rstrip("\n"))
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    # Git also says this when it can't open a repository, or when the main checkout was moved.
    return "not a git repository" in result.stderr and _is_unregistered(path)


def _is_unregistered(path: Path) -> bool:
    """Whether a folder has no `.git`, or one that its repository, which is there, dropped."""
    link = path / ".git"
    try:
        # In a worktree this is a file: `gitdir: <repository>/.git/worktrees/<name>`.
        entry = path / link.read_text().strip().removeprefix("gitdir: ")
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    try:
        entry.stat()
    except FileNotFoundError:
        return entry.parent.parent.is_dir()
    except OSError:
        return False
    return False


def branch_at(folder: Path) -> str | None:
    """The current branch. A detached HEAD has none, so the short commit stands in for it."""
    return _git(folder, "symbolic-ref", "--quiet", "--short", "HEAD") or _git(
        folder, "rev-parse", "--short", "HEAD"
    )


def _worktree_around(folder: Path) -> Worktree | None:
    top = _git(folder, "rev-parse", "--show-toplevel")
    if not top:
        return None
    # The main checkout is always listed first.
    listing = _git(folder, "worktree", "list", "--porcelain") or ""
    repository = Path(listing.partition("\n")[0].removeprefix("worktree ")).resolve()
    return Worktree(
        path=Path(top).resolve(),
        repository_path=repository,
        repository_name=repository.name,
        branch=branch_at(folder) or "unknown",
    )


def _git(folder: Path, *args: str) -> str | None:
    """The command's output, or None when Git refuses."""
    result = _run(folder, *args)
    return result.stdout.rstrip("\n") if result.returncode == 0 else None


def _run(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    # Git sets these for its hooks. They would make every folder look like the hook's worktree.
    env = {name: value for name, value in os.environ.items() if name not in REPOSITORY_VARIABLES}
    try:
        return subprocess.run(
            ["git", "-C", str(folder), *args],
            env=env | {"LC_ALL": "C"},  # is_gone reads the message
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        raise PreviewError("Can't find the git command. Check your PATH.") from error
