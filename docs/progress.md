# Progress

Rewritten by /callista:handoff and updated by /callista:build. Keep it short.

## Working now

Milestone 1: in a Git worktree with an installed project, `preview start` prints a private HTTPS URL that keeps working after the terminal closes. `url`, `list` and `stop` work too, with `--json` on start, url and list.

Milestone 2: many agents can use it at once. Starts at the same moment get different ports, two in one worktree share one server, and `max_running` (6 by default) caps what runs. `restart` works, with or without an ID. A start that fails, times out or is interrupted leaves nothing; one whose port another program took moves to another port; a server that other devices could reach directly is refused.

Milestone 3: Next.js, Vite, Create React App, Flask and FastAPI are detected; anything else starts with `preview start -- <command>` or a `preview.toml`, which also sets the app folder, env files, variables and readiness. Missing dependencies give the install command. Next.js projects get the `allowedDevOrigins` line they need. Proven through real URLs with Next.js 16.5.3 (live reload included), Vite, Flask and FastAPI.

Left for later milestones, on purpose: rebooted and orphaned statuses, memory and the current branch in `list`, `logs`, log limits, `cleanup` and its mention in the cap's message (4); the installer (5).

## In progress

## Blockers / known bugs

- Create React App has never run for real, though the spec's Risks section asks for that in milestone 3: the live test for it is still missing. react-scripts 5.0.1 is approved for temporary sample apps now (spec, decision 57). Detection and the `proxy` rule have unit tests only.

## Next step

Run: `/callista:build docs/specs/01-preview-cli.md milestone 3`: only the live test for Create React App is left (spec, decision 57), and what it shows to be wrong. Then update the Create React App assumption in docs/architecture.md.

After that, milestone 4: full statuses, logs and cleanup. Statuses are worked out in `previews.statuses`; the log is opened in `processes.launch`.

## Maintenance

Written by /callista:retro and /callista:architecture-review when they run. Copied unchanged by /callista:handoff.

- `/callista:retro`: not run yet
- `/callista:architecture-review`: not run yet

## Last checked

2026-12-26: `make check` (241 unit tests), `make e2e` (32 tests), `make live` (8 tests). All passed with no warnings. CI has not run yet: nothing has been pushed.
