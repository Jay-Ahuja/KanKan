import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import preview.registry as registry_module
from preview.errors import PreviewError
from preview.paths import state_dir
from preview.registry import FILE_NAME, MIGRATIONS, open_registry
from seed import add_preview, seed


def test_a_saved_preview_is_read_back_unchanged(tmp_path: Path) -> None:
    with open_registry(tmp_path) as registry:
        saved = add_preview(registry, pid=42, process_group=41, state="running")
    with open_registry(tmp_path) as registry:
        assert registry.all() == [saved]


def test_only_this_account_can_read_the_registry(tmp_path: Path) -> None:
    folder = tmp_path / "state"
    folder.mkdir(mode=0o755)
    (folder / FILE_NAME).touch(mode=0o644)
    with open_registry(folder):
        pass
    assert folder.stat().st_mode & 0o777 == 0o700
    assert (folder / FILE_NAME).stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "second",
    [
        {"id": "other", "port": 3101},  # same worktree
        {"id": "other", "worktree": "/other"},  # same port
        {"worktree": "/other", "port": 3101},  # same id
        {"id": "other", "worktree": "/other", "port": 4000},  # port out of range
    ],
)
def test_conflicting_or_invalid_previews_are_refused(
    tmp_path: Path, second: dict[str, object]
) -> None:
    with open_registry(tmp_path) as registry:
        first = add_preview(registry)
        add_preview(registry, id="fine", worktree="/fine", port=3999)
    with (
        pytest.raises(PreviewError, match="constraint failed"),
        open_registry(tmp_path) as registry,
    ):
        add_preview(registry, **second)
    with open_registry(tmp_path) as registry:
        assert {preview.id for preview in registry.all()} == {first.id, "fine"}


def test_a_damaged_registry_is_reported_with_its_path(tmp_path: Path) -> None:
    (tmp_path / FILE_NAME).write_text("this is not a database, " * 50)
    with pytest.raises(PreviewError, match=FILE_NAME), open_registry(tmp_path):
        pass


def test_a_registry_that_cannot_be_created_is_reported(tmp_path: Path) -> None:
    (tmp_path / "file").touch()
    with (
        pytest.raises(PreviewError, match="Can't open"),
        open_registry(tmp_path / "file" / "state"),
    ):
        pass


def test_a_registry_from_a_newer_version_is_left_alone(tmp_path: Path) -> None:
    newer = len(MIGRATIONS) + 1
    connection = sqlite3.connect(tmp_path / FILE_NAME)
    connection.execute(f"PRAGMA user_version = {newer}")
    connection.close()
    with pytest.raises(PreviewError, match="newer version"), open_registry(tmp_path):
        pass
    connection = sqlite3.connect(tmp_path / FILE_NAME)
    assert connection.execute("PRAGMA user_version").fetchone() == (newer,)
    connection.close()


def test_a_registry_created_by_someone_else_meanwhile_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked = threading.Event()
    versions: list[int] = []
    real_version = registry_module._version

    def version(connection: sqlite3.Connection) -> int:
        versions.append(real_version(connection))
        looked.set()
        return versions[-1]

    monkeypatch.setattr(registry_module, "_version", version)

    def open_and_count() -> int:
        with open_registry(tmp_path) as registry:
            return len(registry.all())

    other = sqlite3.connect(tmp_path / FILE_NAME, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    with ThreadPoolExecutor() as pool:
        result = pool.submit(open_and_count)
        try:
            assert looked.wait(timeout=10)
            # It has seen an empty registry and now waits for our lock. Create the table first.
            for migration in MIGRATIONS:
                other.execute(migration)
            other.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
            other.execute("COMMIT")
        finally:
            other.close()
        assert result.result(timeout=10) == 0
    assert versions == [0, len(MIGRATIONS)]


def test_the_state_folder_is_in_home_unless_overridden(monkeypatch: pytest.MonkeyPatch) -> None:
    assert state_dir() == Path("/missing-in-tests/.local/state/preview")
    monkeypatch.setenv("PREVIEW_STATE_DIR", "/elsewhere")
    assert state_dir() == Path("/elsewhere")


def test_seeding_fills_a_new_registry_once(tmp_path: Path) -> None:
    assert seed(tmp_path) == 3
    with pytest.raises(PreviewError, match="already has previews"):
        seed(tmp_path)
    with open_registry(tmp_path) as registry:
        assert len(registry.all()) == 3
