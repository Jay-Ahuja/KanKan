import subprocess
import sys
import threading
from pathlib import Path

import pytest

from kankan import locks
from kankan.errors import PreviewError

HOLD = """
import pathlib, sys, time
from kankan import locks
with locks.hold(pathlib.Path(sys.argv[1]), "same"):
    print("held", flush=True)
    time.sleep(60)
"""


@pytest.mark.parametrize("message", ["Waiting for the first.", None])
def test_a_second_holder_waits_and_says_so_if_asked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], message: str | None
) -> None:
    order = []

    def second() -> None:
        with locks.hold(tmp_path, "same", waiting=message):
            order.append("second")

    thread = threading.Thread(target=second)
    with locks.hold(tmp_path, "same"), locks.hold(tmp_path, "different"):
        thread.start()
        thread.join(timeout=0.5)
        assert thread.is_alive()
        order.append("first")
    thread.join(timeout=5)
    assert order == ["first", "second"]
    assert capsys.readouterr().err == (f"kankan: {message}\n" if message else "")
    # Nobody to wait for: nothing to say.
    with locks.hold(tmp_path, "same", waiting="Waiting for the first."):
        pass
    assert capsys.readouterr().err == ""


def test_a_killed_holder_leaves_no_lock_behind(tmp_path: Path) -> None:
    source = Path(locks.__file__).parents[1]
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD, str(tmp_path)],
        env={"PYTHONPATH": str(source)},
        stdout=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout is not None
    assert holder.stdout.readline() == "held\n"
    holder.kill()
    holder.communicate()
    with locks.hold(tmp_path, "same"):
        assert (tmp_path / "locks").stat().st_mode & 0o777 == 0o700
        [file] = (tmp_path / "locks").iterdir()
        assert file.stat().st_mode & 0o777 == 0o600


def test_asking_whether_a_lock_is_free_neither_waits_nor_looks_like_a_holder(
    tmp_path: Path,
) -> None:
    with locks.hold(tmp_path, "same"), locks.is_free(tmp_path, "same") as free:
        assert not free
    with locks.is_free(tmp_path, "same") as first, locks.is_free(tmp_path, "same") as second:
        assert first
        assert second
    with locks.hold(tmp_path, "same"):
        pass


def test_a_lock_that_cannot_be_made_is_reported(tmp_path: Path) -> None:
    (tmp_path / "locks").touch()
    with pytest.raises(PreviewError, match="Can't lock"), locks.hold(tmp_path, "same"):
        pass
