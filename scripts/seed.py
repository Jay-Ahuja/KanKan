"""Fill a registry with sample previews. Tests use add_preview for their own records."""

import argparse
import dataclasses
import sys
from pathlib import Path
from typing import Any

from preview.errors import PreviewError
from preview.registry import Preview, Registry, open_registry

DEFAULT = Preview(
    id="shop-main-1a2b",
    worktree="/sample/projects/shop",
    repository_path="/sample/projects/shop",
    repository_name="shop",
    branch="main",
    app_dir=".",
    framework="vite",
    command="npm run dev",
    port=3100,
    pid=None,
    process_group=None,
    process_started=None,
    state="stopped",
    created_at="2026-01-01T09:00:00+00:00",
    started_at=None,
)


def add_preview(registry: Registry, **changes: Any) -> Preview:
    """Add one preview: the default one, with these fields changed."""
    preview = dataclasses.replace(DEFAULT, **changes)
    registry.add(preview)
    return preview


def seed(state_dir: Path) -> int:
    """Add the sample previews. A running one would need a real process, so all are stopped.

    `list` shows them as orphaned, because their worktrees don't exist.
    """
    with open_registry(state_dir) as registry:
        if registry.all():
            raise PreviewError(f"{state_dir} already has previews. Seed a new folder instead.")
        add_preview(registry)
        add_preview(
            registry,
            id="shop-new-checkout-3c4d",
            worktree="/sample/worktrees/shop/new-checkout",
            branch="feature/new-checkout",
            port=3101,
        )
        add_preview(
            registry,
            id="reports-api-main-5e6f",
            worktree="/sample/projects/reports-api",
            repository_path="/sample/projects/reports-api",
            repository_name="reports-api",
            framework="fastapi",
            command="uvicorn main:app --reload",
            port=3102,
        )
        return len(registry.all())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state_dir", type=Path)
    state_dir: Path = parser.parse_args().state_dir
    try:
        count = seed(state_dir)
    except PreviewError as error:
        print(f"seed: {error}", file=sys.stderr)
        return 1
    print(f"Added {count} previews to {state_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
