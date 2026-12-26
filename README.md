<img src="assets/icon.svg" width="64" height="64" alt="">

# preview

A command-line tool for an always-on Mac. Coding agents working in separate Git worktrees use it to start dev servers and get back an HTTPS link that only devices on your Tailscale network can open.

**Status:** early. There is no installer, `logs` or `cleanup` yet. The plan is in [docs/specs/01-preview-cli.md](docs/specs/01-preview-cli.md).

| Command | What it does |
| ------- | ------------ |
| `preview start` | Starts this worktree's dev server and prints its URL |
| `preview url [id]` | Prints the URL of a running preview |
| `preview list` | Shows every preview |
| `preview stop [id]` | Stops this worktree's preview, or the one with this ID |
| `preview restart [id]` | Stops it, then starts it with the same command |

`start`, `url` and `list` take `--json`.

## Projects

`preview start` recognises Next.js, Vite, Create React App, Flask and FastAPI. It never installs anything: when dependencies are missing, it prints the command that installs them.

For anything else, give the command: `preview start -- npm run dev -- --port {port}`. `{port}` and `{host}` stand for the address the server must listen on, and it gets them as `PORT` and `HOST` too. The command is run directly, not by a shell. For `&&`, `$PORT` and the like, use `sh -c '...'`. It must keep the server in the foreground.

An optional `preview.toml` at the top of the repository sets the same and more:

```toml
command = "npm run dev -- --port {port}"
dir = "web"                  # the app's folder; also `preview start --dir web`
env_files = [".env.local"]   # one missing in this worktree is read from the main checkout
env = { LOG_LEVEL = "debug" } # not for secrets: this file is committed
ready_path = "/health"       # any answer from here means the server is ready
ready_timeout = 90           # seconds; 60 by default
```

- Values from env files go to the server only. They are never stored, and are replaced by `***` in the log lines that a failed start prints. The server's own log is left as it is.
- Values are used as written: `${OTHER}` isn't replaced.
- From high to low, these win: `PORT` and `HOST` from `preview`, `env`, env files in the worktree, env files in the main checkout, the shell's environment.
- `restart` keeps the command and folder that `start` used, and reads the other settings again.

Next.js refuses live reload through a preview's URL until its config allows it. `start` then prints the line to add.

At most 6 previews run at once. To change that, put `max_running = 8` in `~/.config/preview/config.toml`.

## Development

Needs macOS and Python 3.13.

| Command | What it does |
| ------- | ------------ |
| `make install` | Creates `.venv` and turns on the pre-commit check |
| `make seed` | Adds sample previews to a development registry in `.preview-dev` |
| `make run ARGS="list"` | Runs the command from source on that registry |
| `make check` | Format, lint, types and unit tests |
| `make e2e` | Builds the command and tests the built copy |
| `make live` | Checks against the real Tailscale on this Mac |

Built with https://github.com/Jay-Ahuja/callista
