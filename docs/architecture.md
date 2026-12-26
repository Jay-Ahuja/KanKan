# Architecture

Status: milestone 1 of docs/specs/01-preview-cli.md is built: `start`, `url`, `stop` and a basic `list` for Vite projects.

## Preferred default stack

<!-- Optional. Fill this in once and keep it across projects so bootstrap reuses it.
Example: Next.js (App Router) + TypeScript + Tailwind + shadcn/ui, Postgres via Supabase, Vitest + Playwright, deployed on Vercel. -->

## Stack

- Python, standard library only at runtime (`argparse`, `sqlite3`, `tomllib`, `subprocess`). 3.13 in development and CI, 3.11 at minimum.
- pytest, ruff (lint and format) and mypy (strict), pinned in requirements-dev.txt and installed in `.venv`.
- `make` runs every command. CI runs on macOS, the only supported platform.

## Structure

- `src/preview/`: the CLI. `cli.py` parses arguments and prints; `previews.py` starts, finds and stops previews, using `git.py` (current worktree), `frameworks.py` (which command), `ports.py` (free port), `processes.py` (launch, proof of identity, signals: the only place that signals recorded processes) and `tailscale.py` (every `tailscale` call); `registry.py` owns the SQLite file and its migrations; `paths.py` finds the state folder; `PreviewError` in `errors.py` is any failure shown to the user.
- `scripts/`: `build.py` makes the runnable copy in `dist/`; `seed.py` adds sample previews and holds `add_preview`, which tests use.
- `tests/unit/`: in-process tests. `tests/e2e/`: runs `dist/bin/preview`. `tests/live/`: real Tailscale, only with `make live`.
- `tests/fixtures/`: `tailscale.py`, the stand-in `tailscale`, which answers only commands whose real output has been read; `vite.py`, a stand-in dev server; `projects.py`, temporary repositories and worktrees.

## Data flow

`dist/bin/preview` → `cli.main` → one command → `open_registry(state_dir())`, which creates or upgrades the file → text on stdout. A `PreviewError` becomes a message on stderr and exit code 1. Nothing of `preview` keeps running between commands.

`start` records the preview as `starting` before launching, adds its PID, group and start time right after, and marks it `running` once the server answers and the Serve entry exists. Any failure, Ctrl-C, TERM or HUP ends the server, removes the entry and marks it `stopped`. The server's output goes to `logs/<id>.log` in the state folder. If an undo or stop can't finish, the record keeps its state and PID, and the next `start` or `stop` tries again.

## Gotchas

Framework or library behaviour that surprised us. Read before UI or framework work. One line each, with the fix.

- `python -m preview` imports modules from the current folder first, so a worktree containing `sqlite3.py` would break or hijack the command. The launcher runs Python with `-I` on the copied folder; the installer must do the same.
- `.venv/bin/python` disappears with the checkout. `build.py` resolves it to the real interpreter before writing the launcher.
- Python reuses cached bytecode when a file's size and modified second are unchanged, so two quick same-length edits can run the older one. Set `PYTHONDONTWRITEBYTECODE=1` when breaking code on purpose.
- Ruff also formats code blocks in Markdown. `pyproject.toml` excludes `*.md`.
- `sqlite3` creates files with the default permissions. `open_registry` sets 0600 on the file and 0700 on the folder each time.
- `/usr/local/bin/python3` has no CA certificates, so `urllib` fails on real HTTPS URLs. Live tests open them with `curl`.
- `http.server`'s server class looks up its own hostname when it binds, which took over 30 seconds here. The stand-in server uses `socketserver` instead.
- Binding a port with `SO_REUSEADDR` on macOS succeeds while something listens on it at another address, and without it fails for a while after connections close. `ports.py` sets it and tries every address that matters.
- `ps` prints start times in the local language and time zone. `processes.py` fixes both, or the same process would stop matching its record.
- `os.killpg` on a group whose processes have ended but were not collected fails with "not permitted", not "no such process".
- `lsof` escapes letters outside ASCII in paths unless `LC_CTYPE` is UTF-8.

## Assumptions

True today, will break later. /callista:handoff raises these when the next step crosses one.
<!-- e.g. "'Today' is the server's local date: fine locally, wrong on a UTC server. Breaks at: deploy." -->

- Only one `start` runs at a time. There is no lock yet: two at the same moment can pick the same port or replace each other's server. Breaks at: several agents at once (milestone 2).
- Whatever answers on the chosen port is our server. Its process group and listening address aren't checked yet. Breaks at: another program taking the port during a start, or a server listening beyond 127.0.0.1 (milestone 2).
- After a reboot `list` says crashed, not stopped, and a deleted worktree isn't marked orphaned. Breaks at: milestone 4.
- macOS doesn't give a PID to a new process while a group with that number still has members. From knowledge of its source, not tested. `processes.py` relies on it to send KILL to the same group as TERM.
- This Mac's Tailscale name doesn't change while a preview has a Serve entry. `is_ours` accepts any name, but `serve ... off` probably acts on the current one, so `stop` could keep failing. Untested. Breaks at: renaming the Mac or the tailnet.
- Entries of a `tailscale serve` running in the foreground are probably stored outside the top-level `TCP` and `Web`, so only the port check on the Tailscale address would notice them. Untested.
- `AllowFunnel` in the Serve configuration maps `name:port` to true. From Tailscale's source, never observed, because Funnel stays off.
- The tailnet's access rules admit only people the user trusts. Breaks at: sharing the tailnet or this machine.
- `/usr/local/bin/python3` stays at 3.11 or newer. Breaks at: a Python change or removal.
- Agents can run `preview` outside their sandbox. Unverified for Codex; the user checks it by hand after installing (spec decision 30).

## Decisions

One line each: date, decision, why. Only decisions worth remembering.

- 2026-12-26: No Playwright. There is no web interface; e2e tests run the built command and check output, exit codes and files.
- 2026-12-26: `make live` is separate from every other command, so ordinary checks can't change the real Tailscale setup.
- 2026-12-26: Unit tests run real processes, `ps`, `lsof` and sockets. Only Tailscale and Vite have stand-ins, and `make live` runs both for real.
- 2026-12-26: Sample previews are all stopped. A running one would record a PID that isn't ours.
