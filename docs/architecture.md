# Architecture

Status: all five milestones of docs/specs/01-preview-cli.md are built: every command, for all listed frameworks and custom commands, safe for many agents at once, and the installer.

## Preferred default stack

<!-- Optional. Fill this in once and keep it across projects so bootstrap reuses it.
Example: Next.js (App Router) + TypeScript + Tailwind + shadcn/ui, Postgres via Supabase, Vitest + Playwright, deployed on Vercel. -->

## Stack

- Python, standard library only at runtime (`argparse`, `sqlite3`, `tomllib`, `subprocess`). 3.13 in development and CI, 3.11 at minimum.
- pytest, ruff (lint and format) and mypy (strict), pinned in requirements-dev.txt and installed in `.venv`.
- `make` runs every command. CI runs on macOS, the only supported platform.

## Structure

- `src/kankan/`: the CLI. `cli.py` parses arguments and prints; `statuses.py` works out what a preview's status is now, changes nothing, and is the only place that decides it; `previews.py` starts, finds, restarts and stops previews, using `git.py` (current worktree), `settings.py` (`kankan.toml`, env files, masking their values), `frameworks.py` (which command, and what must be installed first), `ports.py` (free port), `processes.py` (launch, proof of identity, who listens, signals: the only place that signals recorded processes) and `tailscale.py` (every `tailscale` call); `logs.py` reads, follows, rotates and trims logs; `cleanup.py` removes orphaned previews, leftovers and logs of no preview; `programs.py` runs `ps`, `lsof`, `git` and `tailscale` for the modules that ask them things, each for at most 20 seconds; `locks.py` makes commands wait for each other; `config.py` reads the machine settings (the cap); `registry.py` owns the SQLite file and its migrations; `paths.py` finds the state folder; `PreviewError` in `errors.py` is any failure shown to the user.
- `install.sh` checks the Python version and runs `scripts/install.py`, which installs, upgrades and uninstalls. It first checks everything, then has `build.py` make a copy next to the installed one and swaps them. `scripts/agent-instructions.md` is the text it puts between the markers in the agent files.
- `scripts/`: `build.py` makes the runnable copy in `dist/`, and for the installer; `seed.py` adds sample previews and holds `add_preview`, which tests use; `run_tests.py` runs the unit tests in groups, side by side.
- `tests/unit/`: in-process tests. `tests/e2e/`: runs `dist/bin/kankan`. `tests/live/`: real Tailscale, only with `make live`.
- `tests/fixtures/`: `tailscale.py`, the stand-in `tailscale`, which answers only commands whose real output has been read; `vite.py`, a stand-in dev server for Vite, Next.js and custom commands; `projects.py`, temporary repositories and worktrees.

## Data flow

`dist/bin/kankan` → `cli.main` → one command → `open_registry(state_dir())`, which creates or upgrades the file → text on stdout. A `PreviewError` becomes a message on stderr and exit code 1. Nothing of `kankan` keeps running between commands.

Three things keep commands that run at the same moment apart, always taken in this order:

1. **The worktree's lock** (`locks/<hash>.lock` in the state folder), held for a whole `start`, `restart` or `stop`. A second command waits and says so on stderr.
2. **The Serve lock** (`locks/serve.lock`), held while one entry is checked and then added or removed.
3. **A registry transaction**, in which the cap is checked and a port is picked and recorded. Nothing inside it takes a lock, calls Tailscale or runs Git: the message about a reached cap is made after it.

macOS drops a lock when its command ends, even when it is killed. So a record that says `starting` while its lock is free was left by a killed start, and the next `start` replaces it. At the cap, `start` tries the locks of other worktrees with such a record, without waiting, to suggest `cleanup` only for starts that were cut off.

Statuses are worked out when read (`look` in `statuses.py`), from one `ps` and a few runs of `git` per worktree. `cleanup` picks its candidates from that, then takes each one's lock and looks again before it acts. Ctrl-C, TERM and HUP wait until the preview it is clearing is cleared, and it then still reports what it did. Logs of no preview are deleted inside a registry transaction, because a start records its preview before it creates the log.

Before anything is stopped or reserved, `start` and `restart` make a plan (`_plan` in `previews.py`): `kankan.toml`, the app folder, the variables, the command and whether its program and dependencies are there. `restart` takes the command and folder from the registry and reads the rest again.

`start` records the preview as `starting` before launching, adds its PID, group and start time right after, and marks it `running` once the server answers, `lsof` shows that its process group listens on that port and on loopback addresses only, and the Serve entry exists. If anything still uses the port after a failed start was undone, that is another program, and up to three more ports are tried; unless it started after our launch and works in the worktree or in `/`, because then it is probably our own server gone to the background, which is only reported. Any failure, Ctrl-C, TERM or HUP ends the server, removes the entry and marks it `stopped`. The server's output goes to `logs/<id>.log` in the state folder; each start first renames the last one to `<id>.previous.log`. A new server always gets a new file, and trimming shortens the same file: that is how `logs -f` tells them apart. These signals wait while a server is being ended, so a second one can't cut off the undo. If an undo or stop can't finish, the record keeps its state and PID, and the next `start` or `stop` tries again.

## Gotchas

Framework or library behaviour that surprised us. Read before UI or framework work. One line each, with the fix.

- `python -m kankan` imports modules from the current folder first, so a worktree containing `sqlite3.py` would break or hijack the command. The launcher runs Python with `-I` on the copied folder, and the installer uses that same launcher.
- `.venv/bin/python` disappears with the checkout. `build.py` resolves it to the real interpreter before writing the launcher.
- Python reuses cached bytecode when a file's size and modified second are unchanged, so two quick same-length edits can run the older one. Set `PYTHONDONTWRITEBYTECODE=1` when breaking code on purpose.
- Ruff also formats code blocks in Markdown. `pyproject.toml` excludes `*.md`.
- `sqlite3` creates files with the default permissions. `open_registry` sets 0600 on the file and 0700 on the folder each time.
- `/usr/local/bin/python3` has no CA certificates, so `urllib` fails on real HTTPS URLs. Live tests open them with `curl`.
- `http.server`'s server class looks up its own hostname when it binds, which took over 30 seconds here. The stand-in server uses `socketserver` instead.
- Binding a port with `SO_REUSEADDR` on macOS succeeds while something listens on it at another address, and without it fails for a while after connections close. `ports.py` sets it and tries every address that matters.
- `ps` prints start times in the local language and time zone. `processes.py` fixes both, or the same process would stop matching its record.
- `os.killpg` on a group whose processes have ended but were not collected fails with "not permitted", not "no such process".
- A program inherits blocked signals. `uninterrupted` in `previews.py` uses that to shield `ps` and `tailscale` from Ctrl-C, but a server launched inside it would ignore TERM.
- `lsof` escapes letters outside ASCII in paths unless `LC_CTYPE` is UTF-8.
- Next.js 16.5.3 answers a live-reload connection from a refused origin by hanging up, which Tailscale turns into 502, and never answered one to a bare `/_next/webpack-hmr`. The live test takes the path from the page's scripts and the `id` from the page, which works.
- With `proxy` in package.json, react-scripts 5.0.1 doesn't just refuse unknown hostnames: on 127.0.0.1 it ends at once with "options.allowedHosts[0] should be a non-empty string". `DANGEROUSLY_DISABLE_HOST_CHECK=true` prevents that.
- Create React App's live-reload server drops a page that leaves its pings unanswered, within three pings. The live tests' client answers them.
- `lsof -p ""` lists every process instead of none.
- `lsof` ends with 1 both when it finds nothing and when it fails. Only its stderr tells them apart. `_lsof` in `processes.py` checks that, so "can't tell" is never "nothing there".
- While `uninterrupted` holds Ctrl-C back, a program that hangs inside it, such as `lsof`, can't be interrupted either. Only the time limit in `programs.py` ends that.
- `subprocess.run` with a `timeout` kills the program and then waits for it without limit. One stuck inside macOS doesn't end, so `programs.py` does its own waiting.
- `/usr/local/bin/tailscale` is a shell script around the real program. Killing the script leaves that one at work, so `programs.py` gives each program a process group and kills all of it.
- `str.format` fails on a command with other braces, such as JSON. `_launch` replaces `{port}` and `{host}` only.
- The exceptions of `UnicodeDecodeError` and the like quote what they couldn't read. `settings.py` raises `from None` for env files.
- Git sets `GIT_DIR` and `GIT_WORK_TREE` for its hooks and aliases, and then every folder looks like that one worktree. `git.py` removes them.
- `git rev-parse` ends with 128 for a folder that is no worktree and for a config it can't read. Only the message tells them apart, so `git.py` sets `LC_ALL=C`.
- `lsof` still gives the old path of a working folder that was deleted, so children of an orphaned preview can be proven ours.
- Run `make e2e` and `make live` one after the other; `make test` may run next to `make e2e`. Those two use ports from 3000, and one that is taken for a moment ended react-scripts in a live test: it gave up with exit code 0, and by the time `start` looked, the port was free again, so no other port was tried. They also both replace `dist/`.
- A shell script starts background jobs (`&`) with Ctrl-C ignored, and tests inherit that: those that send it then fail. `scripts/run_tests.py` undoes it for the unit tests.
- `uninterrupted` holds Ctrl-C back in its own thread only. `kankan` has one, but pytest-xdist's workers have two, so four tests fail there. `make test` uses separate processes instead.
- Python's stdout follows the locale, and without one it can refuse arrows and the like, which dev servers print. `logs` writes UTF-8 bytes itself.

## Assumptions

True today, will break later. /callista:handoff raises these when the next step crosses one.
<!-- e.g. "'Today' is the server's local date: fine locally, wrong on a UTC server. Breaks at: deploy." -->

- A server's listeners are checked once, when it first answers. One that opens another port later, or a UDP port, isn't noticed. Breaks at: a dev server that does.
- A server's processes stay in the process group they were launched in. Checked in milestone 3 for commands that go to the background: `start` fails and names the PID when that server already listens and works in the worktree or in `/`. One that works elsewhere is taken for another program, so more ports are tried. One that starts to listen only after its command ended isn't seen, and a helper process that leaves the group of a healthy server isn't ended by `stop`. Breaks at: a command that does either.
- A restarted server inherits the environment of the shell that ran `restart`, not that of the first start. Breaks at: agents with different environments.
- Create React App is proven with react-scripts 5.0.1 only, live reload and `proxy` included (`tests/live/test_frameworks.py`, 2026-12-26). Breaks at: a project on another version.
- Masking knows whole env file values, whole lines of them, and their JSON and Python escapes. A server that prints another part, such as the password inside a database URL, shows it. Breaks at: the first such error message.
- Values of any length are masked, so an env file with `DEBUG=1` turns every `1` in the printed log lines into `***`. The full log is named next to them. Breaks at: a failure where those lines matter.
- The check for a command's program doesn't look at its `#!` line. A script whose interpreter is gone passes, so `restart` stops the server and then fails. Breaks at: a moved or rebuilt `.venv`.
- Another agent's server in a worktree inside this one counts as ours when it takes the port during a start: that start then fails and names its PID, without signalling it. Breaks at: worktrees nested in a main checkout that runs a preview itself.
- The Next.js origin check runs only when the app folder's own package.json lists `next`. Breaks at: a custom command started from the top of a monorepo, which gets no warning.
- A framework's own files can still load variables: Next.js, Vite and Create React App read `.env` files in the worktree by themselves. `kankan` neither sees nor masks those values.
- The Serve lock only covers `kankan` commands. Someone else running `tailscale serve` in the moment between our check and our change isn't seen. Untested.
- A start killed with KILL between recording the port and recording the PID leaves a `starting` record without a process. It counts towards the cap until that worktree's next `start`, `restart` or `stop`. Its server, if already launched, is unknown to the registry. Whatever clears the record names a process that listens on its port and works in the worktree, but signals nothing. Breaks at: a server that doesn't listen yet, or moved to another port.
- The 20 seconds cover other programs only. Looking at a path, or starting a program that is itself on a dead drive, can still wait without end. Breaks at: a worktree on a network drive that went away.
- The 20 seconds are for each run, not for a command. If a program hangs, `stop` can take over a minute with Ctrl-C and TERM held back, `list` waits 20 seconds for every 8 previews, and a `ps` that hangs inside a registry transaction makes other commands fail after 10. Breaks at: agents that send KILL soon after TERM.
- That such a record says `starting` until then, also after a reboot. `cleanup` clears it too; one whose server was recorded and still runs is left to `stop`.
- The start time of the oldest process is that of the last boot. Breaks at: a clock set far ahead after a crash, which makes `list` say stopped instead of crashed, and `stop` and `cleanup` miss children left behind.
- A worktree on a drive that isn't connected counts as orphaned, so `cleanup` removes its preview and logs. Breaks at: worktrees on external drives.
- `logs` masks what the env files hold now. A value that was changed since the server started, or an env file no longer named in `kankan.toml`, isn't recognised in older lines. Breaks at: a replaced key that a log still shows.
- `logs -f` reads the env files again only when a new server starts its log. A server that reloads a changed env file by itself can print the new value unmasked. Breaks at: editing an env file while someone follows the log.
- A secret is recognised only when all of it is there. `logs` prints an unfinished last line as it is, so one that a server is just writing, or was killed in, can show the start of a secret. The same goes for a line of more than 10 MB that was trimmed.
- A worktree that replaced a deleted one at the same path is noticed only while the old server runs, and by its folder being created in a later second than the server's start. Breaks at: a new worktree made in an older folder that was moved or emptied, or a clock set back; `start` then takes the old server for its own.
- A worktree whose main checkout was moved or deleted isn't orphaned, because Git can't say whether it still belongs there. `cleanup` leaves it alone; `stop` ends its preview.
- The clock is right when the Mac starts. One that is behind makes a rebooted preview look crashed, and leaves only the checks of decision 24 to recognise a reused group.
- `cleanup`, also with `--dry-run`, waits for a `start` in progress on a preview that it wants to clean: up to its `ready_timeout` for each port. Breaks at: agents with short time limits.
- Only `start` and `cleanup` keep logs within their limit, because nothing of `kankan` runs in between. A server that writes a lot can exceed it until then. Trimming loses what the server writes between the last copy and the cut. Breaks at: a server that fills the disk.
- macOS doesn't give a PID to a new process while a group with that number still has members. From knowledge of its source, not tested. `processes.py` relies on it to send KILL to the same group as TERM.
- This Mac's Tailscale name doesn't change while a preview has a Serve entry. `is_ours` accepts any name, but `serve ... off` probably acts on the current one, so `stop` could keep failing. Untested. Breaks at: renaming the Mac or the tailnet.
- Entries of a `tailscale serve` running in the foreground are probably stored outside the top-level `TCP` and `Web`, so only the port check on the Tailscale address would notice them. Untested.
- `AllowFunnel` in the Serve configuration maps `name:port` to true. From Tailscale's source, never observed, because Funnel stays off.
- The tailnet's access rules admit only people the user trusts. Breaks at: sharing the tailnet or this machine.
- `/usr/local/bin/python3` stays at 3.11 or newer. Breaks at: a Python change or removal.
- The installed launcher names the real interpreter that `python3` led to, such as `.../Versions/3.13/bin/python3.13`. Breaks at: removing that Python, or a Homebrew one, whose folder changes with every update. Running the installer again repairs it.
- The installer uses `~/.claude`, `~/.codex` and the default state folder. Breaks at: setting `CLAUDE_CONFIG_DIR` or `CODEX_HOME`, whose agents then don't get the section, or `KANKAN_STATE_DIR` for good, whose running previews `--uninstall` doesn't see.
- An installed launcher is recognised by its `-I <path>` text. Breaks at: changing the launcher in `build.py`: the installer would then refuse to upgrade older ones.
- One installer runs at a time. Two share the folder `.kankan-new`, so one can fail; running it again repairs that.
- A `start` that begins while `--uninstall` is checking the registry isn't seen, and its server and Serve entry then stay. Installing again and `kankan stop` ends it. Breaks at: uninstalling while agents work.
- Codex asks to run `kankan` outside its sandbox (spec decision 30). Seen with 0.180.0 on 2026-12-27, for `kankan list`. By default its automatic reviewer answers, not the user; with `approvals_reviewer = "user"` the question is shown. Breaks at: the reviewer refusing another command, such as `start`, which wasn't tried.

## Decisions

One line each: date, decision, why. Only decisions worth remembering.

- 2026-12-26: No Playwright. There is no web interface; e2e tests run the built command and check output, exit codes and files.
- 2026-12-26: `make live` is separate from every other command, so ordinary checks can't change the real Tailscale setup.
- 2026-12-26: Unit tests run real processes, `ps`, `lsof` and sockets. Only Tailscale and Vite have stand-ins, and `make live` runs both for real.
- 2026-12-26: Locks are `flock` files, not registry rows: macOS releases them however a command ends, so no stale lock needs cleaning up.
- 2026-12-26: Whether Next.js allows the preview's origin is asked of the running server, not read from next.config: that file is a program, and older versions don't check at all.
- 2026-12-26: Live sample apps are installed with the command that `start` prints, so the install commands for npm and pip are proven too.
- 2026-12-27: Renamed from `preview` to KanKan, command `kankan`, before the first install, so nothing recognises or moves files of the old name. What it manages is still called a preview (spec decision 74).
- 2026-12-26: Sample previews are all stopped. A running one would record a PID that isn't ours.
