# Architecture

Status: scaffolded. The registry and a basic `preview list` exist; everything else comes with the milestones in docs/specs/01-preview-cli.md.

## Preferred default stack

<!-- Optional. Fill this in once and keep it across projects so bootstrap reuses it.
Example: Next.js (App Router) + TypeScript + Tailwind + shadcn/ui, Postgres via Supabase, Vitest + Playwright, deployed on Vercel. -->

## Stack

- Python, standard library only at runtime (`argparse`, `sqlite3`, `tomllib`, `subprocess`). 3.13 in development and CI, 3.11 at minimum.
- pytest, ruff (lint and format) and mypy (strict), pinned in requirements-dev.txt and installed in `.venv`.
- `make` runs every command. CI runs on macOS, the only supported platform.

## Structure

- `src/preview/`: the CLI. `cli.py` parses arguments and prints; `registry.py` owns the SQLite file and its migrations; `paths.py` finds the state folder; `PreviewError` in `errors.py` is any failure shown to the user.
- `scripts/`: `build.py` makes the runnable copy in `dist/`; `seed.py` adds sample previews and holds `add_preview`, which tests use.
- `tests/unit/`: in-process tests. `tests/e2e/`: runs `dist/bin/preview`. `tests/live/`: real Tailscale, only with `make live`.
- `tests/fixtures/tailscale.py`: the stand-in `tailscale`. It answers only commands whose real output has been read.

## Data flow

`dist/bin/preview` → `cli.main` → one command → `open_registry(state_dir())`, which creates or upgrades the file → text on stdout. A `PreviewError` becomes one line on stderr and exit code 1. Nothing keeps running between commands.

## Gotchas

Framework or library behaviour that surprised us. Read before UI or framework work. One line each, with the fix.

- `python -m preview` imports modules from the current folder first, so a worktree containing `sqlite3.py` would break or hijack the command. The launcher runs Python with `-I` on the copied folder; the installer must do the same.
- `.venv/bin/python` disappears with the checkout. `build.py` resolves it to the real interpreter before writing the launcher.
- Python reuses cached bytecode when a file's size and modified second are unchanged, so two quick same-length edits can run the older one. Set `PYTHONDONTWRITEBYTECODE=1` when breaking code on purpose.
- Ruff also formats code blocks in Markdown. `pyproject.toml` excludes `*.md`.
- `sqlite3` creates files with the default permissions. `open_registry` sets 0600 on the file and 0700 on the folder each time.
- `/usr/local/bin/python3` has no CA certificates, so `urllib` fails on real HTTPS URLs. Live tests open them with `curl`.

## Assumptions

True today, will break later. /callista:handoff raises these when the next step crosses one.
<!-- e.g. "'Today' is the server's local date: fine locally, wrong on a UTC server. Breaks at: deploy." -->

- `preview list` prints the stored state without checking the process. True only while nothing can start one. Breaks at: milestone 1.
- An app on 127.0.0.1 and Tailscale Serve can share a port number. Both were seen to listen at once on 2026-12-26; a whole request is unproven until milestone 1's live test.
- The tailnet's access rules admit only people the user trusts. Breaks at: sharing the tailnet or this machine.
- `/usr/local/bin/python3` stays at 3.11 or newer. Breaks at: a Python change or removal.
- Agents can run `preview` outside their sandbox. Unverified for Codex; the user checks it by hand after installing (spec decision 30).

## Decisions

One line each: date, decision, why. Only decisions worth remembering.

- 2026-12-26: No Playwright. There is no web interface; e2e tests run the built command and check output, exit codes and files.
- 2026-12-26: `make live` is separate from every other command, so ordinary checks can't change the real Tailscale setup.
- 2026-12-26: Sample previews are all stopped. A running one would record a PID that isn't ours.
