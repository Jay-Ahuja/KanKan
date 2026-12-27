"""Starting, finding and stopping previews."""

import contextlib
import hashlib
import http.client
import ipaddress
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from kankan import config, frameworks, git, locks, logs, ports, processes, settings, tailscale
from kankan.errors import PreviewError
from kankan.frameworks import App
from kankan.git import Worktree, current_worktree, worktree_at
from kankan.processes import Identity, Process
from kankan.programs import TooSlowError
from kankan.registry import Preview, Registry, open_registry

LOG_LINES_ON_FAILURE = 20
# Next.js checks the origin of every request below /_next before it looks for the file.
NEXT_PROBE = "/_next/static/kankan-origin-check.js"
NEXT_PROBE_TIMEOUT = 10.0
STAY = "Use a command that keeps the server in the foreground."
# How many more ports a start tries when other programs take the one it reserved.
PORT_RETRIES = 3


class PortTaken(PreviewError):
    """Another program took the reserved port. The start was undone, so another port can do."""


@contextmanager
def uninterrupted() -> Iterator[None]:
    """Finish ending a server before Ctrl-C, TERM or HUP can act. They do so right afterwards.

    Never launch a server inside: it would inherit the blocked signals and ignore TERM.
    """
    held_back = {signal.SIGINT, signal.SIGTERM, signal.SIGHUP}
    before = signal.pthread_sigmask(signal.SIG_BLOCK, held_back)
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)


@dataclass(frozen=True)
class Started:
    preview: Preview
    url: str
    already_running: bool
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Plan:
    """What to launch, and how. Only `app` is recorded: the rest is read again by a restart."""

    app: App
    folder: Path
    environment: settings.Environment
    ready_path: str
    ready_timeout: float


def _plan(
    worktree: Worktree,
    recorded: App | None = None,
    command: Sequence[str] | None = None,
    app_dir: str | None = None,
    ready_timeout: float | None = None,
) -> _Plan:
    """Read the project and its settings. Fails if a server can't start from them.

    `recorded` is what a restart runs again. Otherwise the command and the folder come from the
    command line, then from kankan.toml, then from detection.
    """
    chosen = settings.load(worktree.path)
    folder = settings.app_folder(worktree.path, recorded.dir if recorded else app_dir or chosen.dir)
    environment = settings.environment(worktree.path, worktree.repository_path, chosen)
    if recorded:
        app = recorded
        frameworks.check(worktree.path, folder, app, environment.variables)
    else:
        given = shlex.join(command) if command else chosen.command
        app = frameworks.choose(worktree.path, folder, given, environment.variables)
    _require_program(app, folder, environment.variables.get("PATH", os.environ.get("PATH")))
    return _Plan(app, folder, environment, chosen.ready_path, ready_timeout or chosen.ready_timeout)


def _require_program(app: App, folder: Path, search_path: str | None) -> None:
    """Fail if the command's program can't be found where the launch will look for it."""
    name = shlex.split(app.command)[0]
    # The launch looks from the app folder, `which` from the current one.
    entries = os.get_exec_path({} if search_path is None else {"PATH": search_path})
    path = os.pathsep.join(str(folder / entry) for entry in entries)
    if shutil.which(str(folder / name) if "/" in name else name, path=path) is None:
        place = folder if "/" in name else "any folder of PATH"
        raise PreviewError(f"Can't run {name}: there is no such program in {place}.")


def start(
    state_dir: Path,
    command: Sequence[str] | None = None,
    app_dir: str | None = None,
    ready_timeout: float | None = None,
) -> Started:
    """Start the current worktree's preview, or find the one that is running.

    What is given here replaces the project's own settings.
    """
    worktree = current_worktree()
    with open_registry(state_dir) as registry, alone(registry, str(worktree.path)):
        existing = registry.by_worktree(str(worktree.path))
        tailnet = tailscale.connected()
        # "starting" can only be left by a start that was killed: a live one holds the lock.
        if existing and status(existing) == "running":
            _restore_entry(registry, existing.port)
            warnings = _ignored(worktree, existing, command, app_dir)
            try:
                logs.trim(logs.of(state_dir, existing.id)[0])
            except PreviewError as error:
                warnings += (str(error),)  # the preview works all the same
            current = replace(existing, branch=worktree.branch)
            return Started(current, tailnet.url(existing.port), True, warnings)
        _require_room(registry, worktree)
        plan = _plan(worktree, None, command, app_dir, ready_timeout)
        return _bring_up(registry, worktree, plan, existing, tailnet)


def _ignored(
    worktree: Worktree, running: Preview, command: Sequence[str] | None, app_dir: str | None
) -> tuple[str, ...]:
    """Say so when a start asks for something else than what is already running."""
    same_command = not command or list(command) == shlex.split(running.command)
    # Not checked any further: a folder that is ignored may as well be missing.
    same_folder = not app_dir or (
        (worktree.path / app_dir).resolve() == worktree.path / running.app_dir
    )
    if same_command and same_folder:
        return ()
    return (
        "It runs with an earlier command or folder, and this one was ignored. "
        "To use this one, run `kankan stop`, then start it again.",
    )


def restart(state_dir: Path, preview_id: str | None = None) -> Started:
    """Stop a preview, then start it with the same command. Stops nothing if that can't work."""
    with open_registry(state_dir) as registry:
        path = _worktree_path(registry, preview_id)
        with alone(registry, path):
            existing = registry.by_worktree(path)
            if existing is None:
                raise PreviewError("This worktree has no preview. Run `kankan start`.")
            tailnet = tailscale.connected()
            worktree = worktree_at(Path(path))
            if worktree is None:
                raise PreviewError(
                    f"{path} is no longer a Git worktree, so {existing.id} can't start there. "
                    f"To stop it, run `kankan stop {existing.id}`."
                )
            _require_room(registry, worktree)
            app = App(existing.framework, existing.command, existing.app_dir)
            return _bring_up(registry, worktree, _plan(worktree, app), existing, tailnet)


@dataclass(frozen=True)
class Stopped:
    preview: Preview
    was: str  # its status before. "starting": cut off before a server was recorded
    warning: str | None = None


def stop(state_dir: Path, preview_id: str | None = None) -> Stopped | None:
    """Stop a preview. None if the current worktree has none."""
    with open_registry(state_dir) as registry:
        path = _worktree_path(registry, preview_id)
        with alone(registry, path):
            preview = registry.by_worktree(path)
            if preview is None:
                return None
            if preview.state == "stopped":
                return Stopped(preview, "stopped")
            ended, warning = end(registry, preview)
            was = "running" if ended else "starting" if preview.pid is None else "crashed"
            return Stopped(preview, was, warning)


def find(state_dir: Path, preview_id: str | None = None) -> Preview | None:
    with open_registry(state_dir) as registry:
        return _find(registry, preview_id)


@dataclass(frozen=True)
class Seen:
    """A preview as it is now, next to what the registry says."""

    preview: Preview
    status: str  # starting, running, stopped, crashed or orphaned
    branch: str
    memory: int | None  # of its whole process group, in bytes. None without a main process


def look(previews: Sequence[Preview]) -> list[Seen]:
    """Look once at the processes on this Mac, and at each preview's worktree."""
    now = processes.snapshot()
    alive = _alive(previews, now)
    # Each worktree takes a few runs of Git. Together they stay well under a second.
    with ThreadPoolExecutor(max_workers=8) as pool:
        branches = list(pool.map(_current_branch, previews))
    return [
        Seen(
            preview,
            "orphaned"
            if branch is None or (preview.id in alive and _is_replaced(preview))
            else state,
            branch or preview.branch,
            sum(p.memory for p in now if p.identity.group == preview.process_group)
            if preview.id in alive
            else None,
        )
        for preview, state, branch in zip(previews, _states(previews, now), branches, strict=True)
    ]


def status(preview: Preview) -> str:
    [seen] = look([preview])
    return seen.status


def _current_branch(preview: Preview) -> str | None:
    """None if its worktree is gone."""
    path = Path(preview.worktree)
    try:
        return None if git.is_gone(path) else git.branch_at(path) or preview.branch
    except TooSlowError:
        return preview.branch  # the last known one. Nothing says that the worktree is gone.


def _is_replaced(preview: Preview) -> bool:
    """Whether a running server's worktree was deleted, and its path now has a newer folder.

    The server still works in the deleted one, so it isn't that of the new worktree.
    """
    try:
        created = Path(preview.worktree).stat().st_birthtime
    except OSError:
        return False  # unknown, and `cleanup` acts on the answer
    # Whole seconds, as in the record.
    moment = datetime.fromtimestamp(int(created), UTC).isoformat()
    return preview.process_started is not None and moment > preview.process_started


def _alive(previews: Iterable[Preview], now: Iterable[Process]) -> set[str]:
    """The IDs of the previews whose main process runs."""
    identities = {process.identity for process in now}
    return {preview.id for preview in previews if _identity(preview) in identities}


def _states(previews: Sequence[Preview], now: Sequence[Process]) -> list[str]:
    """Each preview's status, except that an orphaned one isn't recognised."""
    alive = _alive(previews, now)
    booted = processes.boot_time(now)

    def state(preview: Preview) -> str:
        identity = _identity(preview)
        if identity is None or preview.id in alive:
            return preview.state
        # A restart of the Mac ends every server, which is no crash.
        return "stopped" if identity.started < booted else "crashed"

    return [state(preview) for preview in previews]


def secrets(preview: Preview) -> frozenset[str]:
    """The env file values that nothing printed about a preview may show."""
    worktree = Path(preview.worktree)
    if status(preview) == "orphaned":
        raise PreviewError(f"Its worktree {worktree} is gone, and its settings with it.")
    return settings.environment(
        worktree, Path(preview.repository_path), settings.load(worktree)
    ).secrets


def _find(registry: Registry, preview_id: str | None) -> Preview | None:
    return registry.by_worktree(_worktree_path(registry, preview_id))


def _worktree_path(registry: Registry, preview_id: str | None) -> str:
    """The worktree a command acts on: the current one, or that of the preview with this ID."""
    if preview_id is None:
        return str(current_worktree().path)
    preview = registry.by_id(preview_id)
    if preview is None:
        raise PreviewError(f"No preview has the ID {preview_id}. Run `kankan list` to see them.")
    return preview.worktree


def alone(registry: Registry, worktree: str) -> AbstractContextManager[None]:
    """Let one command at a time change a worktree's preview. Read its record only inside."""
    waiting = f"Waiting for another kankan command for {worktree} to finish."
    return locks.hold(registry.state_dir, _lock_name(worktree), waiting)


def _lock_name(worktree: str) -> str:
    return hashlib.sha256(worktree.encode()).hexdigest()


def _changing_serve(registry: Registry) -> AbstractContextManager[None]:
    """Let one command at a time change the Serve configuration, which all previews share.

    Every change first reads the configuration to see whose entries it has.
    """
    return locks.hold(registry.state_dir, "serve")


def _require_room(registry: Registry, worktree: Worktree) -> None:
    """Fail if the cap leaves no room for this worktree's preview."""
    if active := _at_cap(registry, worktree):
        raise _cap_reached(registry, active)


def _at_cap(registry: Registry, worktree: Worktree) -> list[Preview]:
    """The other previews that take up places, if they leave none for this worktree's."""
    others = [preview for preview in registry.all() if preview.worktree != str(worktree.path)]
    active = [
        preview
        for preview, state in zip(others, _states(others, processes.snapshot()), strict=True)
        if state in ("starting", "running")
    ]
    return active if len(active) >= config.max_running() else []


def _cap_reached(registry: Registry, active: Sequence[Preview]) -> PreviewError:
    """Say what takes up the places. Runs Git and tries locks, so not for inside a transaction."""
    seen = look(active)
    lines = [
        f"The cap on running previews ({config.max_running()}) is reached. Stop one that isn't "
        f"needed with `kankan stop <id>`. The cap is max_running in {config.path()}. Running now:",
        *(f"  {one.preview.id}  {one.status}  {one.preview.worktree}" for one in seen),
    ]
    if any(one.status == "orphaned" for one in seen):
        lines.append("To stop the orphaned ones, run `kankan cleanup`.")
    lines += [
        f"The start of {one.preview.id} was cut off. To clear that, run `kankan cleanup`."
        for one in seen
        if one.status == "starting" and _was_cut_off(registry, one.preview)
    ]
    return PreviewError("\n".join(lines))


def _was_cut_off(registry: Registry, preview: Preview) -> bool:
    """Whether a preview is recorded as starting without a server, and no start is at work on it."""
    with locks.is_free(registry.state_dir, _lock_name(preview.worktree)) as free:
        # Read again: the start may have finished since.
        now = registry.by_worktree(preview.worktree) if free else None
        return now is not None and now.state == "starting" and now.pid is None


def _identity(preview: Preview) -> Identity | None:
    if preview.pid is None or preview.process_group is None or preview.process_started is None:
        return None
    return Identity(preview.pid, preview.process_group, preview.process_started)


def _restore_entry(registry: Registry, port: int) -> None:
    """Make sure a running preview's URL still leads to it."""
    with _changing_serve(registry):
        serve = tailscale.serve_config()
        if port not in serve.ports():
            tailscale.add_entry(port)
        elif not serve.is_ours(port):
            raise PreviewError(
                f"The server is running, but someone else changed the Serve entry on port {port}. "
                "Run `kankan stop`, then `kankan start` to move to another port."
            )


def _bring_up(
    registry: Registry,
    worktree: Worktree,
    plan: _Plan,
    existing: Preview | None,
    tailnet: tailscale.Tailnet,
) -> Started:
    """End what is left of the worktree's preview, if anything, and start it."""
    left_alone = None
    retries = PORT_RETRIES
    try:
        if existing and existing.state != "stopped":
            # As "starting" it keeps its place under the cap until the new server is recorded.
            _, left_alone = end(registry, existing, then="starting")
        while True:
            preview = _reserve(registry, worktree, plan.app, existing, tailnet)
            if retries == PORT_RETRIES:
                # Once for all tries: the previous log is that of the previous start.
                logs.rotate(registry.state_dir, preview.id)
            try:
                preview, blocked = _launch(registry, preview, plan, tailnet)
                warnings = tuple(warning for warning in (left_alone, blocked) if warning)
                return Started(preview, tailnet.url(preview.port), False, warnings)
            except PortTaken:
                if retries == 0:
                    raise
                retries -= 1
                existing = preview
    except BaseException:
        _give_up_place(registry, worktree)
        raise


@uninterrupted()
def _give_up_place(registry: Registry, worktree: Worktree) -> None:
    """Free the place under the cap of a start that ended before it had a server on record.

    A record with a PID stays as it is: the next start or stop needs it to end that server.
    """
    preview = registry.by_worktree(str(worktree.path))
    if preview and preview.pid is None:
        registry.save(_as_stopped(preview))


def _reserve(
    registry: Registry,
    worktree: Worktree,
    app: App,
    existing: Preview | None,
    tailnet: tailscale.Tailnet,
) -> Preview:
    """Record the preview as starting, on a port nothing else uses."""
    # Read before the transaction, because it is slow. Other previews' entries added meanwhile are
    # on ports that the registry already lists.
    served = tailscale.serve_config().ports()
    with registry.transaction():
        active = _at_cap(registry, worktree)
        if not active:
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
                app_dir=app.dir,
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
    raise _cap_reached(registry, active)


def _launch(
    registry: Registry,
    preview: Preview,
    plan: _Plan,
    tailnet: tailscale.Tailnet,
) -> tuple[Preview, str | None]:
    """Run a reserved preview and make it reachable. Any failure undoes all of it.

    Returns the running preview, and a warning. Raises PortTaken if the undo worked and another
    program turns out to use the port.
    """
    log, _ = logs.of(registry.state_dir, preview.id)
    # Not str.format: a command may contain other braces.
    command = [
        part.replace("{host}", ports.HOST).replace("{port}", str(preview.port))
        for part in shlex.split(preview.command)
    ]
    env = {
        **os.environ,
        "PWD": str(plan.folder),
        "BROWSER": "none",  # Create React App and Vite can open one on this Mac
        **plan.environment.variables,
        "HOST": ports.HOST,
        "PORT": str(preview.port),
        # Vite refuses unknown hostnames. Allow this Mac's Tailscale name only.
        "__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS": tailnet.name,
    }
    process = None
    launched_at = _now()
    try:
        process = processes.launch(command, plan.folder, env, log)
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
        _wait_until_ready(process, preview.port, plan.ready_timeout, plan.ready_path)
        _check_listeners(identity.group, preview.port)
        warning = _blocked_by_next(plan.folder, preview.port, tailnet)
        with _changing_serve(registry):
            tailscale.add_entry(preview.port)
        preview = replace(preview, state="running")
        registry.save(preview)
        return preview, warning
    except BaseException as error:
        problems = [str(error)]
        failure = PreviewError
        try:
            with uninterrupted():
                if process and preview.pid is None and process.returncode is None:
                    _kill_unrecorded(process)
                end(registry, preview)
        except PreviewError as undo_error:
            problems.append(f"Undoing the start failed too. {undo_error}")
            error.add_note(problems[-1])
        else:
            # Nothing that is provably ours is left. Whoever still listens there is someone else,
            # or a server that the command moved out of its process group.
            left = _left_in_background(preview, launched_at)
            if left:
                problems.append(left)
                error.add_note(left)
            elif ports.in_use(preview.port, tailnet.addresses):
                problems.insert(0, f"Another program uses port {preview.port}.")
                failure = PortTaken
        if not isinstance(error, PreviewError):
            raise
        if process:
            problems.append(_last_lines(log, plan.environment.secrets))
        raise failure("\n".join(problems)) from error


def _left_in_background(preview: Preview, launched_at: str) -> str | None:
    """What to tell the user if a failed start may have left a server that isn't provably ours."""
    server = f"a server on port {preview.port} in the background"
    try:
        left = processes.left_listening(preview.port, launched_at, Path(preview.worktree))
    except PreviewError as error:
        return f"Can't tell whether it left {server}. {error}"
    if not left:
        return None
    return (
        f"It seems to have left {server}: PID {', '.join(map(str, left))}. That can't be proven, "
        f"so it was left alone. Check it, and end it yourself. {STAY}"
    )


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


@uninterrupted()
def end(registry: Registry, preview: Preview, then: str = "stopped") -> tuple[bool, str | None]:
    """End a preview's processes, remove its Serve entry and record the state `then`.

    Returns whether it was still running, and a warning. If either part fails, the record stays as
    it was, so that the next stop or start tries again.
    """
    problems = []
    ended = False
    warning = None
    unrecorded = None
    identity = _identity(preview)
    try:
        unrecorded = _unrecorded_server(preview)
        ended = identity is not None and processes.end_group(identity, Path(preview.worktree))
    except PreviewError as error:
        problems.append(str(error))
    try:
        with _changing_serve(registry):
            warning = tailscale.remove_entry(preview.port)
    except PreviewError as error:
        problems.append(
            f"The Serve entry on port {preview.port} could not be removed. {error}\n"
            f"Run `kankan stop {preview.id}` again to retry."
        )
    if problems:
        raise PreviewError("\n".join(problems))
    registry.save(replace(_as_stopped(preview), state=then))
    return ended, _joined(unrecorded, warning)


def check_end(_registry: Registry, preview: Preview) -> tuple[bool, str | None]:
    """What `end` would return, or a reason why it would fail. Changes nothing."""
    identity = _identity(preview)
    left = identity is not None and processes.remains(identity, Path(preview.worktree))
    foreign = tailscale.foreign_entry(tailscale.serve_config(), preview.port)
    return left, _joined(_unrecorded_server(preview), foreign)


def _joined(*warnings: str | None) -> str | None:
    return " ".join(warning for warning in warnings if warning) or None


def _unrecorded_server(preview: Preview) -> str | None:
    """A warning about the server of a start that was killed before it could record its PID.

    The last chance to say so: once the record is cleared, nothing leads to that server. So this
    fails, and the record stays, when it can't be told.
    """
    if preview.state != "starting" or preview.pid is not None:
        return None
    left = processes.left_listening(preview.port, preview.created_at, Path(preview.worktree))
    if not left:
        return None
    return (
        f"PID {', '.join(map(str, left))} listens on its port {preview.port}, and is probably the "
        f"server of the start of {preview.id} that was cut off. That can't be proven, so it was "
        "left alone. Check it, and end it yourself."
    )


def _as_stopped(preview: Preview) -> Preview:
    return replace(preview, state="stopped", pid=None, process_group=None, process_started=None)


def _wait_until_ready(
    process: subprocess.Popen[bytes], port: int, timeout: float, path: str
) -> None:
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        code = process.poll()
        if code is not None:
            raise _ended_early(code)
        # Any answer will do, an error page too. No answer yet: try again.
        if _answer(port, path, remaining) is not None:
            return
        time.sleep(0.1)
    raise PreviewError(
        f"Nothing answered on {ports.HOST}:{port} within {timeout:g} seconds. The server must "
        "listen on that port. A command gets it as {port} or as the variable PORT."
    )


def _answer(
    port: int, path: str, timeout: float, headers: Mapping[str, str] | None = None
) -> int | None:
    """The status of the server's answer, or None if there is none in time."""
    with (
        contextlib.suppress(OSError, http.client.HTTPException),
        contextlib.closing(
            http.client.HTTPConnection(ports.HOST, port, timeout=timeout)
        ) as connection,
    ):
        connection.request("GET", path, headers=dict(headers or {}))
        with connection.getresponse() as response:
            return response.status
    return None


def _blocked_by_next(folder: Path, port: int, tailnet: tailscale.Tailnet) -> str | None:
    """A warning if Next.js would refuse live reload through the preview's URL.

    It asks the server rather than reading next.config, which is a program.
    """
    if not frameworks.uses_next(folder):
        return None
    through_url = {"Host": f"{tailnet.name}:{port}", "Origin": tailnet.url(port)}
    if (
        _answer(port, NEXT_PROBE, NEXT_PROBE_TIMEOUT, through_url) != 403
        # A project that refuses everyone says nothing about origins.
        or _answer(port, NEXT_PROBE, NEXT_PROBE_TIMEOUT) == 403
    ):
        return None
    return (
        "Next.js refuses live reload through this URL. Add this line to the settings in "
        f'next.config:\n  allowedDevOrigins: ["{tailnet.name}"],'
    )


def _ended_early(code: int) -> PreviewError:
    hint = f" {STAY}" if code == 0 else ""
    return PreviewError(f"The server ended with exit code {code} before it answered.{hint}")


def _last_lines(log: Path, secrets: Collection[str]) -> str:
    # Masked first: a secret can span lines.
    text = log.read_text(errors="replace")
    masked = settings.mask(text, secrets)
    lines = masked.splitlines()[-LOG_LINES_ON_FAILURE:]
    if masked != text:
        lines.append(
            f"(*** stands for values from env files. The whole log, with those values: {log})"
        )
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
