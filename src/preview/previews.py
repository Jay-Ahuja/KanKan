"""Starting, finding and stopping previews."""

import contextlib
import hashlib
import http.client
import os
import re
import shlex
import signal
import subprocess
import time
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from preview import frameworks, ports, processes, tailscale
from preview.errors import PreviewError
from preview.git import Worktree, current_worktree
from preview.processes import Identity
from preview.registry import Preview, Registry, open_registry

READY_TIMEOUT = 60.0
LOG_LINES_ON_FAILURE = 20


@dataclass(frozen=True)
class Started:
    preview: Preview
    url: str
    already_running: bool


def start(state_dir: Path, ready_timeout: float = READY_TIMEOUT) -> Started:
    """Start the current worktree's preview, or find the one that is running."""
    worktree = current_worktree()
    with open_registry(state_dir) as registry:
        existing = registry.by_worktree(str(worktree.path))
        running = existing is not None and _is_running(existing)
        if existing and running and existing.state == "starting":
            raise PreviewError(
                f"{existing.id} is already starting, or its start was cut off. Wait for it, or "
                "run `preview stop` and start again."
            )
        tailnet = tailscale.connected()
        if existing and running:
            _restore_entry(existing.port)
            return Started(existing, tailnet.url(existing.port), already_running=True)
        app = frameworks.detect(worktree.path)
        if existing and existing.state != "stopped":
            _end(registry, existing)
        preview = _reserve(registry, worktree, app, existing, tailnet)
        preview = _launch(registry, preview, tailnet, log_path(state_dir, preview), ready_timeout)
        return Started(preview, tailnet.url(preview.port), already_running=False)


@dataclass(frozen=True)
class Stopped:
    preview: Preview
    was: str  # its status before
    warning: str | None = None


def stop(state_dir: Path, preview_id: str | None = None) -> Stopped | None:
    """Stop a preview. None if the current worktree has none."""
    with open_registry(state_dir) as registry:
        preview = _find(registry, preview_id)
        if preview is None:
            return None
        if preview.state == "stopped":
            return Stopped(preview, "stopped")
        ended, warning = _end(registry, preview)
        return Stopped(preview, "running" if ended else "crashed", warning)


def find(state_dir: Path, preview_id: str | None = None) -> Preview | None:
    with open_registry(state_dir) as registry:
        return _find(registry, preview_id)


def status(preview: Preview) -> str:
    """starting, running, stopped or crashed. Crashed is worked out, never stored."""
    if preview.state == "stopped" or preview.pid is None or _is_running(preview):
        return preview.state
    return "crashed"


def log_path(state_dir: Path, preview: Preview) -> Path:
    return state_dir / "logs" / f"{preview.id}.log"


def _find(registry: Registry, preview_id: str | None) -> Preview | None:
    if preview_id is None:
        return registry.by_worktree(str(current_worktree().path))
    preview = registry.by_id(preview_id)
    if preview is None:
        raise PreviewError(f"No preview has the ID {preview_id}. Run `preview list` to see them.")
    return preview


def _identity(preview: Preview) -> Identity | None:
    if preview.pid is None or preview.process_group is None or preview.process_started is None:
        return None
    return Identity(preview.pid, preview.process_group, preview.process_started)


def _is_running(preview: Preview) -> bool:
    identity = _identity(preview)
    return identity is not None and processes.is_running(identity)


def _restore_entry(port: int) -> None:
    """Make sure a running preview's URL still leads to it."""
    config = tailscale.serve_config()
    if port not in config.ports():
        tailscale.add_entry(port)
    elif not config.is_ours(port):
        raise PreviewError(
            f"The server is running, but someone else changed the Serve entry on port {port}. "
            "Run `preview stop`, then `preview start` to move to another port."
        )


def _reserve(
    registry: Registry,
    worktree: Worktree,
    app: frameworks.App,
    existing: Preview | None,
    tailnet: tailscale.Tailnet,
) -> Preview:
    """Record the preview as starting, on a port nothing else uses."""
    others = [p for p in registry.all() if existing is None or p.id != existing.id]
    port = ports.pick(
        existing.port if existing else None,
        {p.port for p in others} | tailscale.serve_config().ports(),
        tailnet.addresses,
    )
    preview = Preview(
        id=existing.id if existing else _new_id(worktree, {p.id for p in others}),
        worktree=str(worktree.path),
        repository_path=str(worktree.repository_path),
        repository_name=worktree.repository_name,
        branch=worktree.branch,
        app_dir=".",
        framework=app.framework,
        command=app.command,
        port=port,
        pid=None,
        process_group=None,
        process_started=None,
        state="starting",
        created_at=existing.created_at if existing else _now(),
        started_at=None,
    )
    registry.save(preview)
    return preview


def _launch(
    registry: Registry,
    preview: Preview,
    tailnet: tailscale.Tailnet,
    log: Path,
    ready_timeout: float,
) -> Preview:
    """Run a reserved preview and make it reachable. Any failure undoes all of it."""
    command = [
        part.format(host=ports.HOST, port=preview.port) for part in shlex.split(preview.command)
    ]
    env = os.environ | {
        "HOST": ports.HOST,
        "PORT": str(preview.port),
        # Vite refuses unknown hostnames. Allow this Mac's Tailscale name only.
        "__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS": tailnet.name,
    }
    process = None
    try:
        process = processes.launch(command, Path(preview.worktree), env, log)
        identity = processes.find(process.pid)
        if identity is None:
            raise _ended_early(_kill_unrecorded(process))
        preview = replace(
            preview,
            pid=identity.pid,
            process_group=identity.group,
            process_started=identity.started,
            started_at=_now(),
        )
        registry.save(preview)
        _wait_until_ready(process, preview.port, ready_timeout)
        tailscale.add_entry(preview.port)
        preview = replace(preview, state="running")
        registry.save(preview)
        return preview
    except BaseException as error:
        problems = [str(error)]
        if process and preview.pid is None and process.returncode is None:
            _kill_unrecorded(process)
        try:
            _end(registry, preview)
        except PreviewError as undo_error:
            problems.append(f"Undoing the start failed too. {undo_error}")
            error.add_note(problems[-1])
        if not isinstance(error, PreviewError):
            raise
        if process:
            problems.append(_last_lines(log))
        raise PreviewError("\n".join(problems)) from error


def _kill_unrecorded(process: subprocess.Popen[bytes]) -> int:
    """End a server that has no identity on record yet, with its group. Returns its exit code.

    Only for our own child before anything has collected its exit code: until then macOS can't
    give its number to another process or group.
    """
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    return process.wait()


def _end(registry: Registry, preview: Preview) -> tuple[bool, str | None]:
    """End a preview's processes and remove its Serve entry.

    Returns whether it was still running, and a warning. If either part fails, the record stays as
    it was, so that the next stop or start tries again.
    """
    problems = []
    ended = False
    warning = None
    identity = _identity(preview)
    try:
        ended = identity is not None and processes.end_group(identity, Path(preview.worktree))
    except PreviewError as error:
        problems.append(str(error))
    try:
        warning = tailscale.remove_entry(preview.port)
    except PreviewError as error:
        problems.append(
            f"The Serve entry on port {preview.port} could not be removed. {error}\n"
            f"Run `preview stop {preview.id}` again to retry."
        )
    if problems:
        raise PreviewError("\n".join(problems))
    registry.save(_as_stopped(preview))
    return ended, warning


def _as_stopped(preview: Preview) -> Preview:
    return replace(preview, state="stopped", pid=None, process_group=None, process_started=None)


def _wait_until_ready(process: subprocess.Popen[bytes], port: int, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        code = process.poll()
        if code is not None:
            raise _ended_early(code)
        # Any answer will do, an error page too. No answer yet: try again.
        with (
            contextlib.suppress(OSError, http.client.HTTPException),
            contextlib.closing(
                http.client.HTTPConnection(ports.HOST, port, timeout=remaining)
            ) as connection,
        ):
            connection.request("GET", "/")
            connection.getresponse().close()
            return
        time.sleep(0.1)
    raise PreviewError(
        f"Nothing answered on {ports.HOST}:{port} within {timeout:g} seconds. "
        "The server must listen on that port."
    )


def _ended_early(code: int) -> PreviewError:
    return PreviewError(f"The server ended with exit code {code} before it answered.")


def _last_lines(log: Path) -> str:
    lines = log.read_text(errors="replace").splitlines()[-LOG_LINES_ON_FAILURE:]
    return "\n".join(["Last log lines:", *lines]) if lines else "Its log is empty."


def _new_id(worktree: Worktree, used: Collection[str]) -> str:
    """Such as daydreamer-main-3f2a. The end comes from the path, which is unique."""
    digest = hashlib.sha256(str(worktree.path).encode()).hexdigest()
    names = [_slug(worktree.repository_name), _slug(worktree.branch)]
    stem = "".join(f"{name}-" for name in names if name)
    return next(
        candidate
        for length in range(4, len(digest) + 1)
        if (candidate := stem + digest[:length]) not in used
    )


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower())[:30].strip("-")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
