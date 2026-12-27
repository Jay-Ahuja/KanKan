"""Which command starts a project, and what it still needs first."""

import json
import shlex
from pathlib import Path

import pytest

from preview import frameworks
from preview.errors import PreviewError
from preview.frameworks import App

FASTAPI_APP = "from fastapi import FastAPI\n\napp = FastAPI()\n"
FLASK_APP = "from flask import Flask\n\napp = Flask(__name__)\n"


@pytest.fixture
def top(tmp_path: Path) -> Path:
    """An empty worktree. A plain folder does: nothing here asks Git."""
    folder = tmp_path / "my app"
    folder.mkdir()
    return folder.resolve()


def add(top: Path, *files: str) -> None:
    for name in files:
        (top / name).parent.mkdir(parents=True, exist_ok=True)
        (top / name).touch()


def package(folder: Path, *names: str, **more: object) -> None:
    folder.mkdir(exist_ok=True)
    values = {"dependencies": dict.fromkeys(names, "1")} | more
    (folder / "package.json").write_text(json.dumps(values))


def choose(top: Path, folder: str = ".", command: str | None = None) -> App:
    return frameworks.choose(top, top / folder, command, {})


@pytest.mark.parametrize("group", ["dependencies", "devDependencies"])
@pytest.mark.parametrize(
    ("names", "framework", "tool", "arguments"),
    [
        (["next", "react"], "next", "next", " dev --hostname {host} --port {port}"),
        (["vite", "react"], "vite", "vite", " --host {host} --port {port} --strictPort"),
        # It takes its address from HOST and PORT.
        (["react-scripts", "react"], "cra", "react-scripts", " start"),
    ],
)
def test_node_projects(
    top: Path, group: str, names: list[str], framework: str, tool: str, arguments: str
) -> None:
    (top / "package.json").write_text(json.dumps({group: dict.fromkeys(names, "1")}))
    add(top, f"node_modules/.bin/{tool}")
    assert choose(top) == App(framework, f"node_modules/.bin/{tool}{arguments}", ".")


@pytest.mark.parametrize(
    ("file", "content"),
    [
        ("requirements.txt", "# web\nuvicorn==1\n{name}>=1 # comment\n"),
        ("requirements.txt", "{upper}[extra]\n"),
        ("pyproject.toml", "[project]\ndependencies = ['{name}[extra]>=1']\n"),
        ("pyproject.toml", "[tool.poetry.dependencies]\npython = '^3.11'\n{upper} = '*'\n"),
    ],
)
def test_python_projects(top: Path, file: str, content: str) -> None:
    add(top, ".venv/bin/flask", ".venv/bin/uvicorn")
    (top / file).write_text(content.format(name="flask", upper="Flask"))
    (top / "app.py").write_text(FLASK_APP)
    assert choose(top) == App(
        "flask",
        ".venv/bin/flask run --debug --no-debugger --host {host} --port {port}",
        ".",
    )
    (top / file).write_text(content.format(name="fastapi", upper="FastAPI"))
    (top / "app.py").write_text(FASTAPI_APP)
    assert choose(top) == App(
        "fastapi", ".venv/bin/uvicorn app:app --reload --host {host} --port {port}", "."
    )


@pytest.mark.parametrize(
    ("files", "option"),
    [
        # Flask looks for these two itself, wsgi.py first.
        (["wsgi.py"], ""),
        (["app.py", "main.py"], ""),
        (["main.py"], "--app main "),
        (["app/__init__.py"], "--app app "),
    ],
)
def test_where_a_flask_app_is_found(top: Path, files: list[str], option: str) -> None:
    add(top, *files, "venv/bin/flask")
    for file in files:
        (top / file).write_text(FLASK_APP)
    (top / "requirements.txt").write_text("flask")
    assert choose(top).command == (
        f"venv/bin/flask {option}run --debug --no-debugger --host {{host}} --port {{port}}"
    )


@pytest.mark.parametrize(
    ("file", "content", "target"),
    [
        ("main.py", FASTAPI_APP, "main:app"),
        ("app/main.py", "api: FastAPI = fastapi.FastAPI(\n", "app.main:api"),
        ("api.py", "admin = FastAPI()\napp = FastAPI()\n", "api:app"),
        ("app/__init__.py", FASTAPI_APP, "app:app"),
    ],
)
def test_where_a_fastapi_app_is_found(top: Path, file: str, content: str, target: str) -> None:
    add(top, file, ".venv/bin/uvicorn")
    (top / file).write_text(content)
    (top / "requirements.txt").write_text("fastapi")
    assert choose(top).command.startswith(f".venv/bin/uvicorn {target} --reload ")


@pytest.mark.parametrize("name", ["flask", "fastapi"])
@pytest.mark.parametrize("files", [[], ["main.py", "app/__init__.py"]])
def test_a_python_app_in_no_or_several_places_is_refused(
    top: Path, name: str, files: list[str]
) -> None:
    (top / "requirements.txt").write_text(name)
    add(top, *files, "other.py", ".venv/bin/flask", ".venv/bin/uvicorn")
    for file in [*files, "other.py"]:
        (top / file).write_text(FLASK_APP + FASTAPI_APP)
    with pytest.raises(PreviewError) as failure:
        choose(top)
    message = str(failure.value)
    assert "preview start -- <command>" in message
    assert all(file in message for file in files)
    assert "main.py" in message  # named as a place that was searched, too
    assert "other.py" not in message
    # With exactly one, it starts.
    if files:
        (top / "main.py").unlink()
    else:
        (top / "main.py").write_text(FLASK_APP + FASTAPI_APP)
    assert choose(top).framework == name


def test_a_commented_out_fastapi_app_does_not_count(top: Path) -> None:
    (top / "requirements.txt").write_text("fastapi")
    (top / "main.py").write_text("# app = FastAPI()\ndef make():\n    app = FastAPI()\n")
    with pytest.raises(PreviewError, match="no FastAPI app"):
        choose(top)


def test_several_frameworks_are_ambiguous(top: Path) -> None:
    package(top, "next", "vite")
    (top / "requirements.txt").write_text("flask\n")
    with pytest.raises(PreviewError) as failure:
        choose(top)
    message = str(failure.value)
    assert "Next.js, Vite, Flask" in message
    assert "preview start -- <command>" in message
    assert str(top / "preview.toml") in message


@pytest.mark.parametrize(
    "content", [None, "{}", "[]", '{"dependencies": null}', '{"name": "vite"}']
)
def test_an_unknown_project_fails_with_guidance(top: Path, content: str | None) -> None:
    if content is not None:
        (top / "package.json").write_text(content)
    (top / "requirements.txt").write_text("flask-cors\n-r flask.txt\n# flask\n")
    with pytest.raises(PreviewError) as failure:
        choose(top)
    message = str(failure.value)
    assert "Next.js, Vite, Create React App, Flask or FastAPI" in message
    assert "preview start -- <command>" in message
    assert "command" in message
    assert "dir" in message


@pytest.mark.parametrize("name", ["package.json", "pyproject.toml"])
def test_an_unreadable_project_file_is_reported(top: Path, name: str) -> None:
    (top / name).write_text("{")
    with pytest.raises(PreviewError, match=f"Can't read .*{name}"):
        choose(top)


NODE = [
    ("package-lock.json", "npm ci"),
    ("npm-shrinkwrap.json", "npm ci"),
    ("pnpm-lock.yaml", "pnpm install --frozen-lockfile"),
    ("yarn.lock", "yarn install"),
    ("bun.lock", "bun install --frozen-lockfile"),
    ("bun.lockb", "bun install --frozen-lockfile"),
    (None, "npm install"),
]
PIP = "python3 -m venv .venv && .venv/bin/python -m pip install"


def install_command(top: Path, folder: str = ".", command: str | None = None) -> str:
    with pytest.raises(PreviewError, match="not installed") as failure:
        choose(top, folder, command)
    return str(failure.value).splitlines()[-1].strip()


@pytest.mark.parametrize(("lockfile", "command"), NODE)
@pytest.mark.parametrize("name", ["next", "vite", "react-scripts"])
def test_missing_node_dependencies_give_the_lockfiles_install_command(
    top: Path, name: str, lockfile: str | None, command: str
) -> None:
    package(top, name)
    if lockfile:
        add(top, lockfile)
    assert install_command(top) == f"cd {shlex.quote(str(top))} && {command}"
    add(top, f"node_modules/.bin/{name}")
    choose(top)


@pytest.mark.parametrize(
    ("files", "command"),
    [
        (["uv.lock", "requirements.txt"], "uv sync"),
        (["poetry.lock"], "POETRY_VIRTUALENVS_IN_PROJECT=true poetry install"),
        (["requirements.txt"], f"{PIP} -r requirements.txt"),
        ([], f"{PIP} -e ."),
    ],
)
@pytest.mark.parametrize("name", ["flask", "fastapi"])
def test_missing_python_dependencies_give_the_right_install_command(
    top: Path, name: str, files: list[str], command: str
) -> None:
    (top / "pyproject.toml").write_text(f"[project]\ndependencies = ['{name}']\n")
    (top / "main.py").write_text(FLASK_APP + FASTAPI_APP)
    add(top, *files)
    assert install_command(top) == f"cd {shlex.quote(str(top))} && {command}"
    add(top, ".venv/bin/flask", ".venv/bin/uvicorn")
    choose(top)


def test_an_app_folder_finds_what_a_workspace_installs_at_the_top(top: Path) -> None:
    package(top / "web", "vite")
    add(top, "package-lock.json")
    assert install_command(top, "web") == f"cd {shlex.quote(str(top))} && npm ci"
    add(top, "node_modules/.bin/vite")
    app = choose(top, "web")
    assert app.command.startswith("../node_modules/.bin/vite ")
    assert app.dir == "web"
    # Its own copy, and its own lockfile, come first.
    add(top, "web/node_modules/.bin/vite")
    assert choose(top, "web").command.startswith("node_modules/.bin/vite ")


def test_a_python_workspaces_lockfile_counts_before_the_app_folders_own_files(top: Path) -> None:
    add(top, "uv.lock", "api/main.py")
    (top / "api" / "main.py").write_text(FASTAPI_APP)
    (top / "api" / "requirements.txt").write_text("fastapi")
    assert install_command(top, "api") == f"cd {shlex.quote(str(top))} && uv sync"
    (top / "uv.lock").unlink()
    assert install_command(top, "api").startswith(f"cd {shlex.quote(str(top / 'api'))} && python3")


def test_nothing_above_the_worktree_is_used(top: Path) -> None:
    package(top, "vite")
    add(top.parent, "node_modules/.bin/vite", "pnpm-lock.yaml")
    assert install_command(top).endswith("&& npm install")


def test_a_custom_command_needs_no_known_framework(top: Path) -> None:
    command = "bin/serve --port {port}"
    assert choose(top, command=command) == App("custom", command, ".")
    # In a Node project it needs the dependencies too, wherever they are installed.
    package(top / "web", "left-pad")
    add(top, "yarn.lock")
    assert install_command(top, "web", command) == f"cd {shlex.quote(str(top))} && yarn install"
    (top / "node_modules").mkdir()
    assert choose(top, "web", command) == App("custom", command, "web")


@pytest.mark.parametrize("ready", ["no dependencies", "plug'n'play"])
def test_a_custom_command_in_a_node_project_without_node_modules(top: Path, ready: str) -> None:
    package(top, "left-pad")
    assert install_command(top, command="serve").endswith("npm install")
    if ready == "no dependencies":
        package(top)
    else:
        add(top, ".pnp.cjs")  # Yarn's way of installing without node_modules
    assert choose(top, command="serve").framework == "custom"


def test_yarns_plug_and_play_needs_a_command_not_another_install(top: Path) -> None:
    package(top, "vite")
    add(top, "yarn.lock", ".pnp.cjs")
    with pytest.raises(PreviewError, match=r"(?s)Plug'n'Play.*preview start -- <command>") as no:
        choose(top)
    assert "yarn install" not in str(no.value)


@pytest.mark.parametrize("command", [None, "npm start"])
def test_create_react_app_with_a_proxy_needs_the_users_consent(
    top: Path, command: str | None
) -> None:
    add(top, "node_modules/.bin/react-scripts")
    package(top, "react-scripts")
    choose(top, command=command)
    package(top, "react-scripts", proxy="http://localhost:4000")
    allowed = {"DANGEROUSLY_DISABLE_HOST_CHECK": "true"}
    for variables in ({}, {"DANGEROUSLY_DISABLE_HOST_CHECK": "false"}):
        with pytest.raises(PreviewError) as failure:
            frameworks.choose(top, top, command, variables)
        assert '\n  env = { DANGEROUSLY_DISABLE_HOST_CHECK = "true" }\n' in f"{failure.value}\n", (
            failure.value
        )
        # What react-scripts 5.0.1 really does then: tests/live/test_frameworks.py, 2026-12-26.
        assert "keeps it from starting on 127.0.0.1" in str(failure.value)
    frameworks.choose(top, top, command, allowed)
    # Other projects may set `proxy` for reasons of their own.
    package(top, "left-pad", proxy="http://localhost:4000")
    frameworks.choose(top, top, "npm start", {})


def test_which_projects_use_next(top: Path) -> None:
    assert not frameworks.uses_next(top)
    package(top, "vite")
    assert not frameworks.uses_next(top)
    package(top, "next")
    assert frameworks.uses_next(top)
