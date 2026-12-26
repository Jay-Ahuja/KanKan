"""What kind of project a folder holds, and the command that starts it."""

import json
from dataclasses import dataclass
from pathlib import Path

from preview.errors import PreviewError

VITE = "node_modules/.bin/vite"


@dataclass(frozen=True)
class App:
    framework: str
    command: str  # {host} and {port} are filled in at launch


def detect(folder: Path) -> App:
    """Only Vite so far."""
    path = folder / "package.json"
    try:
        package = json.loads(path.read_text())
    except FileNotFoundError:
        package = {}
    except (OSError, ValueError) as error:
        raise PreviewError(f"Can't read {path}: {error}") from error
    if not _depends_on(package, "vite"):
        raise PreviewError(
            f"No Vite project found: {path} doesn't exist or doesn't list vite. "
            "Only Vite projects are supported so far."
        )
    if not (folder / VITE).exists():
        raise PreviewError(
            f"Vite is not installed in {folder}. Install the project's dependencies first."
        )
    # Vite itself, not `npm run dev`: the process we record is then the server. --strictPort
    # makes it fail instead of moving to a port that has no Serve entry.
    return App("vite", f"{VITE} --host {{host}} --port {{port}} --strictPort")


def _depends_on(package: object, name: str) -> bool:
    if not isinstance(package, dict):
        return False
    groups = (package.get("dependencies"), package.get("devDependencies"))
    return any(isinstance(group, dict) and name in group for group in groups)
