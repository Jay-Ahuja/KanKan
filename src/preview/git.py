"""Which worktree, repository and branch a command is run in."""

import subprocess
from dataclasses import dataclass
from pathlib import Path

from preview.errors import PreviewError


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


def _worktree_around(folder: Path) -> Worktree | None:
    top = _git(folder, "rev-parse", "--show-toplevel")
    if not top:
        return None
    # The main checkout is always listed first.
    listing = _git(folder, "worktree", "list", "--porcelain") or ""
    repository = Path(listing.partition("\n")[0].removeprefix("worktree ")).resolve()
    # On a detached HEAD there is no branch, so the short commit stands in for it.
    branch = _git(folder, "symbolic-ref", "--quiet", "--short", "HEAD") or _git(
        folder, "rev-parse", "--short", "HEAD"
    )
    return Worktree(
        path=Path(top).resolve(),
        repository_path=repository,
        repository_name=repository.name,
        branch=branch or "unknown",
    )


def _git(folder: Path, *args: str) -> str | None:
    """The command's output, or None when Git refuses."""
    try:
        result = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True)
    except FileNotFoundError as error:
        raise PreviewError("Can't find the git command. Check your PATH.") from error
    return result.stdout.rstrip("\n") if result.returncode == 0 else None
