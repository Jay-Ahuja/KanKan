"""Running the other programs that kankan asks things of, never waiting for one without end."""

import contextlib
import os
import signal
import subprocess
from collections.abc import Mapping, Sequence

from kankan.errors import PreviewError

TIMEOUT = 20  # seconds. All of them normally answer within one.
KILL_TIMEOUT = 1  # seconds to wait for one that was killed


class TooSlowError(PreviewError):
    """A program didn't answer in time, so nothing is known about what it was asked."""


def run(
    command: Sequence[str], env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a program to its end and collect its output. Fails if it is missing or too slow.

    Its exit code is left to the caller, as programs differ in what they mean by it. Servers are
    launched by `processes.launch` instead.
    """
    try:
        process = subprocess.Popen(
            command,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            process_group=0,  # so that killing it reaches what it started
        )
    except FileNotFoundError as error:
        raise PreviewError(f"Can't find the {command[0]} command. Check your PATH.") from error
    except OSError as error:
        raise PreviewError(f"Can't run {command[0]}: {error.strerror}") from error
    try:
        output, errors = process.communicate(timeout=TIMEOUT)
    except BaseException as error:
        if process.returncode is None:  # until it is collected, nobody else can have its number
            # The whole group: the tailscale command is a script around the real one, which would
            # otherwise go on and change the Serve configuration after all.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
        # Not subprocess.run, which now waits without limit: one that is stuck inside macOS, such
        # as on a drive that went away, doesn't even end when it is killed.
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(KILL_TIMEOUT)
        for pipe in (process.stdout, process.stderr):
            if pipe:
                pipe.close()
        if isinstance(error, subprocess.TimeoutExpired):
            raise TooSlowError(
                f"`{' '.join(command)}` didn't answer within {TIMEOUT} seconds."
            ) from error
        raise
    return subprocess.CompletedProcess(command, process.returncode, output, errors)
