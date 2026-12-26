"""Starting, finding and stopping previews."""

import contextlib
import hashlib
import http.client
import ipaddress
import os
import re
import shlex
import signal
import subprocess
import time
from collections.abc import Collection
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from preview import config, frameworks, locks, ports, processes, tailscale
from preview.errors import PreviewError
from preview.git import Worktree, current_worktree, worktree_at
from preview.processes import Identity
from preview.registry import Preview, Registry, open_registry

READY_TIMEOUT = 60.0
LOG_LINES_ON_FAILURE = 20
# How many more ports a start tries when other programs take the one it reserved.
PORT_RETRIES = 3


class PortTaken(PreviewError):
    """Another program took the reserved port. The start was undone, so another port can do."""


@dataclass(frozen=True)
class Started:
    preview: Preview
    url: str
    already_running: bool


def start(state_dir: Path, ready_timeout: float = READY_TIMEOUT) -> Started:
    """Start the current worktree's preview, or find the one that is running."""
    worktree = current_worktree()
    with open_registry(state_dir) as registry, _alone(registry, str(worktree.path)):
        existing = registry.by_worktree(str(worktree.path))
        tailnet = tailscale.connected()
        # "starting" can only be left by a start that was killed: a live one holds the lock.
        if existing and status(existing) == "running":
            _restore_entry(registry, existing.port)
            return Started(existing, tailnet.url(existing.port), already_running=True)
        _require_room(registry, worktree)
        app = frameworks.detect(worktree.path)
        return _bring_up(registry, worktree, app, existing, tailnet, ready_timeout)


def restart(
    state_dir: Path, preview_id: str | None = None, ready_timeout: float = READY_TIMEOUT
) -> Started:
    """Stop a preview, then start it with the same command. Stops nothing if that can't work."""
    with open_registry(state_dir) as registry:
        path = _worktree_path(registry, preview_id)
        with _alone(registry, path):
            existing = registry.by_worktree(path)
            if existing is None:
                raise PreviewError("This worktree has no preview. Run `preview start`.")
            tailnet = tailscale.connected()
            worktree = worktree_at(Path(path))
            if worktree is None:
                raise PreviewError(
                    f"{path} is no longer a Git worktree, so {existing.id} can't start there. "
                    f"To stop it, run `preview stop {existing.id}`."
                )
            _require_room(registry, worktree)
            app = frameworks.App(existing.framework, existing.command)
            return _bring_up(registry, worktree, app, existing, tailnet, ready_timeout)


@dataclass(frozen=True)
class Stopped:
    preview: Preview
    was: str  # its status before
    warning: str | None = None


def stop(state_dir: Path, preview_id: str | None = None) -> Stopped | None:
    """Stop a preview. None if the current worktree has none."""
    with open_registry(state_dir) as registry:
        path = _worktree_path(registry, preview_id)
        with _alone(registry, path):
            preview = registry.by_worktree(path)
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
    return registry.by_worktree(_worktree_path(registry, preview_id))


def _worktree_path(registry: Registry, preview_id: str | None) -> str:
    """The worktree a command acts on: the current one, or that of the preview with this ID."""
    if preview_id is None:
        return str(current_worktree().path)
    preview = registry.by_id(preview_id)
    if preview is None:
        raise PreviewError(f"No preview has the ID {preview_id}. Run `preview list` to see them.")
    return preview.worktree


def _alone(registry: Registry, worktree: str) -> AbstractContextManager[None]:
    """Let one command at a time change a worktree's preview. Read its record only inside."""
    name = hashlib.sha256(worktree.encode()).hexdigest()
    waiting = f"Waiting for another preview command for {worktree} to finish."
    return locks.hold(registry.state_dir, name, waiting)


def _changing_serve(registry: Registry) -> AbstractContextManager[None]:
    """Let one command at a time change the Serve configuration, which all previews share.

    Every change first reads the configuration to see whose entries it has.
    """
    return locks.hold(registry.state_dir, "serve")


def _require_room(registry: Registry, worktree: Worktree) -> None:
    """Fail if the cap leaves no room for this worktree's preview."""
    cap = config.max_running()
    active = [
        (preview, now)
        for preview in registry.all()
        if preview.worktree != str(worktree.path)
        and (now := status(preview)) in ("starting", "running")
    ]
    if len(active) >= cap:
        lines = [
            f"The cap on running previews ({cap}) is reached. Stop one that isn't needed with "
            f"`preview stop <id>`. The cap is max_running in {config.path()}. Running now:",
            *(f"  {preview.id}  {now}  {preview.worktree}" for preview, now in active),
        ]
        raise PreviewError("\n".join(lines))


def _identity(preview: Preview) -> Identity | None:
    if preview.pid is None or preview.process_group is None or preview.process_started is None:
        return None
    return Identity(preview.pid, preview.process_group, preview.process_started)


def _is_running(preview: Preview) -> bool:
    identity = _identity(preview)
    return identity is not None and processes.is_running(identity)


def _restore_entry(registry: Registry, port: int) -> None:
    """Make sure a running preview's URL still leads to it."""
    with _changing_serve(registry):
        serve = tailscale.serve_config()
        if port not in serve.ports():
            tailscale.add_entry(port)
        elif not serve.is_ours(port):
            raise PreviewError(
                f"The server is running, but someone else changed the Serve entry on port {port}. "
                "Run `preview stop`, then `preview start` to move to another port."
            )


def _bring_up(
    registry: Registry,
    worktree: Worktree,
    app: frameworks.App,
    existing: Preview | None,
    tailnet: tailscale.Tailnet,
    ready_timeout: float,
) -> Started:
    """End what is left of the worktree's preview, if anything, and start it."""
    if existing and existing.state != "stopped":
        # As "starting" it keeps its place under the cap until the new server is recorded.
        _end(registry, existing, then="starting")
    retries = PORT_RETRIES
    while True:
        try:
            preview = _reserve(registry, worktree, app, existing, tailnet)
        except BaseException:
            if existing:
                registry.save(_as_stopped(existing))
            raise
        try:
            preview = _launch(registry, preview, tailnet, ready_timeout)
            return Started(preview, tailnet.url(preview.port), already_running=False)
        except PortTaken:
            if retries == 0:
                raise
            retries -= 1
            existing = preview


def _reserve(
    registry: Registry,
    worktree: Worktree,
    app: frameworks.App,
    existing: Preview | None,
    tailnet: tailscale.Tailnet,
) -> Preview:
    """Record the preview as starting, on a port nothing else uses."""
    # Read before the transaction, because it is slow. Other previews' entries added meanwhile are
    # on ports that the registry already lists.
    served = tailscale.serve_config().ports()
    with registry.transaction():
        _require_room(registry, worktree)
        others = [p for p in registry.all() if existing is None or p.id != existing.id]
        port = ports.pick(
            existing.port if existing else None,
            {p.port for p in others} | served,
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
    ready_timeout: float,
) -> Preview:
    """Run a reserved preview and make it reachable. Any failure undoes all of it.

    Raises PortTaken if that worked and another program turns out to use the port.
    """
    log = log_path(registry.state_dir, preview)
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
        _check_listeners(identity.group, preview.port)
        with _changing_serve(registry):
            tailscale.add_entry(preview.port)
        preview = replace(preview, state="running")
        registry.save(preview)
        return preview
    except BaseException as error:
        problems = [str(error)]
        failure = PreviewError
        if process and preview.pid is None and process.returncode is None:
            _kill_unrecorded(process)
        try:
            _end(registry, preview)
        except PreviewError as undo_error:
            problems.append(f"Undoing the start failed too. {undo_error}")
            error.add_note(problems[-1])
        else:
            # Nothing of ours is left, so whoever still listens there is someone else.
            if ports.in_use(preview.port, tailnet.addresses):
                problems.insert(0, f"Another program uses port {preview.port}.")
                failure = PortTaken
        if not isinstance(error, PreviewError):
            raise
        if process:
            problems.append(_last_lines(log))
        raise failure("\n".join(problems)) from error


def _check_listeners(group: int, port: int) -> None:
    """Prove that the answer came from our server, and that only this Mac can reach it."""
    found = processes.listeners(group)
    exposed = sorted(
        f"{address}:{number}"
        for address, number in found
        if address == "*" or not ipaddress.ip_address(address).is_loopback
    )
    if exposed:
        raise PreviewError(
            f"The server listens on {', '.join(exposed)}, where other devices on the local network "
            f"could reach it. Make it listen on {ports.HOST} only."
        )
    if (ports.HOST, port) not in found:
        raise PreviewError(
            f"Another program answered on {ports.HOST}:{port}. The server itself must listen there."
        )


def _kill_unrecorded(process: subprocess.Popen[bytes]) -> int:
    """End a server that has no identity on record yet, with its group. Returns its exit code.

    Only for our own child before anything has collected its exit code: until then macOS can't
    give its number to another process or group.
    """
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    return process.wait()


def _end(registry: Registry, preview: Preview, then: str = "stopped") -> tuple[bool, str | None]:
    """End a preview's processes, remove its Serve entry and record the state `then`.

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
        with _changing_serve(registry):
            warning = tailscale.remove_entry(preview.port)
    except PreviewError as error:
        problems.append(
            f"The Serve entry on port {preview.port} could not be removed. {error}\n"
            f"Run `preview stop {preview.id}` again to retry."
        )
    if problems:
        raise PreviewError("\n".join(problems))
    registry.save(replace(_as_stopped(preview), state=then))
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
