"""preview.toml and env files."""

import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest

from preview import settings
from preview.errors import PreviewError
from preview.settings import Settings


@pytest.fixture
def main(tmp_path: Path) -> Path:
    folder = tmp_path / "shop"
    folder.mkdir()
    return folder.resolve()


@pytest.fixture
def top(tmp_path: Path, main: Path) -> Path:
    """The worktree. Plain folders do: nothing here asks Git."""
    folder = tmp_path / "cart"
    folder.mkdir()
    return folder.resolve()


def test_without_a_file_the_defaults_apply(top: Path) -> None:
    assert settings.load(top) == Settings(None, ".", (), {}, "/", 60.0)
    (top / "preview.toml").write_text("")
    assert settings.load(top) == Settings()


def test_every_setting_is_read(top: Path) -> None:
    (top / "preview.toml").write_text(
        """
        command = "npm run dev -- --port {port}"
        dir = "web"
        env_files = [".env", "web/.env.local"]
        ready_path = "/health?full=1"
        ready_timeout = 90
        [env]
        LOG_LEVEL = "debug"
        """
    )
    assert settings.load(top) == Settings(
        command="npm run dev -- --port {port}",
        dir="web",
        env_files=(".env", "web/.env.local"),
        env={"LOG_LEVEL": "debug"},
        ready_path="/health?full=1",
        ready_timeout=90,
    )


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("comand = 'x'", "unknown setting: comand"),
        ("command = ''", "command must be"),
        ("command = '  '", "command must be"),
        ("command = \"'' x\"", "command must be"),
        ("command = ['npm']", "command must be"),
        ("command = 'npm \"run'", "command must be"),
        ('command = "a\\u0000b"', "command must be"),
        ("dir = 1", "dir must be"),
        ("dir = ''", "dir must be"),
        ("env_files = '.env'", "env_files must be"),
        ("env_files = [1]", "env_files must be"),
        ("env = 'A=1'", "env must be"),
        ("env = { A = 1 }", "env must be"),
        ("env = { 'A=B' = '1' }", "env must be"),
        ('env = { A = "\\u0000" }', "env must be"),
        ("ready_path = 'health'", "ready_path must"),
        ("ready_path = '/a b'", "ready_path must"),
        ("ready_timeout = 0", "ready_timeout must be"),
        ("ready_timeout = '60'", "ready_timeout must be"),
        ("ready_timeout = true", "ready_timeout must be"),
        ("ready_timeout = nan", "ready_timeout must be"),
        ("ready_timeout = 3601", "ready_timeout must be"),
        ("command =", "Can't read"),
    ],
)
def test_a_wrong_setting_is_refused_by_name(top: Path, content: str, problem: str) -> None:
    (top / "preview.toml").write_text(content)
    with pytest.raises(PreviewError) as failure:
        settings.load(top)
    assert problem in str(failure.value)
    assert str(top / "preview.toml") in str(failure.value)


def test_the_app_folder_must_be_a_folder_inside_the_worktree(top: Path, main: Path) -> None:
    (top / "web").mkdir()
    (top / "file").touch()
    (top / "way-out").symlink_to(main)
    assert settings.app_folder(top, ".") == top
    assert settings.app_folder(top, "web") == top / "web"
    assert settings.app_folder(top, "web/..") == top
    for outside in ("..", "../shop", str(main), "way-out"):
        with pytest.raises(PreviewError, match="outside the repository"):
            settings.app_folder(top, outside)
    for missing in ("nothing", "file"):
        with pytest.raises(PreviewError, match=f"no folder {missing}"):
            settings.app_folder(top, missing)


def test_env_files_fall_back_to_the_main_checkout_one_by_one(top: Path, main: Path) -> None:
    (main / ".env").write_text("A=main\nB=main\nC=main\nD=main\n")
    (main / ".env.local").write_text("A=main local\nB=main local\nC=main local\n")
    (top / ".env").write_text("A=worktree\nB=worktree\n")
    chosen = Settings(env_files=(".env", ".env.local"), env={"A": "settings"})
    found = settings.environment(top, main, chosen)
    # Highest first: env, the worktree's files, the main checkout's files. The main checkout's
    # .env isn't read at all, because the worktree has its own.
    assert found.variables == {"A": "settings", "B": "worktree", "C": "main local"}
    assert found.secrets == {"worktree", "main local"}
    # Nothing is loaded unless the settings name it.
    assert settings.environment(top, main, Settings()).variables == {}


def test_of_two_files_in_one_place_the_later_one_wins(top: Path, main: Path) -> None:
    (top / "one").write_text("A=1\n")
    (top / "two").write_text("A=2\n")
    assert settings.environment(top, main, Settings(env_files=("one", "two"))).variables["A"] == "2"
    assert settings.environment(top, main, Settings(env_files=("two", "one"))).variables["A"] == "1"


def test_an_env_file_missing_in_both_places_is_named(top: Path, main: Path) -> None:
    with pytest.raises(PreviewError) as failure:
        settings.environment(top, main, Settings(env_files=("config/.env",)))
    assert "config/.env" in str(failure.value)
    assert str(top) in str(failure.value)
    assert str(main) in str(failure.value)


def test_env_files_outside_the_repository_are_refused(
    top: Path, main: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.write_text("A=1\n")
    (top / "link-out").symlink_to(outside)
    (main / "main-link-out").symlink_to(outside)
    (main / ".env").write_text("A=1\n")
    (top / ".env").symlink_to(main / ".env")
    # A link from the worktree to the main checkout stays inside the repository.
    linked = settings.environment(top, main, Settings(env_files=(".env",)))
    assert linked.variables == {"A": "1"}
    for name in ("../outside", str(outside), "link-out", "main-link-out", "../shop/.env"):
        with pytest.raises(PreviewError, match="outside the repository"):
            settings.environment(top, main, Settings(env_files=(name,)))


def test_env_file_syntax(top: Path, main: Path) -> None:
    (top / ".env").write_text(
        "\ufeff# comment\n"
        "\n"
        "PLAIN=one two  # comment\n"
        "  export EXPORTED = yes\r\n"
        "EMPTY=\n"
        "HASH=a#b\n"
        "SINGLE='a # \\n $B' # comment\n"
        'DOUBLE="line\\nnext \\"quoted\\" \\\\ \\$"\n'
        'KEY="-----BEGIN-----\nabc\n-----END-----"\n'
        'JSON={"a": "b"}\n'
        "EQUALS=a=b\n"
        "LITERAL=${PLAIN}\n"
        "LAST=end",
        encoding="utf-8",
    )
    assert settings.environment(top, main, Settings(env_files=(".env",))).variables == {
        "PLAIN": "one two",
        "EXPORTED": "yes",
        "EMPTY": "",
        "HASH": "a#b",
        "SINGLE": "a # \\n $B",
        "DOUBLE": 'line\nnext "quoted" \\ $',
        "KEY": "-----BEGIN-----\nabc\n-----END-----",
        "JSON": '{"a": "b"}',
        "EQUALS": "a=b",
        "LITERAL": "${PLAIN}",
        "LAST": "end",
    }


@pytest.mark.parametrize(
    "line",
    [
        "hunter2",
        "PASSWORD='hunter2",
        "PASSWORD= 'hunter2",
        'A="hunter2" hunter2',
        'A= "hunter2" hunter2',
        "1A=hunter2",
        "A=hunter2\0",
    ],
)
def test_a_line_that_cannot_be_read_is_named_without_its_contents(
    top: Path, main: Path, line: str
) -> None:
    (top / ".env").write_text(f'FINE="1\n2"\n# comment\n{line}\n')
    with pytest.raises(PreviewError) as failure:
        settings.environment(top, main, Settings(env_files=(".env",)))
    assert f"Can't read line 4 of {top / '.env'}" in str(failure.value)
    assert "hunter2" not in str(failure.value)


def test_an_env_file_that_is_no_text_or_no_file_is_reported(top: Path, main: Path) -> None:
    (top / "binary").write_bytes(b"A=\xff")
    (top / "folder").mkdir()
    for name in ("binary", "folder"):
        with pytest.raises(PreviewError, match=f"Can't read .*{name}") as failure:
            settings.environment(top, main, Settings(env_files=(name,)))
        assert "0xff" not in str(failure.value)


def test_values_are_masked_in_text() -> None:
    secrets = frozenset({"", " ", "7", "hunter2-long", "hunter2-long-er", "*"})
    text = "db_7 x=hunter2-long-er! urlhunter2-longend * end"
    assert settings.mask(text, secrets) == "db_*** x=***! url***end *** end"
    assert settings.mask(text, frozenset()) == text
    assert settings.mask(text, {""}) == text
    # Overlapping ones leave nothing of either, and neither does one printed without its spaces.
    assert settings.mask("-abcdefghij- xx", {"abc", "cdefghij", "x"}) == "-***- ***"
    assert settings.mask("[trimmed]", {" trimmed "}) == "[***]"


@pytest.mark.parametrize("write", [str, repr, json.dumps, lambda key: key.splitlines()[1]])
def test_a_value_of_several_lines_is_masked_however_it_is_printed(
    write: Callable[[str], str],
) -> None:
    key = "-----BEGIN KEY-----\nabc\"d\\e'fü\n-----END KEY-----\n"
    printed = f"start {write(key)} end"
    masked = settings.mask(printed, {key})
    # repr and JSON put quotes around it, which are not part of the value.
    assert re.fullmatch(r"start [\"']?\*\*\*[\"']? end", masked)


def test_values_are_not_part_of_the_objects_text(top: Path, main: Path) -> None:
    (top / ".env").write_text("A=hunter2\n")
    found = settings.environment(top, main, Settings(env_files=(".env",)))
    assert found.variables == {"A": "hunter2"}
    assert "hunter2" not in repr(found)
