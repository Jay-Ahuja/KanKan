# Progress

Rewritten by /callista:handoff and updated by /callista:build. Keep it short.

## Working now

Milestone 1: in a Git worktree with an installed Vite project, `preview start` prints a private HTTPS URL that keeps working after the terminal closes. `url`, `list` and `stop` work too, with `--json` on start, url and list. Proven with real Vite and real Tailscale.

Left for later milestones, on purpose: locking, the cap, `restart`, and the check of who listens on the port (2); other frameworks and settings (3); rebooted and orphaned statuses, memory and the current branch in `list`, `logs`, log limits and `cleanup` (4).

## In progress

## Blockers / known bugs

## Next step

Run: `/callista:build docs/specs/01-preview-cli.md milestone 2`: many agents at once (locking, duplicates, cap, restart, undo on failure, loopback check). The basic undo already exists in `previews.py`; two Assumptions in docs/architecture.md end here.

## Maintenance

Written by /callista:retro and /callista:architecture-review when they run. Copied unchanged by /callista:handoff.

- `/callista:retro`: not run yet
- `/callista:architecture-review`: not run yet

## Last checked

2026-12-26: `make check` (61 unit tests), `make e2e` (17 tests), `make live` (5 tests). All passed with no warnings. CI has not run yet: nothing has been pushed.
