# Progress

Rewritten by /callista:handoff and updated by /callista:build. Keep it short.

## Working now

Milestone 1: in a Git worktree with an installed project, `kankan start` prints a private HTTPS URL that keeps working after the terminal closes. `url`, `list` and `stop` work too, with `--json` on start, url and list.

Milestone 2: many agents can use it at once. Starts at the same moment get different ports, two in one worktree share one server, and `max_running` (6 by default) caps what runs. `restart` works, with or without an ID. A start that fails, times out or is interrupted leaves nothing; one whose port another program took moves to another port; a server that other devices could reach directly is refused.

Milestone 3: Next.js, Vite, Create React App, Flask and FastAPI are detected; anything else starts with `kankan start -- <command>` or a `kankan.toml`, which also sets the app folder, env files, variables and readiness. Missing dependencies give the install command. Next.js projects get the `allowedDevOrigins` line they need. Proven through real URLs, live reload included, with Next.js 16.5.3, Create React App 5.0.1 and Vite 8.4.6, and with Flask and FastAPI.

Milestone 4: `list` tells running, starting, stopped (also by a reboot), crashed and orphaned apart, and shows the current branch and memory. `logs` shows the last lines, follows with `-f` across restarts, and masks env file values. Each preview keeps its current and previous log, and `start` and `cleanup` trim those over 20 MB. `cleanup` removes orphaned previews, leftovers and logs of no preview; `--dry-run` only says what it would do. A real reboot wasn't tried: tests use records from before the last one.

Milestone 5: `./install.sh` installs or upgrades the command for this account and adds a section on `kankan` to `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md`; `--uninstall` reverses that and refuses while previews run. Tested in temporary home folders only. Two worktrees of one repository run at once through real URLs, and stopping one leaves the other running: proven with a Vite sample and with a temporary clone of daydreamer.

Review of the whole branch: a new worktree at a deleted one's path no longer gets the old server, and `url` suggests `kankan restart` for a stopped or crashed preview, which keeps its command.

Renamed to KanKan on 2026-12-27, before the first install: the command, `kankan.toml`, all folders, the markers and the Python package. A server it manages is still called a preview.

Installed on this Mac with `./install.sh` on 2026-12-27: `kankan` is on the PATH, and both agent files have the section. The GitHub repository is now `Jay-Ahuja/KanKan`; the local folder is still `preview-cli`.

After the architecture review: `ps`, `lsof`, `git` and `tailscale` each get 20 seconds, and one that fails is an error, never "nothing there". What a preview's status is, is decided in `statuses.py` only.

## In progress

## Blockers / known bugs

The small ones from the review of the whole branch are fixed. One is left as it is:

- A `stop` that TERM or HUP ends finishes its work and records it, but prints nothing. After Ctrl-C it says only "Interrupted." So a warning that it left the server of a cut-off start alone is lost.

## Next step

All milestones of the spec are built, and the checks by hand are done: on 2026-12-27 Codex asked to run `kankan` outside its sandbox, and the iPhone and the MacBook each opened a preview.

Opportunities 1 and 2 of docs/reviews/architecture-2026-12-27.md are done. 3 is next, and closes the known gap above. 4 is only worth it before the next change to how servers start.

Run: `/callista:build one way to say what was done when a command is interrupted, stop included (opportunity 3 of docs/reviews/architecture-2026-12-27.md)`

## Maintenance

Written by /callista:retro and /callista:architecture-review when they run. Copied unchanged by /callista:handoff.

- `/callista:retro`: 2026-12-27, at 6351b90, after milestone 5 and the rename to KanKan
- `/callista:architecture-review`: 2026-12-27, at 0c95fc7, after milestone 5 and the rename: [report](reviews/architecture-2026-12-27.md)

## Last checked

2026-12-27, after adding the live test for live reload in Vite: format, lint, types, all 325 unit tests and `make live` (13 tests) passed. Before that, a real browser showed CSS, JavaScript and HTML edits by itself through the real URL.

2026-12-27, after the runner for outside programs and `statuses.py`: format, lint, types, all 363 unit tests and `make e2e` (42 tests) passed.

Before that, after the fixes of `cleanup`'s report, of starts that were cut off and of the message at the cap: format, lint, types, all 338 unit tests and `make e2e` (42 tests) passed. `make live` wasn't run again.

Before that, after the rename: format, lint, types and all 325 unit tests, `make e2e` (39 tests) and `make live` (12 tests). All passed with no warnings, and the Tailscale Serve entries were the same afterwards. CI runs on pull requests only, and there hasn't been one yet.
