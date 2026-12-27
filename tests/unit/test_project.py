"""What kankan reads from Git about the current folder."""

import os
from pathlib import Path

import pytest

from kankan.errors import PreviewError
from kankan.git import current_worktree, worktree_at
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


def test_a_git_that_fails_is_never_taken_for_no_worktree(
    worktree: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "shop" / ".git" / "config"
    content = config.read_text()
    config.write_text("[broken")
    failure = r"`git .*` failed: fatal: bad config line"
    with pytest.raises(PreviewError, match=failure):
        current_worktree()
    with pytest.raises(PreviewError, match=failure):
        worktree_at(worktree)
    config.write_text(content)
    assert worktree_at(worktree) == current_worktree()
    # Nor is the worktree taken for the main checkout when that can't be looked up.
    script = '#!/bin/sh\ncase "$*" in *"worktree list"*) echo no >&2; exit 1;; esac\n'
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "git").write_text(f'{script}exec /usr/bin/git "$@"\n')
    (tmp_path / "bin" / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    with pytest.raises(PreviewError, match=r"worktree list --porcelain` failed: no"):
        current_worktree()


def test_what_is_no_worktree(worktree: Path, tmp_path: Path) -> None:
    (tmp_path / "file").touch()
    for path in (tmp_path / "missing", tmp_path / "file", tmp_path, tmp_path / "shop" / ".git"):
        assert worktree_at(path) is None
    assert worktree_at(worktree) is not None
