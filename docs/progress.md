# Progress

Rewritten by /callista:handoff and updated by /callista:build. Keep it short.

## Working now

Milestone 1: in a Git worktree with an installed project, `preview start` prints a private HTTPS URL that keeps working after the terminal closes. `url`, `list` and `stop` work too, with `--json` on start, url and list.

Milestone 2: many agents can use it at once. Starts at the same moment get different ports, two in one worktree share one server, and `max_running` (6 by default) caps what runs. `restart` works, with or without an ID. A start that fails, times out or is interrupted leaves nothing; one whose port another program took moves to another port; a server that other devices could reach directly is refused.

Milestone 3: Next.js, Vite, Create React App, Flask and FastAPI are detected; anything else starts with `preview start -- <command>` or a `preview.toml`, which also sets the app folder, env files, variables and readiness. Missing dependencies give the install command. Next.js projects get the `allowedDevOrigins` line they need. Proven through real URLs with Next.js 16.5.3 and Create React App 5.0.1 (live reload included for both), Vite, Flask and FastAPI.

Milestone 4: `list` tells running, starting, stopped (also by a reboot), crashed and orphaned apart, and shows the current branch and memory. `logs` shows the last lines, follows with `-f` across restarts, and masks env file values. Each preview keeps its current and previous log, and `start` and `cleanup` trim those over 20 MB. `cleanup` removes orphaned previews, leftovers and logs of no preview; `--dry-run` only says what it would do. A real reboot wasn't tried: tests use records from before the last one.

Left for milestone 5: the installer, agent instructions and the final two-worktree check.

## In progress

## Blockers / known bugs

None known.

## Next step

Run: `/callista:build docs/specs/01-preview-cli.md milestone 5`: installer, README, agent instructions and the final check with two worktrees. `scripts/build.py` already makes the folder that the installer copies.

## Maintenance

Written by /callista:retro and /callista:architecture-review when they run. Copied unchanged by /callista:handoff.

- `/callista:retro`: not run yet
- `/callista:architecture-review`: not run yet

## Last checked

2026-12-26: `make check` (285 unit tests), `make e2e` (37 tests), `make live` (10 tests). All passed with no warnings. CI has not run yet: nothing has been pushed.
