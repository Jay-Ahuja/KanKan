## Showing a running app: `preview`

<!-- Written by the installer of preview. Installing again replaces everything between the markers. -->

To let the user open the app you are working on, run `preview start` in its Git worktree and give them the HTTPS URL it prints. The URL opens on the user's own devices, and the server keeps running after your session ends. Don't start a dev server of your own for this.

- `preview start` is safe to repeat: with a server already running it prints the same URL. Code changes show up by themselves. After changing dependencies, env files or `preview.toml`, run `preview restart`. It keeps the command and folder of the first start: after changing `command` or `dir`, run `preview stop`, then `preview start`.
- After a crash or a restart of the Mac, `preview restart` starts it again with the same command and folder. `preview start` would forget a command given after `--`.
- When it fails, do what its message says. It never installs dependencies: run the install command it prints.
- If it doesn't recognise the project, give it the command: `preview start -- npm run dev -- --host {host} --port {port}`, or with `--hostname {host}` for Next.js. Type `{host}` and `{port}` as they are: `preview` fills in 127.0.0.1 and the port it picked. The server must listen there and nowhere else, and stay in the foreground. `preview.toml` in the repository can hold the command.
- `preview logs -n 50` shows the server's output, `preview url` the URL, and `preview list` every preview on this Mac.
- `preview stop` ends this worktree's preview, when the user no longer needs it. Other previews belong to other agents: don't stop one unless the user asks. If too many are running, show the user the list and let them choose.
- **Run `preview` outside the sandbox.** It writes to `~/.local/state/preview`, opens ports and talks to Tailscale. In Codex, request permission to run it outside the sandbox. "Can't open the registry" or a Tailscale error usually means it ran inside.
- Never run `tailscale serve` or Tailscale Funnel yourself: other services on this Mac depend on that configuration.
