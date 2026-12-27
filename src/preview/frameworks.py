"""What kind of project a folder holds, the command that starts it, and what it needs first."""

import json
import os
import re
import shlex
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from preview.errors import PreviewError
from preview.ports import HOST
from preview.settings import FILE_NAME


@dataclass(frozen=True)
class App:
    framework: str  # a key of FRAMEWORKS, or "custom"
    command: str  # {host} and {port} are filled in at launch
    dir: str = "."  # the app folder, relative to the worktree


@dataclass(frozen=True)
class Framework:
    title: str
    package: str  # the dependency that gives it away
    tool: str  # the program that runs it
    arguments: str


# The tools themselves, not `npm run dev`: the process we record is then the server.
NODE = {
    "next": Framework("Next.js", "next", "next", "dev --hostname {host} --port {port}"),
    # --strictPort makes it fail instead of moving to a port that has no Serve entry.
    "vite": Framework("Vite", "vite", "vite", "--host {host} --port {port} --strictPort"),
    # Takes its address from HOST and PORT, which every server gets.
    "cra": Framework("Create React App", "react-scripts", "react-scripts", "start"),
}
PYTHON = {
    # Without --no-debugger the whole tailnet could run code in Flask's in-browser debugger.
    "flask": Framework(
        "Flask", "flask", "flask", "run --debug --no-debugger --host {host} --port {port}"
    ),
    "fastapi": Framework("FastAPI", "fastapi", "uvicorn", "--reload --host {host} --port {port}"),
}
FRAMEWORKS = NODE | PYTHON

NODE_FOLDERS = ("node_modules/.bin",)
PYTHON_FOLDERS = (".venv/bin", "venv/bin")

NODE_INSTALLS = (
    ("package-lock.json", "npm ci"),
    ("npm-shrinkwrap.json", "npm ci"),
    ("pnpm-lock.yaml", "pnpm install --frozen-lockfile"),
    ("yarn.lock", "yarn install"),
    ("bun.lock", "bun install --frozen-lockfile"),
    ("bun.lockb", "bun install --frozen-lockfile"),
)
PYTHON_INSTALLS = (
    ("uv.lock", "uv sync"),
    # Poetry keeps the environment elsewhere by default, where it isn't found.
    ("poetry.lock", "POETRY_VIRTUALENVS_IN_PROJECT=true poetry install"),
)
# Only when no lockfile is found, however far up it could be.
PYTHON_FALLBACKS = (
    (
        "requirements.txt",
        "python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt",
    ),
    ("pyproject.toml", "python3 -m venv .venv && .venv/bin/python -m pip install -e ."),
)

FLASK_FILES = ("main.py", "app/__init__.py")
FASTAPI_FILES = (
    "main.py",
    "app.py",
    "api.py",
    "app/main.py",
    "app/app.py",
    "app/api.py",
    "app/__init__.py",
)
FASTAPI_APP = re.compile(r"^(\w+)\s*(?::[^=\n]+)?=\s*(?:\w+\.)?FastAPI\(", re.MULTILINE)

HOST_CHECK = "DANGEROUSLY_DISABLE_HOST_CHECK"


def choose(worktree: Path, folder: Path, command: str | None, variables: Mapping[str, str]) -> App:
    """The app in this folder, started with `command` if there is one. Fails if it can't start."""
    app_dir = str(folder.relative_to(worktree))
    app = App("custom", command, app_dir) if command else _detect(worktree, folder, app_dir)
    check(worktree, folder, app, variables)
    return app


def check(worktree: Path, folder: Path, app: App, variables: Mapping[str, str]) -> None:
    """Fail if the app's dependencies are missing, or `proxy` would stop Create React App."""
    package = _package(folder)
    if app.framework == "custom":
        # Python projects are left out: `uv run`, for one, installs what is missing by itself.
        needed = bool(package.get("dependencies") or package.get("devDependencies"))
        if needed and not any(
            (parent / name).exists()
            for parent in _up_to(worktree, folder)
            for name in ("node_modules", ".pnp.cjs")
        ):
            raise _not_installed("The project's dependencies are", worktree, folder, NODE_INSTALLS)
    elif not (folder / shlex.split(app.command)[0]).exists():
        framework = FRAMEWORKS[app.framework]
        if app.framework in NODE and any(
            (parent / ".pnp.cjs").exists() for parent in _up_to(worktree, folder)
        ):
            raise _unclear(
                worktree,
                f"It uses Yarn Plug'n'Play, so {framework.tool} is in no folder and needs a "
                f"command such as `yarn {framework.tool} ...`.",
            )
        installs = NODE_INSTALLS if app.framework in NODE else PYTHON_INSTALLS
        raise _not_installed(f"{framework.tool} is", worktree, folder, installs)
    if (
        "react-scripts" in _node_dependencies(package)
        and package.get("proxy")
        and variables.get(HOST_CHECK) != "true"  # react-scripts accepts nothing else
    ):
        raise PreviewError(
            "package.json sets `proxy`, so Create React App checks hostnames, which keeps it from "
            f"starting on {HOST}. To let it start, turn that check off in "
            f"{worktree / FILE_NAME}:\n"
            f'  env = {{ {HOST_CHECK} = "true" }}'
        )


def uses_next(folder: Path) -> bool:
    return "next" in _node_dependencies(_package(folder))


def _detect(worktree: Path, folder: Path, app_dir: str) -> App:
    node = _node_dependencies(_package(folder))
    python = _python_dependencies(folder)
    found = [key for key, framework in NODE.items() if framework.package in node]
    found += [key for key, framework in PYTHON.items() if framework.package in python]
    if not found:
        titles = [framework.title for framework in FRAMEWORKS.values()]
        raise _unclear(
            worktree, f"{folder} lists neither {', '.join(titles[:-1])} or {titles[-1]}."
        )
    if len(found) > 1:
        titles = [FRAMEWORKS[key].title for key in found]
        raise _unclear(worktree, f"{folder} lists several frameworks: {', '.join(titles)}.")
    [key] = found
    framework = FRAMEWORKS[key]
    places = NODE_FOLDERS if key in NODE else PYTHON_FOLDERS
    parts = [_tool(worktree, folder, places, framework.tool)]
    if key == "flask":
        parts += _flask_app(worktree, folder)
    elif key == "fastapi":
        parts.append(_fastapi_app(worktree, folder))
    return App(key, " ".join([*parts, framework.arguments]), app_dir)


def _unclear(worktree: Path, reason: str) -> PreviewError:
    return PreviewError(
        f"Can't tell how to start this project. {reason}\n"
        "Give the command that starts it, with {port} where the port belongs:\n"
        "  preview start -- <command>\n"
        f"or set `command` in {worktree / FILE_NAME}. If the app is in another folder, set `dir` "
        "there or use `preview start --dir <folder>`."
    )


def _tool(worktree: Path, folder: Path, places: Sequence[str], name: str) -> str:
    """The program's path from the app folder. Workspaces install it further up."""
    for parent in _up_to(worktree, folder):
        for place in places:
            path = parent / place / name
            if path.exists():
                return os.path.relpath(path, folder)
    return f"{places[0]}/{name}"


def _up_to(worktree: Path, folder: Path) -> list[Path]:
    """The folder and those above it, as far as the worktree."""
    return [path for path in (folder, *folder.parents) if path.is_relative_to(worktree)]


def _not_installed(
    what: str, worktree: Path, folder: Path, lockfiles: Sequence[tuple[str, str]]
) -> PreviewError:
    place, command = next(
        (
            (parent, command)
            for installs in (lockfiles, PYTHON_FALLBACKS if lockfiles is PYTHON_INSTALLS else ())
            for parent in _up_to(worktree, folder)
            for name, command in installs
            if (parent / name).exists()
        ),
        (folder, "npm install"),
    )
    hint = " Every FastAPI project needs it among its dependencies."
    return PreviewError(
        f"{what} not installed in {folder}.{hint if what.startswith('uvicorn') else ''}\n"
        "Install the project's dependencies, then start it again:\n"
        f"  cd {shlex.quote(str(place))} && {command}"
    )


def _flask_app(worktree: Path, folder: Path) -> list[str]:
    """The option that names the app, if Flask wouldn't find it by itself."""
    if any((folder / name).exists() for name in ("wsgi.py", "app.py")):
        return []
    found = [name for name in FLASK_FILES if "Flask(" in _source(folder / name)]
    if len(found) != 1:
        raise _unclear(worktree, _where("Flask", found, ("wsgi.py", "app.py", *FLASK_FILES)))
    return ["--app", _module(found[0])]


def _fastapi_app(worktree: Path, folder: Path) -> str:
    """The app as uvicorn wants it, such as main:app."""
    found = []
    for name in FASTAPI_FILES:
        variables = FASTAPI_APP.findall(_source(folder / name))
        # One called `app` is the main one. Others are mounted in it.
        chosen = ["app"] if "app" in variables else variables
        found += [(name, variable) for variable in chosen]
    if len(found) != 1:
        places = [f"{name} ({variable})" for name, variable in found]
        raise _unclear(worktree, _where("FastAPI", places, FASTAPI_FILES))
    [(name, variable)] = found
    return f"{_module(name)}:{variable}"


def _where(title: str, found: Sequence[str], searched: Sequence[str]) -> str:
    if found:
        return f"There are several {title} apps: {', '.join(found)}."
    return f"There is no {title} app in {', '.join(searched)}."


def _module(name: str) -> str:
    return name.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def _source(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""
    except OSError as error:
        raise PreviewError(f"Can't read {path}: {error.strerror}") from error


def _package(folder: Path) -> dict[str, Any]:
    path = folder / "package.json"
    try:
        package = json.loads(_source(path) or "{}")
    except ValueError as error:
        raise PreviewError(f"Can't read {path}: {error}") from error
    return package if isinstance(package, dict) else {}


def _node_dependencies(package: Mapping[str, Any]) -> set[str]:
    groups = (package.get("dependencies"), package.get("devDependencies"))
    return {name for group in groups if isinstance(group, dict) for name in group}


def _python_dependencies(folder: Path) -> set[str]:
    """Names from requirements.txt and pyproject.toml, in lower case."""
    path = folder / "pyproject.toml"
    try:
        project = tomllib.loads(_source(path))
    except ValueError as error:
        raise PreviewError(f"Can't read {path}: {error}") from error
    standard = _table(project, "project").get("dependencies")
    poetry = _table(_table(_table(project, "tool"), "poetry"), "dependencies")
    lines = [
        *_source(folder / "requirements.txt").splitlines(),
        *(standard if isinstance(standard, list) else []),
        *poetry,
    ]
    names = [re.match(r"\s*([\w.-]+)", str(line)) for line in lines]
    return {name[1].lower() for name in names if name}


def _table(values: Mapping[str, Any], name: str) -> dict[str, Any]:
    value = values.get(name)
    return value if isinstance(value, dict) else {}
