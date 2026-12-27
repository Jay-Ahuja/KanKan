"""Install `preview` for this account, or remove it again. Run by install.sh.

Places and markers are checked before anything changes, and files that the installer didn't make, or
text outside its markers, are never touched.
"""

import argparse
import os
import shlex
import shutil
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from build import ROOT, build
from preview.errors import PreviewError
from preview.paths import default_state_dir
from preview.registry import FILE_NAME, open_registry

INSTRUCTIONS = ROOT / "scripts" / "agent-instructions.md"
AGENT_FILES = (".claude/CLAUDE.md", ".codex/AGENTS.md")
START = b"<!-- preview:start -->"
END = b"<!-- preview:end -->"
UNFINISHED = "It may be half done. Run it again to finish: that is safe."


def install(home: Path) -> list[str]:
    """Install or upgrade. Returns what to tell the user."""
    copy, launcher = _places(home)
    section = START + b"\n" + INSTRUCTIONS.read_bytes().strip() + b"\n" + END
    agent_files = _agent_files(home)
    staged = copy.with_name(".preview-new")
    copy.parent.mkdir(parents=True, exist_ok=True)
    # The launcher that build makes leads to the staged copy. Ours leads to the final place.
    script = build(staged).read_text()
    script = script.replace(shlex.quote(str(staged / "app")), shlex.quote(str(copy / "app")))
    shutil.rmtree(staged / "bin")
    _remove_copy(copy)
    staged.rename(copy)
    launcher.parent.mkdir(parents=True, exist_ok=True)
    _write(launcher, script.encode(), 0o755)

    lines = [f"Installed preview: {launcher}"]
    for path in agent_files:
        # Read again only now: someone may have edited it since the check.
        content = _with_section(path, section)
        backup = _backup(path)
        if path.exists() and _section(path) is None and not backup.exists():
            _write(backup, path.read_bytes(), _mode(path))
            lines.append(f"Kept a copy of {path.name} as it was: {backup}")
        _write(path, content, _mode(path))
        lines.append(f"Wrote the instructions for agents in {path}")
    if str(launcher.parent) not in os.environ.get("PATH", "").split(os.pathsep):
        lines.append(f"{launcher.parent} is not on your PATH. Add it, or agents won't find it.")
    return lines


def uninstall(home: Path) -> list[str]:
    """Remove what `install` added. Returns what to tell the user."""
    copy, launcher = _places(home)
    agent_files = _agent_files(home)
    state = default_state_dir(home)
    _require_all_stopped(state)
    lines = []
    if launcher.exists():
        launcher.unlink()
        lines.append(f"Removed {launcher}")
    for path in agent_files:
        if _section(path) is None:
            continue
        # Read again only now: someone may have edited it since the check.
        content = _without_section(path)
        if content or _backup(path).exists():
            _write(path, content, _mode(path))
            lines.append(f"Removed the instructions for agents from {path}")
        else:
            path.unlink()  # the installer made it, and nothing was added
            lines.append(f"Removed {path}")
    if copy.exists():
        lines.append(f"Removed {copy}")
    _remove_copy(copy)
    shutil.rmtree(copy.with_name(".preview-new"), ignore_errors=True)
    if not lines:
        lines.append("preview is not installed.")
    if state.exists():
        lines.append(f"Its registry and logs are still in {state}. Delete them if you like.")
    return lines


def _places(home: Path) -> tuple[Path, Path]:
    """Where the copy and the launcher go. Fails if something else is there."""
    copy = home / ".local" / "share" / "preview"
    launcher = home / ".local" / "bin" / "preview"
    ours = f" -I {shlex.quote(str(copy / 'app'))} ".encode()
    for path, is_ours in (
        (copy, not copy.is_symlink() and (copy / "app" / "preview" / "cli.py").is_file()),
        (launcher, launcher.is_file() and ours in launcher.read_bytes()),
    ):
        if os.path.lexists(path) and not is_ours:
            raise PreviewError(
                f"{path} was not made by this installer, so nothing was changed. "
                "Move it away, then run this again."
            )
    return copy, launcher


def _remove_copy(copy: Path) -> None:
    """Remove the installed copy, and what a cut-off run left of an earlier one."""
    old = copy.with_name(".preview-old")
    if old.exists():
        shutil.rmtree(old)
    if copy.exists():
        # Renamed first: a half-deleted copy would no longer be recognised as ours.
        copy.rename(old)
        shutil.rmtree(old)


def _require_all_stopped(state: Path) -> None:
    """Fail if a preview still has a server, or a Serve entry that only `preview` would remove."""
    if not (state / FILE_NAME).exists():
        return  # opening it would create it
    with open_registry(state) as registry:
        active = [preview for preview in registry.all() if preview.state != "stopped"]
    if active:
        raise PreviewError(
            "\n".join(
                [
                    "These previews are running, or left something behind. Nothing was changed. "
                    "Stop them first:",
                    *(f"  preview stop {preview.id}" for preview in active),
                ]
            )
        )


def _agent_files(home: Path) -> list[Path]:
    """The files themselves, where they are links: writing would replace the link.

    Fails if the section in one of them is damaged.
    """
    paths = list(dict.fromkeys((home / name).resolve() for name in AGENT_FILES))
    for path in paths:
        _section(path)
    return paths


def _backup(path: Path) -> Path:
    return path.with_name(f"{path.name}.before-preview")


def _section(path: Path) -> tuple[bytes, bytes] | None:
    """What comes before and after the section, or None without one. Fails if it is damaged.

    In bytes, so that text in any encoding stays as it is.
    """
    content = path.read_bytes() if path.exists() else b""
    counts = (content.count(START), content.count(END))
    if counts == (0, 0):
        return None
    before, _, rest = content.partition(START)
    _, end, after = rest.partition(END)
    if counts != (1, 1) or not end:
        raise PreviewError(
            f"{path} should have {START.decode()} once, and {END.decode()} once after it. "
            "Nothing was changed. Repair or delete these markers, then run this again."
        )
    return before, after


def _with_section(path: Path, section: bytes) -> bytes:
    around = _section(path)
    if around:
        return around[0] + section + around[1]
    content = path.read_bytes() if path.exists() else b""
    # One line break before the section and one after it: _without_section takes these away again.
    return content + (b"\n" if content else b"") + section + b"\n"


def _without_section(path: Path) -> bytes:
    before, after = _section(path) or (b"", b"")
    after = after.removeprefix(b"\n")
    shorter = before.removesuffix(b"\n")
    if after and shorter and not shorter.endswith(b"\n"):
        return before + after  # that line break now separates two lines of the user's
    return shorter + after


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777 if path.exists() else 0o644


def _write(path: Path, content: bytes, mode: int) -> None:
    """Write a file in one step, so that being cut off never leaves half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    new = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(content)
        new.chmod(mode)
        new.replace(path)
    except BaseException:
        new.unlink(missing_ok=True)  # missing when cut off right after the replace
        raise


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="install.sh", description="Install preview.")
    parser.add_argument("--uninstall", action="store_true", help="remove it again")
    action = uninstall if parser.parse_args(argv).uninstall else install
    try:
        print("\n".join(action(Path.home())))
    except PreviewError as error:
        print(f"install: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"install: {error}\n{UNFINISHED}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(f"install: Interrupted.\n{UNFINISHED}", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
