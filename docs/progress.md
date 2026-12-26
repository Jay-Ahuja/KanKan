# Progress

Rewritten by /callista:handoff and updated by /callista:build. Keep it short.

## Working now

Milestone 1: in a Git worktree with an installed Vite project, `preview start` prints a private HTTPS URL that keeps working after the terminal closes. `url`, `list` and `stop` work too, with `--json` on start, url and list. Proven with real Vite and real Tailscale.

Milestone 2: many agents can use it at once. Starts at the same moment get different ports, two in one worktree share one server, and `max_running` (6 by default) caps what runs. `restart` works, with or without an ID. A start that fails, times out or is interrupted leaves nothing; one whose port another program took moves to another port; a server that other devices could reach directly is refused.

Left for later milestones, on purpose: other frameworks and settings (3); rebooted and orphaned statuses, memory and the current branch in `list`, `logs`, log limits, `cleanup` and its mention in the cap's message (4).

`make e2e` takes about 80 seconds: one test waits out the real 60-second limit. Milestone 3's `ready_timeout` can shorten it.

## In progress

## Blockers / known bugs

## Next step

Run: `/callista:build docs/specs/01-preview-cli.md milestone 3`: all frameworks, custom commands, `preview.toml`, env files and the Next.js warning. Detection is in `frameworks.py`; `previews.py` fills `{host}` and `{port}` into the command and sets the environment.

## Maintenance

Written by /callista:retro and /callista:architecture-review when they run. Copied unchanged by /callista:handoff.

- `/callista:retro`: not run yet
- `/callista:architecture-review`: not run yet

## Last checked

2026-12-26: `make check` (107 unit tests), `make e2e` (28 tests), `make live` (5 tests). All passed with no warnings. CI has not run yet: nothing has been pushed.
