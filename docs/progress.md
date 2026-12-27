# Progress

Rewritten by /callista:handoff and updated by /callista:build. Keep it short.

## Working now

Milestone 1: in a Git worktree with an installed project, `preview start` prints a private HTTPS URL that keeps working after the terminal closes. `url`, `list` and `stop` work too, with `--json` on start, url and list.

Milestone 2: many agents can use it at once. Starts at the same moment get different ports, two in one worktree share one server, and `max_running` (6 by default) caps what runs. `restart` works, with or without an ID. A start that fails, times out or is interrupted leaves nothing; one whose port another program took moves to another port; a server that other devices could reach directly is refused.

Milestone 3: Next.js, Vite, Create React App, Flask and FastAPI are detected; anything else starts with `preview start -- <command>` or a `preview.toml`, which also sets the app folder, env files, variables and readiness. Missing dependencies give the install command. Next.js projects get the `allowedDevOrigins` line they need. Proven through real URLs with Next.js 16.5.3 and Create React App 5.0.1 (live reload included for both), Vite, Flask and FastAPI.

Milestone 4: `list` tells running, starting, stopped (also by a reboot), crashed and orphaned apart, and shows the current branch and memory. `logs` shows the last lines, follows with `-f` across restarts, and masks env file values. Each preview keeps its current and previous log, and `start` and `cleanup` trim those over 20 MB. `cleanup` removes orphaned previews, leftovers and logs of no preview; `--dry-run` only says what it would do. A real reboot wasn't tried: tests use records from before the last one.

Milestone 5: `./install.sh` installs or upgrades the command for this account and adds a section on `preview` to `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md`; `--uninstall` reverses that and refuses while previews run. Tested in temporary home folders only. Two worktrees of one repository run at once through real URLs, and stopping one leaves the other running: proven with a Vite sample and with a temporary clone of daydreamer.

Review of the whole branch: a new worktree at a deleted one's path no longer gets the old server, and `url` suggests `preview restart` for a stopped or crashed preview, which keeps its command. Four nits were left: at the cap, `cleanup` isn't suggested for a start that was cut off, and Git runs inside a registry transaction; `cleanup` prints no report when TERM or HUP ends it; `stop` says "had already ended" of a start that was cut off.

## In progress

## Blockers / known bugs

- A test that can fail by chance, seen once on 2026-12-26: `test_a_server_that_could_not_be_recorded_is_ended_with_its_children[True]` waits until `server.pid` exists, not until it has its content, so it can read an empty file. The app isn't wrong. Waiting for the content fixes it.

## Next step

All milestones of the spec are built. What is left is by hand, because no agent can do it:

1. Merge this branch, and run `./install.sh`.
2. Ask Codex to run `preview list`, and check that it asks to run it outside its sandbox (spec decision 30).
3. Open one preview's URL on the iPhone and one on the MacBook.

After that, run: `/callista:retro`. It hasn't run yet.

## Maintenance

Written by /callista:retro and /callista:architecture-review when they run. Copied unchanged by /callista:handoff.

- `/callista:retro`: not run yet
- `/callista:architecture-review`: not run yet

## Last checked

2026-12-26: `make check` (325 unit tests) and `make e2e` (39 tests), run one after the other. All passed with no warnings. `make live` (12 tests) passed before the fixes of the whole-branch review, and wasn't run again. CI has not run yet: nothing has been pushed.
