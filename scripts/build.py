"""Make a runnable copy of the CLI in dist/: the shape the installer will install."""

import shlex
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAIN = "from preview.cli import main\n\nraise SystemExit(main())\n"


def build(target: Path) -> Path:
    """Replace target with a fresh copy and return its launcher."""
    app = target / "app"
    launcher = target / "bin" / "preview"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(
        ROOT / "src" / "preview", app / "preview", ignore=shutil.ignore_patterns("__pycache__")
    )
    (app / "__main__.py").write_text(MAIN)
    launcher.parent.mkdir()
    # The real interpreter, not .venv's. -I keeps Python from importing modules out of the
    # worktree the command is run in, or from PYTHONPATH.
    python = Path(sys.executable).resolve()
    launcher.write_text(
        f'#!/bin/sh\nexec {shlex.quote(str(python))} -I {shlex.quote(str(app))} "$@"\n'
    )
    launcher.chmod(0o755)
    return launcher


if __name__ == "__main__":
    print(build(ROOT / "dist"))
