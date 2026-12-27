<p align="center">
  <img src="assets/banner.svg" alt="KanKan. Take a look at every worktree." width="100%">
</p>

<h3 align="center">Start a dev server in any Git worktree. Open it on your phone.</h3>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#commands">Commands</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#privacy">Privacy</a> ·
  <a href="#development">Development</a>
</p>

You have a Mac that is always on, and coding agents working on it in separate Git worktrees. You want to see what each of them is building, from wherever you are.

**KanKan gives every worktree its own private link.** An agent runs `kankan start`, the dev server comes up, and you get an HTTPS URL that opens only on your own [Tailscale](https://tailscale.com) network. The server keeps running after the terminal or the agent is gone.

<p align="center">
  <img src="assets/how-it-works.svg" alt="In two worktrees, kankan start prints an HTTPS link. A laptop and a phone each have one of the links open." width="100%">
</p>

- **One command.** It finds the framework, picks a free port, waits until the server answers and prints the link.
- **Many at once.** Agents can start previews at the same moment without getting in each other's way.
- **Private.** Servers listen on the Mac itself only. Tailscale brings them to your devices, never to the public internet.
- **Live.** Next.js, Vite and Create React App pages reload on your phone when the code changes.
- **Made for agents.** The installer tells Claude Code and Codex how to use it, and there is `--json` for scripts.
- **Nothing extra.** Plain Python, no packages to install, no background service of its own.

> 看看 (*kànkan*) is Chinese for “take a look”. The character 看 is a hand above an eye, which is what the kraken is doing.

## Install

You need:

- macOS with Git and `python3` 3.11 or newer
- [Tailscale](https://tailscale.com/download), connected, with [HTTPS certificates](https://tailscale.com/kb/1153/enabling-https) turned on
- Tailscale on the phone or laptop you want to look from

```sh
git clone https://github.com/Jay-Ahuja/KanKan.git
cd KanKan
./install.sh
```

No sudo. To upgrade, run `git pull` and `./install.sh` again.

<details>
<summary><b>What the installer changes, and how to uninstall</b></summary>

<br>

| Where | What |
| ----- | ---- |
| `~/.local/bin/kankan` | The command |
| `~/.local/share/kankan` | Its own copy of the code, so later changes to the checkout don't affect it |
| `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md` | A section between `<!-- kankan:start -->` and `<!-- kankan:end -->` that tells agents how to use `kankan` |

The rest of those two files stays as it is. The first time, a copy of each is kept next to it as `<name>.before-kankan`.

To uninstall:

```sh
./install.sh --uninstall
```

That removes the command, the copy and the sections. It refuses while previews are running. The registry and logs in `~/.local/state/kankan` stay, and so do the `.before-kankan` copies.

</details>

## Quick start

In a worktree of a project whose dependencies are installed:

```console
$ kankan start
shop-new-checkout-237b is running.
https://mac-mini.tail1234.ts.net:3001
```

Open the link on any device in your Tailscale network. Running `kankan start` again is safe: it prints the same link.

See everything that is up, from anywhere on the Mac:

```console
$ kankan list
ID                      REPOSITORY   BRANCH        STATUS   PORT  URL                                    MEMORY  WORKTREE
shop-main-aa8c          shop         main          running  3000  https://mac-mini.tail1234.ts.net:3000  142 MB  /Users/you/projects/shop
shop-new-checkout-237b  shop         new-checkout  running  3001  https://mac-mini.tail1234.ts.net:3001  138 MB  /Users/you/worktrees/new-checkout
reports-api-main-ef20   reports-api  main          stopped  3002  -                                      -       /Users/you/projects/reports-api
```

When you're done, run `kankan stop`.

### With an agent

Ask Claude Code or Codex to “show me the app”. The installed instructions tell it to run `kankan start` and give you the link.

Codex has to run `kankan` outside its sandbox. Check that once after installing: ask it to run `kankan list`, and it must ask you for permission.

## Commands

| Command | What it does |
| ------- | ------------ |
| `kankan start` | Starts this worktree's dev server and prints its URL |
| `kankan url [id]` | Prints the URL of a running preview |
| `kankan list` | Shows every preview, with its status and memory |
| `kankan logs [id]` | Shows the last 100 lines of the server's output. `-n 20` changes the number, `-f` follows |
| `kankan stop [id]` | Stops this worktree's preview, or the one with this ID |
| `kankan restart [id]` | Stops it, then starts it with the same command |
| `kankan cleanup` | Removes previews whose worktree is gone, and what crashed ones left behind. `--dry-run` only prints it |

`start`, `url` and `list` take `--json`. Memory is in bytes there.

<details>
<summary><b>What each status means</b></summary>

<br>

| Status | Meaning | What to do |
| ------ | ------- | ---------- |
| `running` | The server answers at its URL | Take a look |
| `starting` | The server hasn't answered yet | `kankan start` waits for it and prints the URL |
| `stopped` | Ended by `kankan stop` or a restart of the Mac | `kankan restart` |
| `crashed` | The server ended by itself | `kankan logs`, then `kankan restart` |
| `orphaned` | Its worktree is gone | `kankan cleanup` |

`restart` keeps the command and folder of the last start. `start` picks them anew.

</details>

<details>
<summary><b>Where the logs are</b></summary>

<br>

In `~/.local/state/kankan/logs`: the current log of each preview and, as `<id>.previous.log`, the one before. `start` and `cleanup` cut a log over 20 MB down to its last 10 MB.

</details>

## Frameworks

These work without any setup:

**Next.js** · **Vite** · **Create React App** · **Flask** · **FastAPI**

KanKan never installs dependencies. When they are missing, it prints the command that installs them. Next.js refuses live reload through the link until its config allows it, and `start` then prints the line to add.

For anything else, give the command:

```sh
kankan start -- npm run dev -- --host {host} --port {port}
```

Type `{host}` and `{port}` as they are: KanKan fills in the address the server must listen on. The server also gets them as `HOST` and `PORT`.

- Keep the server in the foreground.
- The command is run directly, not by a shell. For `&&`, `$PORT` and the like, use `sh -c '...'`.

## Configuration

Everything here is optional. Put a `kankan.toml` at the top of the repository to set how a project starts:

```toml
command = "npm run dev -- --host {host} --port {port}"
dir = "web"                    # the app's folder; also `kankan start --dir web`
env_files = [".env.local"]     # one missing in this worktree is read from the main checkout
env = { LOG_LEVEL = "debug" }  # not for secrets: this file is committed
ready_path = "/health"         # any answer from here means the server is ready
ready_timeout = 90             # seconds; 60 by default
```

At most 6 previews run at once. To change that for the whole Mac, edit `~/.config/kankan/config.toml`:

```toml
max_running = 8
```

<details>
<summary><b>How variables and env files work</b></summary>

<br>

When a variable is set in several places, the first of these wins:

1. `PORT` and `HOST` from KanKan
2. `env` in `kankan.toml`
3. Env files in the worktree
4. Env files in the main checkout
5. The shell's environment

Values are used as written: `${OTHER}` isn't replaced. `restart` reads all of these again, but keeps the command and folder of the last start.

</details>

## Privacy

- **Your network only.** URLs go through [Tailscale Serve](https://tailscale.com/kb/1312/serve). KanKan never uses Funnel, Tailscale's public option, and leaves your other Serve entries alone.
- **No side doors.** `start` stops a server that listens on more than `127.0.0.1`, because others on the local network could reach it.
- **No login of its own.** Anyone your Tailscale access rules let reach the Mac can open a preview. Keep that in mind if you share your network.
- **Env files stay out of sight.** Their values go to the server only, are never stored, and show as `***` in what `kankan logs` prints. The log file itself isn't masked.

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

How it works inside is in [docs/architecture.md](docs/architecture.md), and why in [the spec](docs/specs/01-preview-cli.md).

<br>

<p align="center">
  <img src="assets/icon.svg" alt="" width="56">
</p>

<p align="center">
  Built with <a href="https://github.com/Jay-Ahuja/callista">Callista</a>
</p>
