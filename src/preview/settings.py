"""A project's settings: preview.toml at the top of its worktree, and the env files it names.

Values from env files are secrets. They go to the server and nowhere else, so no message here
repeats any part of an env file.
"""

import json
import re
import shlex
import tomllib
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from preview.errors import PreviewError

FILE_NAME = "preview.toml"
MAX_READY_TIMEOUT = 3600

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")
# One `NAME=value` of an env file. Quoted values can span lines, and only a comment may follow.
ASSIGNMENT = re.compile(
    rf"""
    [ \t]* (?:export[ \t]+)? (?P<name>{NAME.pattern}) [ \t]* = [ \t]*+
    (?:
        (?: '(?P<single>[^']*)' | "(?P<double>(?:[^"\\]|\\.)*)" ) [ \t]* (?:\#[^\n]*)?
        | (?P<plain>(?!['"])[^\n]*)
    )
    (?:\n|\Z)
    """,
    re.VERBOSE | re.DOTALL,
)
IGNORED_LINE = re.compile(r"[ \t]*(?:#[^\n]*)?(?:\n|\Z)")
ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\", "$": "$"}


@dataclass(frozen=True)
class Settings:
    """What preview.toml can hold. Field names are the setting names."""

    command: str | None = None
    dir: str = "."
    env_files: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    ready_path: str = "/"
    ready_timeout: float = 60.0


@dataclass(frozen=True)
class Environment:
    """What the settings add to a server's environment. Never print or store the values."""

    variables: Mapping[str, str] = field(repr=False)
    secrets: frozenset[str] = field(repr=False)  # every value that came from an env file


def load(worktree: Path) -> Settings:
    """Read preview.toml. The file and everything in it are optional."""
    path = worktree / FILE_NAME
    try:
        values = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Settings()
    except (OSError, ValueError) as error:
        raise PreviewError(f"Can't read {path}: {error}") from error
    problem = _problem(values)
    if problem:
        raise PreviewError(f"{path}: {problem}")
    if "env_files" in values:
        values["env_files"] = tuple(values["env_files"])
    return Settings(**values)


def _problem(values: Mapping[str, Any]) -> str | None:
    known = [setting.name for setting in fields(Settings)]
    unknown = sorted(values.keys() - set(known))
    if unknown:
        return f"unknown setting: {', '.join(unknown)}. Known are {', '.join(known)}."
    if "command" in values and not _is_command(values["command"]):
        return (
            "command must be a command in quotes, such as "
            "'npm run dev -- --host {host} --port {port}'."
        )
    if "dir" in values and not _is_text(values["dir"]):
        return "dir must be a folder name in quotes."
    files = values.get("env_files", [])
    if not isinstance(files, list) or not all(_is_text(name) for name in files):
        return "env_files must be a list of file names, such as ['.env.local']."
    env = values.get("env", {})
    if not isinstance(env, dict) or not all(
        NAME.fullmatch(name) and isinstance(value, str) and "\0" not in value
        for name, value in env.items()
    ):
        return "env must be names with values in quotes, such as { LOG_LEVEL = 'debug' }."
    ready_path = values.get("ready_path", "/")
    if not isinstance(ready_path, str) or not re.fullmatch(r"/[!-~]*", ready_path):
        return "ready_path must start with / and contain no spaces."
    timeout = values.get("ready_timeout", 1)
    if (
        type(timeout) not in (int, float)  # true counts as an int, but means nothing here
        or not 0 < timeout <= MAX_READY_TIMEOUT  # false for nan as well
    ):
        return f"ready_timeout must be a number of seconds, at most {MAX_READY_TIMEOUT}."
    return None


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "\0" not in value


def _is_command(value: object) -> bool:
    if not isinstance(value, str) or not _is_text(value):
        return False
    try:
        return bool(shlex.split(value)[0])
    except ValueError:  # a quote that is never closed
        return False


def app_folder(worktree: Path, name: str) -> Path:
    """The folder the server runs in. It must stay inside the worktree, links included."""
    folder = (worktree / name).resolve()
    if not folder.is_relative_to(worktree):
        raise PreviewError(f"The app folder {name} is outside the repository.")
    if not folder.is_dir():
        raise PreviewError(f"There is no folder {name} in {worktree}.")
    return folder


def environment(worktree: Path, main_checkout: Path, settings: Settings) -> Environment:
    """Collect the variables. A file missing in the worktree is read from the main checkout.

    Highest first: `env`, files in the worktree, files in the main checkout. Of two files in the
    same place, the one listed later wins.
    """
    from_main: dict[str, str] = {}
    from_worktree: dict[str, str] = {}
    secrets: set[str] = set()
    for name in settings.env_files:
        in_worktree = _env_file(worktree, name, (worktree, main_checkout))
        path = in_worktree or _env_file(main_checkout, name, (main_checkout,))
        if path is None:
            raise PreviewError(
                f"The env file {name} is neither in {worktree} nor in the main checkout, "
                f"{main_checkout}. Create it, or remove it from env_files in {FILE_NAME}."
            )
        found = _read_env_file(path)
        (from_worktree if in_worktree else from_main).update(found)
        secrets.update(found.values())
    return Environment(from_main | from_worktree | dict(settings.env), frozenset(secrets))


def _env_file(folder: Path, name: str, allowed: Collection[Path]) -> Path | None:
    path = folder / name
    if (
        Path(name).is_absolute()
        or ".." in Path(name).parts
        or not any(path.resolve().is_relative_to(top) for top in allowed)
    ):
        raise PreviewError(f"The env file {name} is outside the repository.")
    return path if path.exists() else None


def _read_env_file(path: Path) -> dict[str, str]:
    # `from None`: the original error can quote the contents.
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as error:
        raise PreviewError(f"Can't read {path}: {error.strerror}") from None
    except UnicodeDecodeError:
        raise PreviewError(f"Can't read {path}: it isn't UTF-8 text.") from None
    values = {}
    position = 0
    while position < len(text):
        if ignored := IGNORED_LINE.match(text, position):
            position = ignored.end()
            continue
        found = ASSIGNMENT.match(text, position)
        if found is None or "\0" in found[0]:
            line = text.count("\n", 0, position) + 1
            raise PreviewError(f"Can't read line {line} of {path}. Write it as NAME=value.")
        values[found["name"]] = _value(found)
        position = found.end()
    return values


def _value(found: re.Match[str]) -> str:
    if found["single"] is not None:
        return found["single"]
    if found["double"] is not None:
        return re.sub(
            r"\\(.)",
            lambda escape: ESCAPES.get(escape[1], escape[0]),
            found["double"],
            flags=re.DOTALL,
        )
    # A comment needs a space before it, so that `a#b` stays whole.
    return re.sub(r"(^|\s)#.*", "", found["plain"]).strip()


def mask(text: str, secrets: Collection[str]) -> str:
    """Replace secret values, also a single line of one, and as JSON or Python would escape it."""
    lines = {line for secret in secrets for line in (secret, *secret.splitlines())}
    parts = lines | {line.strip() for line in lines}
    forms = {
        form
        for part in parts
        if part.strip()
        for form in (
            part,
            json.dumps(part)[1:-1],
            json.dumps(part, ensure_ascii=False)[1:-1],
            repr(part)[1:-1],
        )
    }
    # Find all of them before replacing any: they can overlap. The lookahead finds a form that
    # overlaps itself, too.
    spans = sorted(
        found.span(1) for form in forms for found in re.finditer(f"(?=({re.escape(form)}))", text)
    )
    masked: list[str] = []
    end = 0  # of what is already covered
    for start, stop in spans:
        if start > end or not masked:
            masked += [text[end:start], "***"]
        end = max(end, stop)
    return "".join([*masked, text[end:]])
