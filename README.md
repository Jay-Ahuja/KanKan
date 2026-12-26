<img src="assets/icon.svg" width="64" height="64" alt="">

# preview

A command-line tool for an always-on Mac. Coding agents working in separate Git worktrees use it to start dev servers and get back an HTTPS link that only devices on your Tailscale network can open.

**Status:** early. Only `preview list` works so far. The plan is in [docs/specs/01-preview-cli.md](docs/specs/01-preview-cli.md).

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
