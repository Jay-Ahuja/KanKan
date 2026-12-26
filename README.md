<img src="assets/icon.svg" width="64" height="64" alt="">

# preview

A command-line tool for an always-on Mac. Coding agents working in separate Git worktrees use it to start dev servers and get back an HTTPS link that only devices on your Tailscale network can open.

**Status:** early. It starts Vite projects only, and there is no installer yet. The plan is in [docs/specs/01-preview-cli.md](docs/specs/01-preview-cli.md).

| Command | What it does |
| ------- | ------------ |
| `preview start` | Starts this worktree's dev server and prints its URL |
| `preview url [id]` | Prints the URL of a running preview |
| `preview list` | Shows every preview |
| `preview stop [id]` | Stops this worktree's preview, or the one with this ID |
| `preview restart [id]` | Stops it, then starts it with the same command |

`start`, `url` and `list` take `--json`.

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
