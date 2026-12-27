"""Reading, following, rotating and trimming logs, with real files."""

import os
import shutil
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from preview import logs, previews, processes
from preview.cli import main
from preview.errors import PreviewError
from preview.previews import PortTaken
from preview.registry import open_registry
from seed import add_preview

Script = Callable[..., None]


@pytest.fixture
def log(state: Path) -> Path:
    path, _ = logs.of(state, "shop")
    path.parent.mkdir(parents=True)
    path.write_text("one\ntwo\nthree\n")
    return path


@pytest.fixture
def between_looks(monkeypatch: pytest.MonkeyPatch) -> Script:
    """Do one step each time the follower waits. After the last one it is interrupted."""

    def plan(*steps: Callable[[], object]) -> None:
        left = iter(steps)

        def sleep(_seconds: float) -> None:
            step = next(left, None)
            if step is None:
                raise KeyboardInterrupt
            step()

        monkeypatch.setattr(time, "sleep", sleep)

    return plan


def no_secrets() -> frozenset[str]:
    return frozenset()


def append(log: Path, text: str) -> None:
    with log.open("a") as file:
        file.write(text)


def until_interrupted(texts: Iterator[str]) -> list[str]:
    found = []
    with pytest.raises(KeyboardInterrupt):
        for text in texts:
            found += text.split("\n")
    return found


@pytest.mark.parametrize("block", [4, 64 * 1024])
def test_the_last_lines_are_read(log: Path, monkeypatch: pytest.MonkeyPatch, block: int) -> None:
    monkeypatch.setattr(logs, "BLOCK", block)

    def last(count: int) -> list[str]:
        return list(logs.read(log, count, False, no_secrets))

    assert last(2) == ["two\nthree"]
    for more in (4, 100):
        assert last(more) == ["one\ntwo\nthree"]
    assert last(0) == []
    append(log, "no line end")
    assert last(2) == ["three\nno line end"]
    log.write_bytes(b"caf\xc3\xa9 \xff\n")
    assert last(1) == ["café \N{REPLACEMENT CHARACTER}"]
    log.write_text("")
    assert last(5) == []


def test_following_prints_new_lines_once_they_are_whole(log: Path, between_looks: Script) -> None:
    printed_before = []

    def finish_the_line() -> None:
        printed_before.extend(found)
        append(log, "word\nfive\n")

    found: list[str] = []
    between_looks(lambda: append(log, "four\npass"), finish_the_line)
    with pytest.raises(KeyboardInterrupt):
        for text in logs.read(log, 1, True, lambda: {"password"}):
            found.append(text)
    assert printed_before == ["three", "four"]
    assert found == ["three", "four", "***\nfive"]


def test_following_goes_on_after_a_trim_without_repeating_anything(
    log: Path, between_looks: Script, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(logs, "LIMIT", 12)

    def trim() -> None:
        logs.trim(log)
        assert log.read_text() == "three\n"

    between_looks(trim, lambda: append(log, "four\n"))
    assert until_interrupted(logs.read(log, 1, True, no_secrets)) == ["three", "four"]


def test_a_secret_split_by_a_trim_stays_hidden(
    log: Path, between_looks: Script, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(logs, "LIMIT", 24)

    def trim() -> None:
        logs.trim(log)
        assert log.read_text() == "key=super"

    between_looks(
        lambda: append(log, "line four\nkey=super"), trim, lambda: append(log, "secret\n")
    )
    found = until_interrupted(logs.read(log, 0, True, lambda: {"supersecret"}))
    assert found == ["line four", "key=***"]


def test_following_goes_on_with_the_log_of_a_new_server_and_hides_its_secrets(
    state: Path, log: Path, between_looks: Script
) -> None:
    secrets = {"old-key"}

    def rotate() -> None:
        append(log, "the end")
        logs.rotate(state, "shop")
        assert not log.exists()

    def start_again() -> None:
        secrets.clear()
        secrets.add("new-key")
        log.write_text("again\nold-key new-key\n")

    between_looks(rotate, start_again)
    found = until_interrupted(logs.read(log, 0, True, lambda: secrets))
    assert found == ["the end", "again", "*** ***"]


def test_a_log_is_trimmed_to_whole_lines_while_a_server_writes_to_it(
    log: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert logs.LIMIT == 20 * 1024 * 1024
    monkeypatch.setattr(logs, "LIMIT", 100)
    monkeypatch.setattr(logs, "BLOCK", 7)
    log.write_text("x" * 99 + "\n")
    logs.trim(log)
    assert log.stat().st_size == 100  # at the limit, not over it
    server = os.open(log, os.O_WRONLY | os.O_APPEND)
    try:
        os.write(server, "".join(f"line {number:02}\n" for number in range(20)).encode())
        logs.trim(log)
        # Half the limit is 50 bytes: 6 lines of 8 bytes, and 2 bytes of the line before.
        assert log.read_text() == "".join(f"line {number}\n" for number in range(14, 20))
        os.write(server, b"after\n")
        assert log.read_text().endswith("line 19\nafter\n")
    finally:
        os.close(server)
    for end in ("", "\n"):  # one long line, whole or not
        log.write_text("y" * 200 + end)
        logs.trim(log)
        assert log.read_text() == ("y" * 50 + end)[-50:]


def test_logs_that_cannot_be_used_are_reported(state: Path, log: Path) -> None:
    with pytest.raises(PreviewError, match=r"no log at .*other\.log\. `preview start`"):
        list(logs.read(log.with_name("other.log"), 1, False, no_secrets))
    with pytest.raises(PreviewError, match="Can't read the log"):
        list(logs.read(log.parent, 1, False, no_secrets))
    with pytest.raises(PreviewError, match="Can't delete the log"):
        logs.delete(log.parent)
    log.write_text("z" * 100)
    log.chmod(0o400)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(logs, "LIMIT", 10)
        with pytest.raises(PreviewError, match="Can't trim the log"):
            logs.trim(log)
        logs.trim(log.with_name("other.log"))  # none, so nothing to do


@pytest.mark.usefixtures("tailscale_config", "servers")
def test_start_keeps_the_previous_log_and_trims_what_is_too_long(
    worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    current, previous = logs.of(state, previews.start(state).preview.id)
    append(current, "first server\n")
    assert not previous.exists()
    previews.restart(state)
    assert "first server" in previous.read_text()
    assert "first server" not in current.read_text()
    monkeypatch.setattr(logs, "LIMIT", 100)
    # `start` finds this server running, and trims its log.
    append(current, "second server\n" * 20)
    assert previews.start(state).already_running
    assert current.read_text() == "second server\n" * 3
    # This one stops, and its log is trimmed when it becomes the previous one.
    append(current, "third text\n" * 20)
    previews.stop(state)
    previews.start(state)
    assert previous.read_text() == "third text\n" * 4
    assert (previous.stat().st_mode & 0o777) == 0o600
    previews.stop(state)


@pytest.mark.usefixtures("tailscale_config", "servers")
def test_a_log_that_cannot_be_trimmed_is_only_a_warning_for_a_running_preview(
    worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = previews.start(state)
    logs.of(state, first.preview.id)[0].chmod(0o400)
    monkeypatch.setattr(logs, "LIMIT", 5)
    second = previews.start(state)
    assert (second.url, second.already_running) == (first.url, True)
    [warning] = second.warnings
    assert "Can't trim the log" in warning
    monkeypatch.undo()


@pytest.mark.usefixtures("tailscale_config", "servers")
def test_a_start_that_moves_to_another_port_keeps_the_previous_log(
    worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    current, previous = logs.of(state, previews.start(state).preview.id)
    append(current, "last words\n")
    previews.stop(state)
    launch = previews._launch
    tries = []

    def fail_once(*args: object) -> object:
        tries.append(args)
        if len(tries) == 1:
            current.write_text("first try\n")
            raise PortTaken("taken")
        return launch(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(previews, "_launch", fail_once)
    previews.start(state)
    assert len(tries) == 2
    assert "last words" in previous.read_text()
    assert "first try" not in current.read_text()
    previews.stop(state)


@pytest.fixture
def saved(worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The log of a stopped preview of the current worktree."""
    monkeypatch.setenv("PREVIEW_STATE_DIR", str(state))
    with open_registry(state) as registry:
        preview = add_preview(
            registry, worktree=str(worktree), repository_path=str(worktree.with_name("shop"))
        )
    log, _ = logs.of(state, preview.id)
    log.parent.mkdir()
    log.write_text("".join(f"line {number}\n" for number in range(150)))
    return log


def test_logs_shows_the_last_100_lines_or_as_many_as_asked(
    saved: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["logs"]) == 0
    output = capsys.readouterr()
    assert output.out.splitlines() == [f"line {number}" for number in range(50, 150)]
    assert output.err == ""
    assert main(["logs", saved.stem, "-n", "2"]) == 0
    assert capsys.readouterr().out == "line 148\nline 149\n"
    for wrong in ("-1", "many"):
        with pytest.raises(SystemExit):
            main(["logs", f"--lines={wrong}"])
        assert f"{wrong} is not a number of lines" in capsys.readouterr().err


def test_ctrl_c_is_the_normal_end_of_following_only(
    saved: Path, between_looks: Script, capsys: pytest.CaptureFixture[str]
) -> None:
    between_looks(lambda: append(saved, "new\n"))
    assert main(["logs", "-n", "1", "-f"]) == 0
    output = capsys.readouterr()
    assert (output.out, output.err) == ("line 149\nnew\n", "")

    def interrupt(*_args: object) -> Iterator[str]:
        raise KeyboardInterrupt

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(logs, "read", interrupt)
        assert main(["logs"]) == 130


def test_logs_never_shows_env_file_values(
    saved: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (worktree / "preview.toml").write_text('env_files = [".env.local"]\n')
    (worktree / ".env.local").write_text("KEY=hunter2\n")
    saved.write_text("connecting with hunter2\n")
    assert main(["logs"]) == 0
    output = capsys.readouterr()
    assert output.out == "connecting with ***\n"
    assert f"*** stands for values from env files. The log with those values: {saved}" in output.err
    # When the values can't be known, nothing is shown.
    (worktree / ".env.local").unlink()
    assert main(["logs"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "could not be hidden" in output.err
    assert "The env file .env.local is neither in" in output.err
    assert str(saved) in output.err
    assert "hunter2" not in output.err
    shutil.rmtree(worktree)
    assert main(["logs", saved.stem]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert f"Its worktree {worktree} is gone" in output.err


def test_logs_without_a_preview_says_so(
    worktree: Path, state: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PREVIEW_STATE_DIR", str(state))
    assert main(["logs"]) == 1
    assert "This worktree has no preview. Run `preview start`." in capsys.readouterr().err


def test_a_new_server_gets_a_new_log_file(tmp_path: Path) -> None:
    # Followers take an emptied file for a trimmed one, and would skip its first lines.
    log = tmp_path / "logs" / "a.log"
    processes.launch(["/bin/echo", "first"], tmp_path, os.environ, log).wait()
    with log.open() as kept:
        processes.launch(["/bin/echo", "second"], tmp_path, os.environ, log).wait()
        assert (kept.read(), log.read_text()) == ("first\n", "second\n")
