"""The command line: parses arguments, runs one command, turns failures into messages."""

import argparse
import json
import signal
import sys
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager

from preview import __version__, previews, tailscale
from preview.errors import PreviewError
from preview.paths import state_dir
from preview.registry import Preview, open_registry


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
        parser.print_help()
        return 0
    except PreviewError as error:
        if args.debug:
            raise
        print(f"preview: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt as interruption:
        if args.debug:
            raise
        # The notes say what could not be undone.
        lines = ["preview: Interrupted.", *getattr(interruption, "__notes__", [])]
        print("\n".join(lines), file=sys.stderr)
        return 130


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
        prog="preview", description="Private dev-server previews for Git worktrees."
    )
    parser.add_argument("--version", action="version", version=f"preview {__version__}")
    parser.add_argument("--debug", action="store_true", help="show a stack trace on failure")
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    start = commands.add_parser(
        "start",
        help="start this worktree's preview and print its URL",
        usage="preview start [-h] [--json] [--dir FOLDER] [-- COMMAND ...]",
        epilog="COMMAND starts the server. In it, {port} and {host} stand for the address it must "
        "listen on; it also gets them as PORT and HOST. Without one, preview.toml or the kind of "
        "project decides.",
    )
    start.add_argument("--dir", help="the app's folder, from the top of the worktree")
    stop = commands.add_parser("stop", help="stop this worktree's preview")
    restart = commands.add_parser("restart", help="stop it, then start it with the same command")
    url = commands.add_parser("url", help="print the URL of this worktree's preview")
    listing = commands.add_parser("list", help="show every preview")
    for command in (stop, restart, url):
        command.add_argument("id", nargs="?", help="act on this preview instead")
    for command in (start, url, listing):
        command.add_argument("--json", action="store_true", help="print JSON")
    return parser


def _start(as_json: bool, server_command: Sequence[str] | None, app_dir: str | None) -> int:
    with _signals_as_interrupts():
        started = previews.start(state_dir(), server_command, app_dir)
    if as_json:
        print(json.dumps(_details(started.preview, "running", started.url)))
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
        print(f"preview: warning: {warning}", file=sys.stderr)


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
        }[stopped.was]
    )
    _print_warnings([stopped.warning] if stopped.warning else [])
    return 0


def _url(preview_id: str | None, as_json: bool) -> int:
    preview = previews.find(state_dir(), preview_id)
    if preview is None:
        raise PreviewError("This worktree has no preview. Run `preview start`.")
    status = previews.status(preview)
    if status != "running":
        log = previews.log_path(state_dir(), preview)
        hint = f" Its log: {log}" if status == "crashed" else ""
        raise PreviewError(f"{preview.id} is {status}. Run `preview start` in its worktree.{hint}")
    url = tailscale.tailnet().url(preview.port)
    print(json.dumps(_details(preview, status, url)) if as_json else url)
    return 0


def _list(as_json: bool) -> int:
    with open_registry(state_dir()) as registry:
        items = previews.statuses(registry.all())
    running = [preview for preview, status in items if status == "running"]
    urls = {}
    try:
        tailnet = tailscale.tailnet() if running else None
        urls = {preview.id: tailnet.url(preview.port) for preview in running if tailnet}
    except PreviewError as error:
        # The list is still useful without URLs.
        print(f"preview: warning: No URLs shown. {error}", file=sys.stderr)
    details = [_details(preview, status, urls.get(preview.id)) for preview, status in items]
    if as_json:
        print(json.dumps(details))
    elif details:
        print(_table(details))
    else:
        print("No previews.")
    return 0


def _details(preview: Preview, status: str, url: str | None) -> dict[str, str | int | None]:
    """What the commands show of a preview, in the order of the list's columns."""
    return {
        "id": preview.id,
        "repository": preview.repository_name,
        "branch": preview.branch,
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
