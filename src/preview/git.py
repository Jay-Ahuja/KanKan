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
    top = _git("rev-parse", "--show-toplevel")
    if not top:
        raise PreviewError(
            "Not inside a Git worktree. Run this from a worktree, or name a preview by its ID."
        )
    # The main checkout is always listed first.
    listing = _git("worktree", "list", "--porcelain") or ""
    repository = Path(listing.partition("\n")[0].removeprefix("worktree ")).resolve()
    # On a detached HEAD there is no branch, so the short commit stands in for it.
    branch = _git("symbolic-ref", "--quiet", "--short", "HEAD") or _git(
        "rev-parse", "--short", "HEAD"
    )
    return Worktree(
        path=Path(top).resolve(),
        repository_path=repository,
        repository_name=repository.name,
        branch=branch or "unknown",
    )


def _git(*args: str) -> str | None:
    """The command's output, or None when Git refuses."""
    try:
        result = subprocess.run(["git", *args], capture_output=True, text=True)
    except FileNotFoundError as error:
        raise PreviewError("Can't find the git command. Check your PATH.") from error
    return result.stdout.rstrip("\n") if result.returncode == 0 else None
