from pathlib import Path

import pytest

from preview import config
from preview.errors import PreviewError


@pytest.fixture
def file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / ".config" / "preview" / "config.toml"
    path.parent.mkdir(parents=True)
    return path


def test_the_cap_is_six_unless_the_machine_settings_say_otherwise(file: Path) -> None:
    assert config.max_running() == 6
    file.write_text("")
    assert config.max_running() == 6
    file.write_text("max_running = 2\n")
    assert config.max_running() == 2


@pytest.mark.parametrize("value", ["0", "-1", '"6"', "true", "2.5"])
def test_a_cap_that_is_no_positive_whole_number_is_refused(file: Path, value: str) -> None:
    file.write_text(f"max_running = {value}\n")
    with pytest.raises(PreviewError, match=r"config\.toml: max_running must be a whole number"):
        config.max_running()


@pytest.mark.parametrize("content", [b"max_running =", b"\xff"])
def test_settings_that_cannot_be_read_are_reported_with_their_path(
    file: Path, content: bytes
) -> None:
    file.write_bytes(content)
    with pytest.raises(PreviewError, match=r"Can't read .*config\.toml"):
        config.max_running()
