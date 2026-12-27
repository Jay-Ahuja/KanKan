<img src="assets/icon.svg" width="64" height="64" alt="">

# KanKan

KanKan (看看, “take a look”) is a command-line tool for an always-on Mac. Coding agents working in separate Git worktrees use it to start dev servers and get back an HTTPS link that only devices on your Tailscale network can open.

The spec is [docs/specs/01-preview-cli.md](docs/specs/01-preview-cli.md).

## Install

Needs macOS, `python3` 3.11 or newer, Git, and Tailscale with HTTPS certificates turned on. From a checkout of this repository, without sudo:

```sh
./install.sh
```

Run it again to upgrade. It puts a copy in `~/.local/share/kankan` and the command in `~/.local/bin/kankan`, so later changes to the checkout don't affect it. It also adds a section between `<!-- kankan:start -->` and `<!-- kankan:end -->` to `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md`, which tells agents how to use `kankan`. Your other text there stays as it is, and the first time a copy of the file is kept next to it, as `<name>.before-kankan`.

`./install.sh --uninstall` removes the command, the copy and the sections. It refuses while previews are running. The registry and logs in `~/.local/state/kankan` stay, and so do the kept copies.

After installing, ask Codex to run `kankan list`: it must ask you for permission to run it outside its sandbox. Then open one preview on your phone and one on your laptop.

## Commands

| Command | What it does |
| ------- | ------------ |
| `kankan start` | Starts this worktree's dev server and prints its URL |
| `kankan url [id]` | Prints the URL of a running preview |
| `kankan list` | Shows every preview, with its status and memory |
| `kankan logs [id]` | Shows the last 100 lines of its server's output; `-n 20` changes the number, `-f` follows |
| `kankan stop [id]` | Stops this worktree's preview, or the one with this ID |
| `kankan restart [id]` | Stops it, then starts it with the same command |
| `kankan cleanup` | Removes previews whose worktree is gone, and what crashed ones left behind; `--dry-run` only prints it |

`start`, `url` and `list` take `--json`. Memory is in bytes there.

A preview is `running`, `starting`, `stopped`, `crashed` (its server ended by itself) or `orphaned` (its worktree is gone). After a restart of the Mac all are stopped. `kankan restart` starts a stopped or crashed one again with the same command; `kankan start` picks the command anew.

Logs are in `~/.local/state/kankan/logs`: the current one of each preview and, as `<id>.previous.log`, the one before. `start` and `cleanup` cut a log over 20 MB down to its last 10 MB.

## Projects

`kankan start` recognises Next.js, Vite, Create React App, Flask and FastAPI. It never installs anything: when dependencies are missing, it prints the command that installs them.

For anything else, give the command: `kankan start -- npm run dev -- --host {host} --port {port}` (Next.js calls it `--hostname`). `{port}` and `{host}` stand for the address the server must listen on, and it gets them as `PORT` and `HOST` too. The command is run directly, not by a shell. For `&&`, `$PORT` and the like, use `sh -c '...'`. It must keep the server in the foreground.

An optional `kankan.toml` at the top of the repository sets the same and more:

```toml
command = "npm run dev -- --host {host} --port {port}"
dir = "web"                  # the app's folder; also `kankan start --dir web`
env_files = [".env.local"]   # one missing in this worktree is read from the main checkout
env = { LOG_LEVEL = "debug" } # not for secrets: this file is committed
ready_path = "/health"       # any answer from here means the server is ready
ready_timeout = 90           # seconds; 60 by default
```

- Values from env files go to the server only. They are never stored, and are replaced by `***` in the log lines that `logs` and a failed start print. The log file itself is left as it is.
- Values are used as written: `${OTHER}` isn't replaced.
- From high to low, these win: `PORT` and `HOST` from `kankan`, `env`, env files in the worktree, env files in the main checkout, the shell's environment.
- `restart` keeps the command and folder that `start` used, and reads the other settings again.

Next.js refuses live reload through a preview's URL until its config allows it. `start` then prints the line to add.

At most 6 previews run at once. To change that, put `max_running = 8` in `~/.config/kankan/config.toml`.

## Development

Needs macOS and Python 3.13.

| Command | What it does |
| ------- | ------------ |
| `make install` | Creates `.venv` and turns on the pre-commit check |
| `make seed` | Adds sample previews to a development registry in `.kankan-dev` |
| `make run ARGS="list"` | Runs the command from source on that registry |
| `make check` | Format, lint, types and unit tests |
| `make e2e` | Builds the command and tests the built copy |
| `make live` | Checks against the real Tailscale on this Mac. Needs the internet, and a checkout of daydreamer in `~/.t3/projects` |

Built with https://github.com/Jay-Ahuja/callista
