"""What preview reads from the current folder: Git, and the kind of project."""

import json
from pathlib import Path

import pytest

from preview.errors import PreviewError
from preview.frameworks import detect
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


@pytest.mark.parametrize("group", ["dependencies", "devDependencies"])
def test_an_installed_vite_project_is_detected(worktree: Path, group: str) -> None:
    (worktree / "package.json").write_text(json.dumps({group: {"vite": "8"}}))
    app = detect(worktree)
    assert app.framework == "vite"
    assert app.command == "node_modules/.bin/vite --host {host} --port {port} --strictPort"


@pytest.mark.parametrize(
    "package", [None, "{}", "[]", '{"dependencies": null}', '{"dependencies": {"next": "16"}}']
)
def test_anything_but_vite_is_refused(worktree: Path, package: str | None) -> None:
    assert detect(worktree).framework == "vite"
    if package is None:
        (worktree / "package.json").unlink()
    else:
        (worktree / "package.json").write_text(package)
    with pytest.raises(PreviewError, match="No Vite project found"):
        detect(worktree)


def test_an_unreadable_package_json_is_reported(worktree: Path) -> None:
    (worktree / "package.json").write_text("{")
    with pytest.raises(PreviewError, match=r"Can't read .*package\.json"):
        detect(worktree)


def test_missing_dependencies_are_reported(worktree: Path) -> None:
    (worktree / "node_modules" / ".bin" / "vite").unlink()
    with pytest.raises(PreviewError, match="Vite is not installed"):
        detect(worktree)
