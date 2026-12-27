"""Which worktree, repository and branch a command is run in."""

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from kankan import programs
from kankan.errors import PreviewError

REPOSITORY_VARIABLES = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"}
# What Git 2.39.5 says of a folder that is in no worktree, or isn't there. It ends with 128 for
# this and for every other failure.
NO_WORKTREE = re.compile(
    r"not a git repository|must be run in a work tree"
    r"|cannot change to .*: (No such file or directory|Not a directory)"
)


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

    Cleanup removes previews on this answer, so any failure that doesn't prove it means no. A Git
    that is too slow raises TooSlowError: asking it anything more would take as long again.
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
    """The worktree that this folder is in, or None if it is in none. Fails if Git can't tell."""
    top = _run(folder, "rev-parse", "--show-toplevel")
    if top.returncode != 0 and NO_WORKTREE.search(top.stderr):
        return None
    # The main checkout is always listed first.
    listing = _run(folder, "worktree", "list", "--porcelain")
    for result in (top, listing):
        if result.returncode != 0:
            command = " ".join(result.args)
            raise PreviewError(f"`{command}` failed: {result.stderr.strip() or 'no message'}")
    repository = Path(listing.stdout.partition("\n")[0].removeprefix("worktree ")).resolve()
    return Worktree(
        path=Path(top.stdout.rstrip("\n")).resolve(),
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
    # The messages are read, so they must be in English.
    return programs.run(["git", "-C", str(folder), *args], env | {"LC_ALL": "C"})
