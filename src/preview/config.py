"""This Mac's settings, in ~/.config/preview/config.toml. The file is optional."""

import tomllib
from pathlib import Path

from preview.errors import PreviewError

MAX_RUNNING = 6


def path() -> Path:
    return Path.home() / ".config" / "preview" / "config.toml"


def max_running() -> int:
    """The cap: the most previews allowed to run at once."""
    try:
        settings = tomllib.loads(path().read_text())
    except FileNotFoundError:
        settings = {}
    except (OSError, ValueError) as error:
        raise PreviewError(f"Can't read {path()}: {error}") from error
    value = settings.get("max_running", MAX_RUNNING)
    if type(value) is not int or value < 1:  # true counts as an int, but means nothing here
        raise PreviewError(f"{path()}: max_running must be a whole number of at least 1.")
    return value
