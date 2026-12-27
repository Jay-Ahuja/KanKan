"""The installer, always in a temporary home folder: never this account's own."""

import subprocess
from pathlib import Path

import pytest

import build
import install
from preview.errors import PreviewError
from preview.registry import open_registry
from seed import add_preview

AGENT_FILES = (".claude/CLAUDE.md", ".codex/AGENTS.md")
START, END = "<!-- preview:start -->", "<!-- preview:end -->"


@pytest.fixture
def home(tmp_path: Path) -> Path:
    folder = tmp_path / "my home"  # the space has to survive the launcher
    folder.mkdir()
    return folder


def files(home: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(home)): path.read_bytes()
        for path in sorted(home.rglob("*"))
        if path.is_file()
    }


def write(path: Path, content: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def names(folder: Path) -> list[str]:
    return [path.name for path in folder.iterdir()]


def test_install_makes_a_command_that_works_without_the_checkout(home: Path) -> None:
    install.install(home)
    launcher = home / ".local/bin/preview"
    result = subprocess.run([launcher, "--version"], capture_output=True, text=True, cwd=home)
    assert (result.returncode, result.stdout[:8]) == (0, "preview "), result.stderr
    assert str(home / ".local/share/preview/app") in launcher.read_text()
    assert str(build.ROOT) not in launcher.read_text()
    assert not [path for path in home.rglob("*") if path.is_symlink()]
    # Nothing of the staging is left.
    assert names(home / ".local/share") == ["preview"]
    assert names(home / ".local/share/preview") == ["app"]
    assert names(home / ".local/bin") == ["preview"]


@pytest.mark.parametrize("name", AGENT_FILES)
@pytest.mark.parametrize(
    "text", [b"", b"# Mine\n\nBe kind.\n", b"no newline at the end", b"caf\xe9, not UTF-8\r\n"]
)
def test_other_text_stays_byte_for_byte(home: Path, name: str, text: bytes) -> None:
    path = write(home / name, text)
    path.chmod(0o600)
    install.install(home)
    installed = path.read_bytes()
    assert installed.startswith(text)
    assert installed.count(START.encode()) == installed.count(END.encode()) == 1
    assert b"preview start" in installed
    assert path.stat().st_mode & 0o777 == 0o600
    backup = path.with_name(f"{path.name}.before-preview")
    assert backup.read_bytes() == text
    assert backup.stat().st_mode & 0o777 == 0o600
    install.uninstall(home)
    assert path.read_bytes() == text


def test_installing_again_replaces_the_copy_and_only_the_section(home: Path) -> None:
    path = write(home / AGENT_FILES[0], b"Before.\n")
    install.install(home)
    first = files(home)
    install.install(home)
    assert files(home) == first

    # An older version: another copy, another launcher, another section, and text added since.
    stale = write(home / ".local/share/preview/app/preview/removed.py", b"")
    launcher = home / ".local/bin/preview"
    launcher.write_text(launcher.read_text() + "# older\n")
    path.write_bytes(f"Edited.\n\n{START}\nold section\n{END}\nAfter.\n".encode())
    install.install(home)
    assert not stale.exists()
    assert "# older" not in launcher.read_text()
    text = path.read_text()
    assert text.startswith(f"Edited.\n\n{START}\n")
    assert text.endswith(f"{END}\nAfter.\n")
    assert "old section" not in text
    assert "preview start" in text


def test_the_backup_is_of_the_file_before_the_first_change(home: Path) -> None:
    path = write(home / AGENT_FILES[0], b"Before.\n")
    install.install(home)
    install.uninstall(home)
    path.write_bytes(b"Later.\n")
    install.install(home)
    assert path.with_name("CLAUDE.md.before-preview").read_bytes() == b"Before.\n"


def test_a_file_the_installer_made_gets_no_backup(home: Path) -> None:
    path = home / AGENT_FILES[0]
    install.install(home)
    path.write_text(path.read_text().replace("preview start", "an older text"))
    install.install(home)
    assert names(path.parent) == ["CLAUDE.md"]


def test_uninstall_removes_everything_but_backups_and_state(home: Path) -> None:
    write(home / AGENT_FILES[0], b"Mine.\n")
    install.install(home)
    with open_registry(home / ".local/state/preview") as registry:
        add_preview(registry)  # stopped, so nothing is in the way
    lines = install.uninstall(home)
    assert str(home / ".local/state/preview") in "\n".join(lines)
    left = files(home)
    assert left.keys() == {
        ".claude/CLAUDE.md",
        ".claude/CLAUDE.md.before-preview",
        ".local/state/preview/registry.sqlite3",
    }
    assert left[".claude/CLAUDE.md"] == b"Mine.\n"
    assert not (home / ".local/share/preview").exists()
    assert install.uninstall(home)[0] == "preview is not installed."
    assert files(home) == left  # also a file that has no section


def test_uninstall_without_a_registry_creates_none(home: Path) -> None:
    install.install(home)
    assert "registry" not in "\n".join(install.uninstall(home))
    assert files(home) == {}
    assert not (home / ".local/state").exists()


def test_uninstall_never_joins_lines_that_the_section_kept_apart(home: Path) -> None:
    path = write(home / AGENT_FILES[0], b"no newline")
    install.install(home)
    path.write_bytes(path.read_bytes() + b"added later\n")
    install.uninstall(home)
    assert path.read_bytes() == b"no newline\nadded later\n"


@pytest.mark.parametrize("state", ["running", "starting"])
def test_uninstall_refuses_while_a_preview_is_not_stopped(
    home: Path, state: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    install.install(home)
    # The development registry is not the one that counts.
    monkeypatch.setenv("PREVIEW_STATE_DIR", str(tmp_path / "development"))
    with open_registry(home / ".local/state/preview") as registry:
        add_preview(registry)
        add_preview(registry, id="cart-3f2a", worktree="/sample/cart", port=3101, state=state)
    before = files(home)
    with pytest.raises(PreviewError, match="preview stop cart-3f2a") as refusal:
        install.uninstall(home)
    assert "shop-main-1a2b" not in str(refusal.value)
    assert files(home) == before


@pytest.mark.parametrize(
    "text",
    [
        f"{START}\nno end\n",
        f"{END}\nno start\n",
        f"{END}\n{START}\n",
        f"{START}\n{END}\n{START}\n{END}\n",
    ],
)
def test_damaged_markers_change_nothing(home: Path, text: str) -> None:
    install.install(home)
    # The second file, so that the first would already have been changed.
    write(home / AGENT_FILES[1], text.encode())
    launcher = home / ".local/bin/preview"
    launcher.write_text(launcher.read_text() + "# older\n")
    before = files(home)
    for action in (install.install, install.uninstall):
        with pytest.raises(PreviewError, match=r"AGENTS\.md"):
            action(home)
        assert files(home) == before


def test_text_added_while_the_installer_runs_is_kept(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write(home / AGENT_FILES[0], b"Mine.\n")
    made = home / AGENT_FILES[1]  # by the installer, so it would be deleted again

    def first_edit(step: str, texts: dict[Path, bytes]) -> None:
        """Let someone else add these texts right before this step, which follows the checks."""
        original = getattr(install, step)

        def edited(argument: Path) -> object:
            for file, text in texts.items():
                file.write_bytes(file.read_bytes() + text)
            return original(argument)

        monkeypatch.setattr(install, step, edited)

    first_edit("build", {path: b"During install.\n"})
    install.install(home)
    assert path.read_text().startswith(f"Mine.\nDuring install.\n\n{START}\n")
    first_edit("_require_all_stopped", {path: b"During uninstall.\n", made: b"New.\n"})
    install.uninstall(home)
    assert path.read_bytes() == b"Mine.\nDuring install.\nDuring uninstall.\n"
    assert made.read_bytes() == b"New.\n"


def test_a_linked_copy_folder_is_left_alone(home: Path) -> None:
    install.install(home)
    copy = home / ".local/share/preview"
    copy.rename(home / "elsewhere")
    copy.symlink_to(home / "elsewhere")
    for action in (install.install, install.uninstall):
        with pytest.raises(PreviewError, match="not made by this installer"):
            action(home)
    assert copy.is_symlink()
    assert (home / "elsewhere/app/preview/cli.py").is_file()


@pytest.mark.parametrize("name", [".local/bin/preview", ".local/share/preview/notes.txt"])
def test_someone_elses_files_in_the_same_place_are_left_alone(home: Path, name: str) -> None:
    write(home / name, b"\xff not ours")
    before = files(home)
    for action in (install.install, install.uninstall):
        with pytest.raises(PreviewError, match="not made by this installer"):
            action(home)
        assert files(home) == before


def test_a_broken_link_in_the_launchers_place_is_left_alone(home: Path) -> None:
    link = home / ".local/bin/preview"
    link.parent.mkdir(parents=True)
    link.symlink_to("/missing/preview")
    with pytest.raises(PreviewError, match="not made by this installer"):
        install.install(home)
    assert link.is_symlink()


def test_a_linked_agent_file_stays_a_link(home: Path) -> None:
    shared = write(home / "dotfiles/agents.md", b"Shared.\n")
    for name in AGENT_FILES:
        (home / name).parent.mkdir()
        (home / name).symlink_to(shared)
    install.install(home)
    assert all((home / name).is_symlink() for name in AGENT_FILES)
    assert shared.read_text().count(START) == 1
    install.uninstall(home)
    assert all((home / name).is_symlink() for name in AGENT_FILES)
    assert shared.read_bytes() == b"Shared.\n"


def test_install_goes_on_after_one_that_was_cut_off(home: Path) -> None:
    install.install(home)
    for name in (".preview-new", ".preview-old"):
        write(home / ".local/share" / name / "app/half.py", b"")
    install.install(home)
    assert names(home / ".local/share") == ["preview"]
    assert not list(home.rglob("half.py"))


def test_uninstall_also_removes_what_a_cut_off_install_left(home: Path) -> None:
    install.install(home)
    for name in (".preview-new", ".preview-old"):
        write(home / ".local/share" / name / "app/half.py", b"")
    install.uninstall(home)
    assert names(home / ".local/share") == []


def test_a_failed_write_leaves_the_old_file_and_nothing_else(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write(home / AGENT_FILES[0], b"Mine.\n")

    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        install._write(path, b"other", 0o644)
    assert files(home) == {AGENT_FILES[0]: b"Mine.\n"}


def test_a_write_that_is_cut_off_at_its_end_stays_an_interruption(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = home / "file"
    replace = Path.replace

    def replace_and_stop(source: Path, target: Path) -> None:
        replace(source, target)
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "replace", replace_and_stop)
    with pytest.raises(KeyboardInterrupt):
        install._write(path, b"whole", 0o644)
    assert files(home) == {"file": b"whole"}


def test_install_says_when_its_folder_is_not_on_the_path(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "is not on your PATH" in "\n".join(install.install(home))
    monkeypatch.setenv("PATH", f"/usr/bin:{home / '.local/bin'}")
    assert "is not on your PATH" not in "\n".join(install.install(home))


def test_failures_are_messages(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(home))
    launcher = write(home / ".local/bin/preview", b"mine")
    assert install.main([]) == 1
    assert capsys.readouterr().err.startswith("install: ")
    launcher.unlink()
    (home / AGENT_FILES[0]).mkdir(parents=True)  # a folder where the file should be
    assert install.main([]) == 1
    error = capsys.readouterr().err
    assert error.startswith("install: ")
    assert "CLAUDE.md" in error
    assert not (home / ".local/share").exists()

    def cut_off(_: Path) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(install, "install", cut_off)
    assert install.main([]) == 130
    assert "Run it again" in capsys.readouterr().err


def test_the_section_tells_agents_what_they_need() -> None:
    text = install.INSTRUCTIONS.read_text()
    for needed in (
        *("preview start", "preview stop", "preview logs", "preview restart", "{port}"),
        # Without a host, Vite and Next.js listen where `start` refuses them. A restart keeps the
        # command and folder of the first start.
        *("--host {host} --port {port}", "--hostname {host}", "`command` or `dir`"),
        *("outside the sandbox", "Codex", "tailscale serve", "Funnel"),
    ):
        assert needed in text
    # Otherwise the installer would take its own section for a damaged one.
    assert "<!-- preview:" not in text
