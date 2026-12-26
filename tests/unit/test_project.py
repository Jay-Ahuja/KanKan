"""What preview reads from Git about the current folder."""

from pathlib import Path

import pytest

from preview.errors import PreviewError
from preview.git import current_worktree
from tests.fixtures.projects import git


def test_a_worktree_knows_its_repository_from_any_folder_inside(
    worktree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(worktree / "node_modules")
    found = current_worktree()
    assert found.path == worktree
    assert found.repository_path == worktree.parent / "shop"
    assert (found.repository_name, found.branch) == ("shop", "feature/cart")
    monkeypatch.chdir(worktree.parent / "shop")
    main = current_worktree()
    assert (main.path, main.repository_path, main.branch) == (
        found.repository_path,
        found.repository_path,
        "main",
    )


def test_a_detached_head_shows_the_short_commit(worktree: Path) -> None:
    git(worktree, "checkout", "--quiet", "--detach")
    assert current_worktree().branch == git(worktree, "rev-parse", "--short", "HEAD")


def test_a_missing_git_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/missing-in-tests")
    with pytest.raises(PreviewError, match="Can't find the git command"):
        current_worktree()
