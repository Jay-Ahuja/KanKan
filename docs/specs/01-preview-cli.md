# 01 — KanKan (`kankan`): private preview deployment manager

Status: done · Created: 2026-12-26 · Spec owner: user
Written by /callista:interview. /callista:build, /callista:parallel-plan and the reviewer read it. If something changes during building, update this spec and say so in the Decision log.

## Summary

A global Python CLI, `kankan`, for an always-on M4 Mac mini. Coding agents working in separate Git worktrees use it to start persistent dev servers and get back an HTTPS URL that only devices on the user's tailnet can open.

## Goals and success signal

- Goal: an agent in any worktree runs `kankan start` and hands the user a link that opens on the MacBook and iPhone.
- We'll know it worked when: two worktrees run at once, both URLs work, and stopping one leaves the other running.

## Scope

**In this version**

- Commands: start, stop, restart, list, url, logs, cleanup
- Detection of Next.js, Vite, React (Vite or Create React App), Flask and FastAPI; custom commands for anything else
- One preview per worktree, on a unique port in 3000–3999
- Private HTTPS through Tailscale Serve
- Optional `kankan.toml` per project
- Automated tests, installer, user documentation, global agent instructions

**Non-goals / later**

- Several named apps per worktree
- Restore after reboot, automatic restart after a crash, idle shutdown, scheduled cleanup
- Installing project dependencies; editing app files
- Production builds, public access, Tailscale Funnel, a web dashboard

## Users and permissions

- One macOS account (`ai-server`), used by the user and by Claude Code and Codex agents. All have the same rights.
- Without an ID, commands act on the current worktree. Acting on another preview needs its explicit ID. There is no stop-all.
- Anyone the tailnet's access rules allow to reach the Mac mini can open a preview. `kankan` adds no login of its own.
- State and logs are readable by the account only (folders 0700, files 0600).

## Core flows

### Flow 1: Start

1. Detect repository, branch and worktree. Outside a Git worktree: fail.
2. If this worktree already has a healthy preview, print its URL and succeed.
3. Check that Tailscale is connected and the running-preview cap isn't reached. At the cap: fail and list what is running, suggesting `cleanup` when some are orphaned or are starts that were cut off.
4. Pick the command: `-- <command>` on the command line, then `kankan.toml`, then detection. None, or several equally likely: fail and explain how to set one.
5. Missing dependencies: fail with the exact install command.
6. Reserve a port under a lock. Prefer the port this worktree had before.
7. Launch the server detached, bound to 127.0.0.1, with output going to its log.
8. Wait for an HTTP answer. Check that the port is held by our process group and listens on loopback only.
9. Add the Tailscale Serve entry for that port, record the preview as running, print the URL and any warning.
10. Any failure after step 6 undoes everything this start did, and prints the last log lines.

### Flow 2: Stop and restart

1. Find the preview for the current worktree or the given ID. None running: say so and succeed.
2. Prove the process is ours (decisions 17 and 24). Send TERM to its group, wait up to 10 s, then KILL.
3. Remove its own Serve entry. Keep the registry entry so that the port can be reused.
4. `restart` is stop, then start with the same command.

### Flow 3: Inspect

- `list`: ID, repository, branch, status, port, URL, memory and worktree path for every preview.
- `url`: prints the URL of a running preview; otherwise fails and states the status.
- `logs`: last 100 lines; `-n` changes the number, `-f` follows.

### Flow 4: Clean up

1. Stop orphaned previews whose process is proven ours, and remove their Serve and registry entries.
2. Remove Serve entries left by crashed or rebooted previews, and logs that belong to no preview.
3. Print what was done. `--dry-run` prints it without doing it. Healthy previews are never touched.

## Data

Registry: one SQLite file in `~/.local/state/kankan`.

| Field | Notes |
| ----- | ----- |
| id | Short, readable and stable, such as `daydreamer-main-3f2a`; unique |
| worktree | Resolved path; unique |
| repository | Main checkout path and name |
| branch | At start; `list` shows the current one |
| app folder, framework, command | Used by restart |
| port | Unique, 3000–3999 |
| pid, process group, process start time | Empty when stopped |
| state, created, started | Stored state is starting, running or stopped; crashed and orphaned are worked out when read |

Environment values are never stored. Only the names of env files are.

**`kankan.toml`** (all optional): `command`, `dir`, `env_files`, `env` (non-secret values), `ready_path`, `ready_timeout`. Custom commands receive `PORT` and `HOST`, and may use `{port}` and `{host}`. The cap is a machine setting in `~/.config/kankan/config.toml` (`max_running = 6`).

Precedence, highest first: `PORT` and `HOST` set by `kankan`, `env`, worktree env file, main checkout env file, inherited environment.

## Rules and edge cases

| Situation | Expected behaviour |
| --------- | ------------------ |
| Two agents start at the same moment in different worktrees | Different ports, both succeed |
| Two starts at the same moment in one worktree | One server; both print the same URL |
| Port in use by anything else, or present in Tailscale's Serve config | Skipped |
| Another program takes the port between reservation and launch | Retry on another port, up to 3 times |
| All ports taken | Fail with a clear message |
| Recorded PID now belongs to another program | Reported as crashed; never signalled |
| Main process gone but its children still run | Stopped only if proven ours as decision 24 says; otherwise reported with their PIDs, never signalled |
| Mac rebooted | Reported as stopped; the next start, stop, restart or cleanup removes the leftover Serve entry |
| Serve entry changed by someone else | Left alone, with a warning |
| Worktree folder deleted or no longer registered in Git | Orphaned |
| Detached HEAD | Works; the short commit is shown instead of a branch |
| Command ignores the assigned port | Readiness fails and the message names the expected port |
| Vite checks hostnames | `kankan` sets `__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS` to this Mac's Tailscale name for the server process |
| Create React App with `proxy` in package.json, without `DANGEROUSLY_DISABLE_HOST_CHECK` in its settings | `start` fails before launching, and prints the exact `env` line for `kankan.toml`. `kankan` never sets that variable itself |
| Detected Flask app | Started with `flask run --debug --no-debugger`: automatic reload, no in-browser debugger |
| Env file missing in both places | Fail, naming the file and never its contents |
| `dir` or env file path leads outside the repository | Refused |
| Interrupted with Ctrl-C during start | The same undo as any failed start |

## States and UX

- Errors say what happened and the next command to run. No stack traces unless `--debug`.
- Success prints the URL on its own line. Exit code 0 means a usable result; anything else is a failure.
- `list` and `url` answer in under 1 second.

## Integrations and non-functional

- **Tailscale:** only `status`, `serve status --json`, and adding or removing single `--https=<port>` entries. Never `funnel`, `serve reset`, or ports 443 and 10443.
- **Resources:** nothing of `kankan` itself keeps running between commands.
- **Approved packages:** none
- **Approved Python development packages:** pytest, ruff, mypy. Sample apps in temporary folders may install next, react, react-dom, react-scripts, vite, flask, fastapi and uvicorn.

## Deploy and operations

- `./install.sh` copies the CLI, writes the launcher and adds the marked agent section. It is safe to run again. `./install.sh --uninstall` reverses that, and refuses while previews are running.
- It backs up an existing agent file before its first change to it.

## Facts found on the machine (2026-12-26)

- macOS 15.1.1, arm64. `python3` is 3.13.0 in /usr/local/bin; /usr/bin/python3 is 3.9.6. No uv, pipx, tmux or caddy. Homebrew is present.
- `~/.local/bin` is user-writable and on the login PATH; /usr/local/bin is root-owned.
- Node and npm are in `~/.local/bin`; pnpm and bun are not on PATH.
- Tailscale 1.106.7, IPv4 100.122.229.45, MagicDNS name mac-mini.tail96e2f6.ts.net.
- Existing `tailscale serve` entries that must be left alone: :443 → 127.0.0.1:4320 and :10443 → 127.0.0.1:4173. `tailscale serve reset` would delete them.
- Tailscale Serve listens on the Tailscale IP only (seen for :10443), and 127.0.0.1:10443 can be bound at the same time. So an app on 127.0.0.1 and its Serve entry can share a port number.
- This Mac can open its own Serve URLs with `curl`. Python's `urllib` can't: `/usr/local/bin/python3` has no CA certificates (CERTIFICATE_VERIFY_FAILED).
- Vite 8.4.6 adds the comma-separated hosts in `__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS` to `server.allowedHosts` (read in its source). react-scripts 5.0.1 checks hostnames only when package.json sets `proxy`; on 127.0.0.1 it then doesn't start at all.
- Ports in range already used by others: 3000 (a next-server in ~/.t3/projects/daydreamer) and 3773 (T3 Code, which also listens on the Tailscale IP).
- The macOS application firewall is on.
- T3 worktrees live at `~/.t3/worktrees/<repo>/<name>`; main checkouts at `~/.t3/projects/<repo>`.
- Next.js 16.5.3 dev (block-cross-site-dev.js) answers 403 to `/_next` and `/__nextjs` requests, live reload included, when the Origin hostname is neither localhost, the `-H` hostname, nor in `allowedDevOrigins`. A page opened through the Tailscale name hits this. daydreamer does not set `allowedDevOrigins`.
- No global agent instructions exist yet (`~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`).

## Acceptance criteria

- [x] AC1: `start` in a Vite worktree returns an HTTPS URL that loads the page, and the server outlives the terminal that started it [e2e]
- [x] AC2: `stop` ends the whole process group and removes only its own Serve entry [e2e]
- [x] AC3: 20 simultaneous allocations give 20 different ports, skipping busy, registered and Serve-configured ones [unit]
- [x] AC4: Two simultaneous starts in one worktree give one server and one URL [e2e]
- [x] AC5: At the cap, `start` fails, lists what is running and stops nothing [unit]
- [x] AC6: A reused PID or a start-time mismatch is never signalled [unit]
- [x] AC7: A failed or timed-out start leaves no process, Serve entry or running record [e2e]
- [x] AC8: A server listening beyond 127.0.0.1 is stopped and `start` fails [e2e]
- [x] AC9: Each listed framework is detected with the right command; ambiguous or unknown projects fail with guidance [unit]
- [x] AC10: Next.js, Vite, Flask and FastAPI sample apps each load through their URL [e2e]
- [x] AC11: Missing dependencies produce the right install command for the lockfile [unit]
- [x] AC12: `kankan.toml` settings apply; env files fall back to the main checkout; values never appear in output or the registry [unit]
- [x] AC13: A Next.js project without the needed `allowedDevOrigins` gets the exact line; with it, live reload works through the URL [e2e]
- [x] AC14: `list` reports running, stopped, crashed and orphaned correctly [unit]
- [x] AC15: `cleanup` removes orphans and leftovers, and leaves healthy previews and unrelated processes alone; `--dry-run` changes nothing [e2e]
- [x] AC16: `logs` shows and follows output, and logs stay within their limits [unit]
- [x] AC17: Without an ID, stop and restart touch only the current worktree's preview [unit]
- [x] AC18: With Tailscale disconnected, `start` launches nothing [unit]
- [x] AC19: Install, reinstall and uninstall work without sudo and keep other text in the agent files [unit]
- [x] AC20: Two worktrees run together, both URLs work, and stopping one leaves the other working: sample apps, then daydreamer [e2e]
- [x] AC21: The Serve entries on 443 and 10443 are identical before and after the full test run, and Funnel is off [e2e]

Automated tests use a temporary state folder and a stand-in `tailscale` program. Only the live checks (AC1, AC10, AC13, AC20, AC21) use real Tailscale, through `make live`.

For AC20, the live test clones daydreamer into a temporary folder, makes both worktrees from that clone, runs `npm ci` in each, and deletes everything afterwards. It never changes `~/.t3/projects/daydreamer` or reads its env files.

## Milestones

Tracer bullets: **milestone 1 is the thinnest end-to-end path**. Each later milestone widens it. Every milestone is one `/callista:build`, fully tested, and leaves the app working.

| #   | Step | Satisfies | Tests that prove it | Depends on |
| --- | ---- | --------- | ------------------- | ---------- |
| 1   | start, url, stop and a basic list for one Vite worktree over real Tailscale | AC1, AC2, AC6, AC18 | Process identity unit tests; live start/stop | — |
| 2   | Many agents at once: locking, duplicates, cap, restart, undo on failure, loopback check | AC3, AC4, AC5, AC7, AC8, AC17 | Parallel allocation and start tests; failing-server fixtures | 1 |
| 3   | All frameworks, custom commands, `kankan.toml`, env files, Next.js warning | AC9, AC10, AC11, AC12, AC13 | Detection fixtures; live sample apps | 2 |
| 4   | Full statuses, logs and cleanup | AC14, AC15, AC16 | Deleted worktree, crash and leftover tests | 2 |
| 5   | Installer, README, agent instructions, final two-worktree check | AC19, AC20, AC21 | Installer tests in a temporary home; live check | 3, 4 |

## Risks and assumptions

- Vite and Create React App also check hostnames. How `kankan` handles that is under Rules and edge cases; proven through real URLs on 2026-12-26 with Vite 8.4.6 and react-scripts 5.0.1.
- An app on 127.0.0.1 and Tailscale Serve share a port number. Proven with real Vite 8.4.6 and a whole request on 2026-12-26 (`tests/live/test_vite.py`), Vite's hostname check included.
- Codex's sandbox may block writing the registry, opening ports or reaching Tailscale. The agent instructions must say to request permission to run `kankan` outside it. The user checks this by hand after installing; it doesn't block milestone 5.
- Building this spec never runs `./install.sh` against the real home folder. The user installs it after merging.
- The user must open one URL on the iPhone and one on the MacBook; the Mac mini can't prove that by itself.
- Assumption: the tailnet's access rules admit only people the user trusts.
- Assumption: `python3` at /usr/local/bin stays at 3.11 or newer.

## Decision log

<!-- prettier-ignore -->
| #   | Question | Decision | Decided by |
| --- | -------- | -------- | ---------- |
| 1 | How are previews reached? | Tailscale Serve over HTTPS at `https://<magicdns-name>:<port>`. Apps listen on 127.0.0.1 only. Existing Serve entries are never changed and `serve reset` is never used. | user |
| 2 | What happens after a reboot? | Previews stay stopped and are reported as stopped. `kankan start` brings one back, on the same port when it is still free. | user |
| 3 | How is memory use limited? | Configurable cap on running previews, default 6. At the cap `start` refuses and lists what is running. Nothing is stopped automatically; no idle shutdown. | user |
| 4 | Dependencies missing? | `start` fails fast and prints the exact install command. `kankan` never installs. | user |
| 5 | Git-ignored env files in new worktrees? | Project config lists env files; one missing in the worktree is read from the main checkout. Values go to the server process only: never copied, printed or stored in the registry. Without the setting, nothing extra is loaded. | user |
| 6 | Several apps in one repository? | One app, one port per worktree. Config or `--dir` picks the folder. Several named apps are a later version. | user |
| 7 | `start` with a healthy preview already running? | Succeeds, says it was already running, prints the same URL. | user |
| 8 | Deleted worktree with a running preview? | `list` flags it as orphaned; `cleanup` stops it and frees the port, after verifying that `kankan` started the process. No background job. | user |
| 9 | Where do project settings live? | Optional, committed `kankan.toml` at the repository root: start command, app folder, env file names, non-secret variables. Its command runs as the user's account, with the same trust as a package.json script. | user |
| 10 | May an agent stop another worktree's preview? | Without an ID, stop/restart act on the current worktree only. Another preview needs its explicit ID. There is no stop-all. | user |
| 11 | A server crashes? | Reported as crashed, with a pointer to the logs. Not restarted automatically; no supervisor process. | user |
| 12 | Where do agent instructions go? | A short marked section in `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md`. Text outside the markers is never touched. | user |
| 13 | Next.js project without `allowedDevOrigins`? | Start, and warn with the exact line to add. `kankan` never edits app files and never rewrites headers. | user |
| 14 | Apps for the final check? | Temporary sample repositories (Next.js, Vite, Flask, FastAPI), then daydreamer from two temporary worktrees, removed afterwards. The server already on port 3000 is left alone. | user |
| 15 | Tailscale not connected? | `start` fails before launching anything. `stop`, `list` and `logs` still work. | agent (flagged) |
| 16 | How do servers survive the terminal? | Started detached in their own session and process group. No launchd job, no daemon. | agent (flagged) |
| 17 | How is a process proven to be ours? | PID, process start time and process group must all match the registry before any signal. If that can't be proven, nothing is signalled and the user is told. | agent (flagged) |
| 18 | Readiness? | Wait up to 60 s (configurable) for an HTTP answer on 127.0.0.1. On failure stop what was started, show the last log lines, exit non-zero. | agent (flagged) |
| 19 | Server listening beyond 127.0.0.1? | Stop it and fail, because it would be reachable from the local network. | agent (flagged) |
| 20 | Logs? | Current and previous log per preview. Rotated on start; a log over 20 MB is trimmed by `start` and `cleanup`. | agent (flagged) |
| 21 | Output? | Human-readable text by default, `--json` on start, list and url. `url` prints only the URL. | agent (flagged) |
| 22 | Install layout? | A copy in `~/.local/share/kankan`, a launcher in `~/.local/bin/kankan`, state in `~/.local/state/kankan`. No sudo, and not linked to this checkout, so agents editing it can't break the installed CLI. | agent (flagged) |
| 23 | Dependencies? | Standard library only at runtime (Python 3.11+). pytest, ruff and mypy for development, in the project's `.venv`. | agent (flagged) |
| 24 | Main process gone, children still running: what proves they are ours? | All of these: in the recorded process group, run by this account, started no earlier than the preview, and working folder inside its worktree. Otherwise only reported. This adds to decision 17, which needs the main process. | user |
| 25 | May unattended sessions run `make live`? | Yes, exactly that command. | user |
| 26 | How does the daydreamer check run? | From two worktrees of a temporary clone, deleted afterwards. The real repository is never touched. Narrows decision 14. | user |
| 27 | Flask debug mode? | `flask run --debug --no-debugger`. The in-browser debugger can run code, and the whole tailnet can open a preview. | user |
| 28 | Create React App with `proxy`? | `start` fails and prints the `env` line that allows it. `kankan` never turns the hostname check off by itself. | user |
| 29 | Vite's hostname check? | Allow only this Mac's Tailscale name, through Vite's environment variable. | agent |
| 30 | Who checks Codex's sandbox? | The user, after installing. It doesn't block milestone 5. | user |
| 31 | Does the build install `kankan` for real? | No. The installer is tested in a temporary home; the user runs `./install.sh` after merging. | user |
| 32 | Which command starts a detected Vite project? | `node_modules/.bin/vite --host 127.0.0.1 --port <port> --strictPort` in the worktree's root, not `npm run dev`: the recorded process is then the server itself. Flags written in the project's `dev` script don't apply; a custom command (milestone 3) covers that. | agent (unattended) |
| 33 | When does `--json` (decision 21) arrive? | With the commands themselves, in milestone 1. Milestone 4 adds the columns it adds to `list`. | agent (unattended) |
| 34 | `start` with a running server whose Serve entry is gone or changed? | Gone: add it again, so that the printed URL works. Changed by someone else: fail, leave both alone and suggest `stop`. | agent (unattended) |
| 35 | `stop` can't remove the Serve entry? | The server is stopped, `stop` fails with the reason, and the record stays so that the next `stop` or `start` tries again. | agent (unattended) |
| 36 | When does Tailscale count as connected? | `BackendState` is `Running` and this Mac is `Online`. | agent (unattended) |
| 37 | A command for a worktree whose preview another command is changing? | It waits, says so on stderr, then acts on the result. A waiting `start` prints the URL of the server the first one started, or starts one if that failed. | agent (unattended) |
| 38 | What does "retry on another port, up to 3 times" count? | Three more ports after the first one, so four launches at most. | agent (unattended) |
| 39 | Which ports does the loopback check (decision 19) cover? | Every TCP port the server's process group listens on, not only the assigned one: any of them could be reached from the local network. | agent (unattended) |
| 40 | When can `restart` leave a preview stopped? | Only if the new server fails to start. Tailscale, the worktree and the cap are checked first, and the preview keeps its place under the cap. A stopped or crashed preview is started. | agent (unattended) |
| 41 | When does the cap's message suggest `cleanup`? | From milestone 4, when `cleanup` and the orphaned status exist. | agent (unattended) |
| 42 | An invalid `max_running`? | `start` and `restart` fail and name the file. No file, or no such setting, means 6. | agent (unattended) |
| 43 | Where do `dir`, `--dir` and env file paths start? | At the top of the worktree, where `kankan.toml` is. Links may lead from the worktree to the main checkout, but nowhere outside the repository. | agent (unattended) |
| 44 | How is a custom command run? | Directly, in the app folder, without a shell: the recorded process is then the server. `{port}` and `{host}` are replaced; other braces stay. `sh -c '...'` gives a shell. | agent (unattended) |
| 45 | Several env files with the same variable? | As the precedence says: any file in the worktree beats any file read from the main checkout. In the same place, the one listed later wins. | agent (unattended) |
| 46 | Which env file syntax? | `NAME=value`, `export`, comments, single and double quotes, quoted values over several lines. `${OTHER}` stays as written. A line that can't be read fails with its file and number, never its text. | agent (unattended) |
| 47 | A server prints an env file value and then fails? | The log lines that `start` prints show `***` instead, wherever a value, one of its lines, or its JSON or Python escape appears, however short. The log file is the server's own output and stays as it is. | agent (unattended) |
| 48 | What does `restart` read again? | `kankan.toml` and the env files, because their values are never stored. The command and app folder are the recorded ones. If any of it can't work, or the program or dependencies are missing, nothing is stopped. | agent (unattended) |
| 49 | Several frameworks in one app folder? | Always ambiguous, also Next.js with Vite for its tests: `start` fails and explains how to set the command. | agent (unattended) |
| 50 | Where is a Python app looked for? | Flask: `wsgi.py` or `app.py`, which `flask run` finds itself, then `main.py` and `app/__init__.py`. FastAPI: `main.py`, `app.py`, `api.py`, the same inside `app/`, and `app/__init__.py`; run by uvicorn with `--reload`. None or several: fail with guidance. | agent (unattended) |
| 51 | Where are dependencies looked for? | `node_modules`, `.venv` or `venv` in the app folder or above it, up to the top of the worktree. The nearest lockfile decides the install command. A custom command in a Node project needs `node_modules` too; in a Python project it isn't checked, because `uv run` installs by itself. Yarn Plug'n'Play has no such folder, so it needs a custom command. | agent (unattended) |
| 52 | How is a missing `allowedDevOrigins` noticed? | By asking the started server the way a page at the preview's URL would (403 means refused), not by reading next.config, which is a program. Also for custom commands. | agent (unattended) |
| 53 | Which answer on `ready_path` counts? | Any, an error page too, as for `/`. | agent (unattended) |
| 54 | A command that puts its server in the background? | `start` fails and names the PIDs, but signals nothing it can't prove (decisions 17 and 24), and tries no other port. A listener counts as such when it started after the launch and works in the worktree or in `/`; any other is another program, and the next port is tried. | agent (unattended) |
| 55 | `start` with a command or folder while a preview runs? | Prints the running preview's URL as decided in 7, with a warning that the new command was ignored. | agent (unattended) |
| 56 | Does a server open a browser on the Mac? | No: `BROWSER=none`, unless the project's settings say otherwise. | agent (unattended) |
| 57 | May the live tests install react-scripts? | Yes, 5.0.1, in temporary sample apps only. Milestone 3 isn't done until a live test has started a real Create React App project and opened it through its URL. | user |
| 58 | What does the `proxy` failure (decision 28) say is wrong? | That Create React App can't start on 127.0.0.1, not that it refuses the hostname: the live test showed that react-scripts 5.0.1 ends at once. The `env` line is the same. | agent (unattended) |
| 59 | How is a rebooted preview told from a crashed one? | Its process started before the oldest process on this Mac did. After a reboot nothing with its old PID or group number counts as ours, not even in its worktree. | agent (unattended) |
| 60 | When is a worktree orphaned? | Its folder is gone, or it isn't (the top of) a worktree, or its repository is there but no longer lists it. A repository that was moved or can't be opened doesn't count, nor does any other failure of Git or the file system, because `cleanup` acts on the answer. Orphaned goes before every other status, also when the server still runs; such a server counts towards the cap. | agent (unattended) |
| 61 | What is a preview's memory? | The resident memory of its whole process group; `list --json` gives bytes. Only `list` shows it. Nothing without a main process. | agent (unattended) |
| 62 | What does `cleanup` do with a crashed or rebooted preview? | The same as `stop`: end children that are proven ours, remove the Serve entry, record it as stopped. The preview and its logs stay. Also for a start that was killed before it had a process. | agent (unattended) |
| 63 | What if `cleanup` can't finish one preview? | It goes on with the others, reports the problem and exits with 1. That record stays for the next try. `--dry-run` reports processes that can't be proven ours in the same way. | agent (unattended) |
| 64 | What is a log over 20 MB trimmed to? | Its last 10 MB, from the start of a line, in the same file, because a running server keeps it open. `start` trims also when it finds the preview running. | agent (unattended) |
| 65 | Does `logs` show env file values? | No, they are masked as in decision 47. If the env files can't be read, or the worktree is gone, `logs` fails and names the log file instead. | agent (unattended) |
| 66 | What does `logs -f` do when the server is restarted or ends? | It goes on with the new server's log, until Ctrl-C, which is a success. A line is printed once it is whole. `logs` shows the current log; the previous one is a file next to it. | agent (unattended) |
| 67 | What does `--uninstall` leave? | The registry, logs, `~/.config/kankan` and the kept copies of the agent files. It says where the registry and logs are. An agent file that the installer made, and that holds nothing else, is deleted. | agent (unattended) |
| 68 | When does `--uninstall` refuse? | While the real registry has any preview that isn't recorded as stopped, so also a crashed one: its Serve entry would stay, with no `kankan` left to remove it. It prints the `kankan stop <id>` for each. | agent (unattended) |
| 69 | How are agent files backed up? | Once, as `<name>.before-kankan` next to the file, before the section is first added. That copy is never overwritten. | agent (unattended) |
| 70 | Something else is in the installer's place, or a marker is missing or doubled? | Install and uninstall fail before changing anything, and name the file. | agent (unattended) |
| 71 | How is the installer run? | With `./install.sh`, as the README says. `sh install.sh` does the same, also when the file isn't executable. | agent (unattended) |
| 72 | A worktree was deleted and another one made at its path, while its server still runs? | The old preview is orphaned (decision 60): `list` and `url` say so, `cleanup` removes it, and `start` ends the old server and launches one for the new worktree. Noticed by the folder being newer than the server. | agent (unattended) |
| 73 | What does `url` suggest for a stopped or crashed preview? | `kankan restart <id>`, because it keeps a command or folder given on the command line. `start` still works, as decision 2 says, but picks the command anew. | agent (unattended) |
| 74 | What is the tool called? | KanKan, from the Chinese 看看, chosen on 2026-12-27; it was `preview` until then. The command, `kankan.toml`, `KANKAN_STATE_DIR`, the markers and all folders have the new name. One managed server is still a preview. There is no `preview` alias and nothing is migrated, because it had never been installed. | user |
| 75 | A start was killed after it launched its server and before it recorded the PID? | `stop`, `cleanup`, `start` and `restart` name the process that listens on the recorded port, by the rule of decision 54, and signal nothing, because it can't be proven ours (decision 17). `stop` says that the start was cut off, not that it had ended. | agent |
| 76 | Does the cap's message suggest `cleanup` for a start that was cut off? | Yes, it names each one, because it takes up a place without a server on record. A start that is still in progress is only listed. | agent |
| 77 | What if `ps`, `lsof`, `git` or `tailscale` hangs or fails? | Each gets 20 seconds. After that, or when it fails, nothing is taken as known: `start` undoes itself and says why, and `stop`, `cleanup`, `start` and `restart` keep the record of a preview that they couldn't end for another try. With a Git that hangs, `list` shows the last known branch and calls nothing orphaned. | user (review of 2026-12-27), details by agent |

## Open questions

None.
