"""Where preview keeps its state."""

import os
from pathlib import Path


def state_dir() -> Path:
    """The state folder. PREVIEW_STATE_DIR replaces it in tests and development."""
    override = os.environ.get("PREVIEW_STATE_DIR")
    if override:
        return Path(override)
    return default_state_dir(Path.home())


def default_state_dir(home: Path) -> Path:
    """Where the installed command keeps its state in this home folder."""
    return home / ".local" / "state" / "preview"
