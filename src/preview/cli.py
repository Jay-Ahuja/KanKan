"""The command line: parses arguments, runs one command, turns failures into messages."""

import argparse
import sys
from collections.abc import Sequence

from preview import __version__
from preview.errors import PreviewError
from preview.paths import state_dir
from preview.registry import Preview, open_registry


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            return _list()
        parser.print_help()
        return 0
    except PreviewError as error:
        if args.debug:
            raise
        print(f"preview: {error}", file=sys.stderr)
        return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="preview", description="Private dev-server previews for Git worktrees."
    )
    parser.add_argument("--version", action="version", version=f"preview {__version__}")
    parser.add_argument("--debug", action="store_true", help="show a stack trace on failure")
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    commands.add_parser("list", help="show every preview")
    return parser


def _list() -> int:
    with open_registry(state_dir()) as registry:
        previews = registry.all()
    if not previews:
        print("No previews.")
        return 0
    print(_table(previews))
    return 0


def _table(previews: Sequence[Preview]) -> str:
    rows = [("ID", "REPOSITORY", "BRANCH", "STATUS", "PORT", "WORKTREE")]
    rows += [
        (p.id, p.repository_name, p.branch, p.state, str(p.port), p.worktree) for p in previews
    ]
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    )
