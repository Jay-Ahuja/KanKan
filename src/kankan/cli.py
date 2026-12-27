"""The command line: parses arguments, runs one command, turns failures into messages."""

import argparse
import json
import os
import signal
import sys
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager

from kankan import __version__, cleanup, logs, previews, statuses, tailscale
from kankan.errors import PreviewError
from kankan.paths import state_dir
from kankan.registry import Preview, open_registry
from kankan.statuses import Status


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    words = list(sys.argv[1:] if argv is None else argv)
    # Everything after -- is the server's command, whatever it looks like.
    server_command = None
    if "--" in words:
        at = words.index("--")
        words, server_command = words[:at], words[at + 1 :]
    args = parser.parse_args(words)
    if server_command is not None:
        if args.command != "start":
            parser.error("only start takes a command after --")
        if not server_command or not server_command[0]:
            parser.error("start needs a command after --")
    try:
        if args.command == "start":
            return _start(args.json, server_command, args.dir)
        if args.command == "restart":
            return _restart(args.id)
        if args.command == "stop":
            return _stop(args.id)
        if args.command == "list":
            return _list(args.json)
        if args.command == "url":
            return _url(args.id, args.json)
        if args.command == "logs":
            return _logs(args.id, args.lines, args.follow)
        if args.command == "cleanup":
            return _cleanup(args.dry_run)
        parser.print_help()
        return 0
    except PreviewError as error:
        if args.debug:
            raise
        _print_failure(str(error), error)
        return 1
    except KeyboardInterrupt as interruption:
        if args.debug:
            raise
        _print_failure("Interrupted.", interruption)
        return 130


def _print_failure(message: str, error: BaseException) -> None:
    # The notes say what could not be undone, or was left alone.
    print("\n".join([f"kankan: {message}", *getattr(error, "__notes__", [])]), file=sys.stderr)


@contextmanager
def _signals_as_interrupts() -> Iterator[None]:
    """Treat TERM (an agent's time limit) and HUP (a closed terminal) like Ctrl-C.

    By default they end Python on the spot, and a half-started server would be left behind.
    A signal that is being ignored, as under nohup, stays ignored.
    """
    numbers = [
        number
        for number in (signal.SIGTERM, signal.SIGHUP)
        if signal.getsignal(number) != signal.SIG_IGN
    ]
    before = {number: signal.signal(number, signal.default_int_handler) for number in numbers}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kankan", description="Private dev-server previews for Git worktrees."
    )
    parser.add_argument("--version", action="version", version=f"kankan {__version__}")
    parser.add_argument("--debug", action="store_true", help="show a stack trace on failure")
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    start = commands.add_parser(
        "start",
        help="start this worktree's preview and print its URL",
        usage="kankan start [-h] [--json] [--dir FOLDER] [-- COMMAND ...]",
        epilog="COMMAND starts the server. In it, {port} and {host} stand for the address it must "
        "listen on; it also gets them as PORT and HOST. Without one, kankan.toml or the kind of "
        "project decides.",
    )
    start.add_argument("--dir", help="the app's folder, from the top of the worktree")
    stop = commands.add_parser("stop", help="stop this worktree's preview")
    restart = commands.add_parser("restart", help="stop it, then start it with the same command")
    url = commands.add_parser("url", help="print the URL of this worktree's preview")
    listing = commands.add_parser("list", help="show every preview")
    logs_ = commands.add_parser("logs", help="show the output of this worktree's server")
    logs_.add_argument(
        *("-n", "--lines"), type=_line_count, default=100, metavar="N", help="how many (100)"
    )
    logs_.add_argument(
        *("-f", "--follow"), action="store_true", help="go on with new lines until Ctrl-C"
    )
    cleaning = commands.add_parser(
        "cleanup", help="remove previews whose worktree is gone, and what crashed ones left"
    )
    cleaning.add_argument(
        "--dry-run", action="store_true", help="print what it would do, and do nothing"
    )
    for command in (stop, restart, url, logs_):
        command.add_argument("id", nargs="?", help="act on this preview instead")
    for command in (start, url, listing):
        command.add_argument("--json", action="store_true", help="print JSON")
    return parser


def _line_count(text: str) -> int:
    if not text.isdecimal():
        raise argparse.ArgumentTypeError(f"{text} is not a number of lines")
    return int(text)


def _start(as_json: bool, server_command: Sequence[str] | None, app_dir: str | None) -> int:
    with _signals_as_interrupts():
        started = previews.start(state_dir(), server_command, app_dir)
    if as_json:
        branch = started.preview.branch
        print(json.dumps(_details(started.preview, "running", started.url, branch)))
    else:
        _print_started(started)
    _print_warnings(started.warnings)
    return 0


def _restart(preview_id: str | None) -> int:
    with _signals_as_interrupts():
        started = previews.restart(state_dir(), preview_id)
    _print_started(started)
    _print_warnings(started.warnings)
    return 0


def _print_warnings(warnings: Iterable[str]) -> None:
    for warning in warnings:
        print(f"kankan: warning: {warning}", file=sys.stderr)


def _print_started(started: previews.Started) -> None:
    verb = "was already running" if started.already_running else "is running"
    print(f"{started.preview.id} {verb}.\n{started.url}")


def _stop(preview_id: str | None) -> int:
    stopped = previews.stop(state_dir(), preview_id)
    if stopped is None:
        print("This worktree has no preview.")
        return 0
    print(
        {
            "running": f"Stopped {stopped.preview.id}.",
            "stopped": f"{stopped.preview.id} is not running.",
            "crashed": f"{stopped.preview.id} had already ended, so nothing was signalled.",
            "cut off": f"The start of {stopped.preview.id} was cut off before a server was "
            "recorded, so nothing was signalled.",
        }[stopped.was]
    )
    _print_warnings([stopped.warning] if stopped.warning else [])
    return 0


def _url(preview_id: str | None, as_json: bool) -> int:
    preview = _find(preview_id)
    [seen] = statuses.look([preview])
    if seen.status == "orphaned":
        raise PreviewError(
            f"{preview.id} is orphaned: its worktree {preview.worktree} is gone. "
            "Run `kankan cleanup` to remove it."
        )
    if seen.status == "starting":
        # Not `restart`: that would end the server once the start in progress is done.
        raise PreviewError(f"{preview.id} is starting. Run `kankan start` in its worktree.")
    if seen.status != "running":
        # First the log: `logs` shows that of the latest start only.
        hint = f" To see why, run `kankan logs {preview.id}`." if seen.status == "crashed" else ""
        # Not `start`: that would forget a command or folder given on the command line.
        raise PreviewError(
            f"{preview.id} is {seen.status}.{hint} "
            f"To start it again, run `kankan restart {preview.id}`."
        )
    url = tailscale.tailnet().url(preview.port)
    print(json.dumps(_details(preview, seen.status, url, seen.branch)) if as_json else url)
    return 0


def _find(preview_id: str | None) -> Preview:
    preview = previews.find(state_dir(), preview_id)
    if preview is None:
        raise PreviewError("This worktree has no preview. Run `kankan start`.")
    return preview


def _logs(preview_id: str | None, count: int, follow: bool) -> int:
    preview = _find(preview_id)
    log, _ = logs.of(state_dir(), preview.id)

    def secrets() -> frozenset[str]:
        try:
            return previews.secrets(preview)
        except PreviewError as error:
            raise PreviewError(
                f"Can't show the log of {preview.id}, because values from its env files could "
                f"not be hidden in it. {error}\nThe log, with any such values: {log}"
            ) from error

    if secrets():
        print(
            f"kankan: *** stands for values from env files. The log with those values: {log}",
            file=sys.stderr,
        )
    # As UTF-8 whatever the terminal's settings are: servers print arrows and the like.
    output = sys.stdout.buffer
    try:
        for text in logs.read(log, count, follow, secrets):
            output.write(f"{text}\n".encode())
            output.flush()
    except KeyboardInterrupt:
        if not follow:
            raise
        # The usual way to stop following.
    except BrokenPipeError:
        # Whoever read this, such as `head`, has enough. Python would fail again at its exit.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


def _cleanup(dry_run: bool) -> int:
    report = cleanup.Report()
    try:
        with _signals_as_interrupts():
            cleanup.cleanup(state_dir(), dry_run, report)
    finally:
        # Also when it was cut off: this can't be found out afterwards.
        for line in report.done:
            print(line)
        _print_warnings(report.warnings)
        for problem in report.problems:
            print(f"kankan: {problem}", file=sys.stderr)
    if not report.done and not report.problems:
        print("Nothing to clean up.")
    return 1 if report.problems else 0


def _list(as_json: bool) -> int:
    with open_registry(state_dir()) as registry:
        items = statuses.look(registry.all())
    running = [seen.preview for seen in items if seen.status == "running"]
    urls = {}
    try:
        tailnet = tailscale.tailnet() if running else None
        urls = {preview.id: tailnet.url(preview.port) for preview in running if tailnet}
    except PreviewError as error:
        # The list is still useful without URLs.
        print(f"kankan: warning: No URLs shown. {error}", file=sys.stderr)
    details = []
    for seen in items:
        item = _details(seen.preview, seen.status, urls.get(seen.preview.id), seen.branch)
        worktree = item.pop("worktree")
        details.append(item | {"memory": seen.memory, "worktree": worktree})
    if as_json:
        print(json.dumps(details))
    elif details:
        for item in details:
            if isinstance(item["memory"], int):
                item["memory"] = f"{item['memory'] / 1024**2:.0f} MB"
        print(_table(details))
    else:
        print("No previews.")
    return 0


def _details(
    preview: Preview, status: Status, url: str | None, branch: str
) -> dict[str, str | int | None]:
    """What the commands show of a preview, in the order of the list's columns."""
    return {
        "id": preview.id,
        "repository": preview.repository_name,
        "branch": branch,
        "status": status,
        "port": preview.port,
        "url": url,
        "worktree": preview.worktree,
    }


def _table(details: Sequence[dict[str, str | int | None]]) -> str:
    rows = [[name.upper() for name in details[0]]]
    rows += [["-" if value is None else str(value) for value in item.values()] for item in details]
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    )
