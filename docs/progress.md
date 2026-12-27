# Progress

Rewritten by /callista:handoff and updated by /callista:build. Keep it short.

## Working now

Milestone 1: in a Git worktree with an installed project, `preview start` prints a private HTTPS URL that keeps working after the terminal closes. `url`, `list` and `stop` work too, with `--json` on start, url and list.

Milestone 2: many agents can use it at once. Starts at the same moment get different ports, two in one worktree share one server, and `max_running` (6 by default) caps what runs. `restart` works, with or without an ID. A start that fails, times out or is interrupted leaves nothing; one whose port another program took moves to another port; a server that other devices could reach directly is refused.

Milestone 3: Next.js, Vite, Create React App, Flask and FastAPI are detected; anything else starts with `preview start -- <command>` or a `preview.toml`, which also sets the app folder, env files, variables and readiness. Missing dependencies give the install command. Next.js projects get the `allowedDevOrigins` line they need. Proven through real URLs with Next.js 16.5.3 and Create React App 5.0.1 (live reload included for both), Vite, Flask and FastAPI.

Milestone 4: `list` tells running, starting, stopped (also by a reboot), crashed and orphaned apart, and shows the current branch and memory. `logs` shows the last lines, follows with `-f` across restarts, and masks env file values. Each preview keeps its current and previous log, and `start` and `cleanup` trim those over 20 MB. `cleanup` removes orphaned previews, leftovers and logs of no preview; `--dry-run` only says what it would do. A real reboot wasn't tried: tests use records from before the last one.

Milestone 5: `sh install.sh` installs or upgrades the command for this account and adds a section on `preview` to `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md`; `--uninstall` reverses that and refuses while previews run. Tested in temporary home folders only. Two worktrees of one repository run at once through real URLs, and stopping one leaves the other running: proven with a Vite sample and with a temporary clone of daydreamer.

## In progress

## Blockers / known bugs

- `install.sh` isn't executable, so the spec's `./install.sh` doesn't work yet; `sh install.sh` does. The unattended session wasn't allowed to run `chmod`. Fix: `chmod +x install.sh`, then commit it.

## Next step

Run: `chmod +x install.sh`, and commit it. Then, by hand, because no agent can do it:

1. Merge this branch, and run `./install.sh`.
2. Ask Codex to run `preview list`, and check that it asks to run it outside its sandbox (spec decision 30).
3. Open one preview's URL on the iPhone and one on the MacBook.

After that, all milestones of the spec are done: `/callista:retro` hasn't run yet.

## Maintenance

Written by /callista:retro and /callista:architecture-review when they run. Copied unchanged by /callista:handoff.

- `/callista:retro`: not run yet
- `/callista:architecture-review`: not run yet

## Last checked

2026-12-26: `make check` (319 unit tests), `make e2e` (39 tests), `make live` (12 tests), run one after the other. All passed with no warnings. CI has not run yet: nothing has been pushed.
