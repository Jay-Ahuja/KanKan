"""Where preview keeps its state."""

import os
from pathlib import Path


def state_dir() -> Path:
    """The state folder. PREVIEW_STATE_DIR replaces it in tests and development."""
    override = os.environ.get("PREVIEW_STATE_DIR")
    if override:
        return Path(override)
    return Path.home() / ".local" / "state" / "preview"
