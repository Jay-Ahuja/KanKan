# Progress

Rewritten by /callista:handoff and updated by /callista:build. Keep it short.

## Working now

Scaffolded: the registry, `preview list`, `--version`, sample data, the test setup and CI.

## In progress

## Blockers / known bugs

## Next step

Type: `/callista:build milestone 1 of docs/specs/01-preview-cli.md`: start, url, stop and a basic list for one Vite worktree over real Tailscale. First check that an app on 127.0.0.1 and Tailscale Serve can share a port number, and how Vite can accept the Tailscale hostname without editing the app.

## Maintenance

Written by /callista:retro and /callista:architecture-review when they run. Copied unchanged by /callista:handoff.

- `/callista:retro`: not run yet
- `/callista:architecture-review`: not run yet

## Last checked

2026-12-26, from a fresh clone: `make check` (12 unit tests), `make build`, `make e2e` twice (5 tests), `make live` (3 read-only tests), `make seed`, `make run`. All passed with no warnings. CI has not run yet: nothing has been pushed.
