import os
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest

from kankan import programs
from kankan.errors import PreviewError


def test_a_program_gives_its_output_its_errors_and_its_exit_code() -> None:
    result = programs.run(["/bin/sh", "-c", "echo out; echo $NAME >&2; exit 3"], {"NAME": "err"})
    assert (result.stdout, result.stderr, result.returncode) == ("out\n", "err\n", 3)
    # It never waits for the terminal.
    assert programs.run(["/bin/cat"]).stdout == ""


def test_a_program_that_cannot_run_is_reported(tmp_path: Path) -> None:
    with pytest.raises(PreviewError, match="Can't find the no-such-program command"):
        programs.run(["no-such-program", "list"])
    (tmp_path / "locked").touch(mode=0o600)
    with pytest.raises(PreviewError, match=r"Can't run .*/locked: Permission denied"):
        programs.run([str(tmp_path / "locked")])


# What Python says when it lets go of a process that it couldn't end. Only tests show it.
@pytest.mark.filterwarnings("ignore:subprocess .* is still running:ResourceWarning")
@pytest.mark.parametrize("ending", ["ends", "leaves a child with its output", "can't be killed"])
def test_a_program_that_is_too_slow_is_ended_and_not_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    monkeypatch.setattr(programs, "TIMEOUT", 0.3)
    monkeypatch.setattr(programs, "KILL_TIMEOUT", 0.3)
    script = "echo $$ > pid; exec /bin/sleep 5"
    if ending == "leaves a child with its output":
        script = "echo $$ > pid; /bin/sleep 5; true"
    kill = subprocess.Popen.kill
    if ending == "can't be killed":
        # As when it is stuck inside macOS, waiting for a drive that went away.
        monkeypatch.setattr(subprocess.Popen, "kill", lambda _process: None)
    monkeypatch.chdir(tmp_path)
    before = time.monotonic()
    with pytest.raises(programs.TooSlowError, match=r"`/bin/sh -c .*` didn't answer within 0"):
        programs.run(["/bin/sh", "-c", script])
    assert time.monotonic() - before < 3
    pid = int((tmp_path / "pid").read_text())
    if ending == "can't be killed":
        monkeypatch.setattr(subprocess.Popen, "kill", kill)
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_ctrl_c_ends_the_program_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    def interrupt() -> None:
        while not (tmp_path / "pid").exists() or not (tmp_path / "pid").read_text():
            time.sleep(0.02)
        os.kill(os.getpid(), signal.SIGINT)

    thread = threading.Thread(target=interrupt)
    thread.start()
    with pytest.raises(KeyboardInterrupt):
        programs.run(["/bin/sh", "-c", "echo $$ > pid; exec /bin/sleep 5"])
    thread.join()
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "pid").read_text()), 0)
