# Glossary

One meaning per term. Code, UI copy, tests and docs all use these words. The grilling skill (via /callista:interview and /callista:bootstrap-project) adds terms as they settle; /callista:build and the reviewer keep names in line with them.

| Term | Means | Not to be confused with / avoid |
| ---- | ----- | ------------------------------- |
| KanKan | This tool. Its command, and its files and folders, are `kankan` | Not a preview, which is one server it manages |
| preview | One dev server managed by the CLI for one worktree, with its port and URL | Avoid "deployment", "instance" |
| worktree | A Git working folder, including the main checkout | Not the repository |
| main checkout | The repository's original working folder | Avoid "root repo" |
| Serve entry | The Tailscale Serve rule that makes one port reachable on the tailnet | Not Funnel, which is public and never used |
| stopped | Not running after `stop` or a reboot | Not crashed |
| crashed | Its process ended without `stop` | Not stopped |
| orphaned | Its worktree no longer exists, also when a new one has its path | Avoid "stale" |
| leftovers | What a crashed, rebooted or cut-off preview leaves: its Serve entry and child processes | Not an orphaned preview |
| previous log | The log of the server before the current one | Not the current log, which `logs` shows |
| app folder | The folder inside a worktree that the server runs in: its top, unless `dir` says otherwise | Not the worktree |
| custom command | A start command from `--` or `kankan.toml`, instead of a detected one | Avoid "script" |
| settings | What `kankan.toml` holds for one project | Not the machine settings in `~/.config/kankan/config.toml` |
| env file | A file of `NAME=value` lines named in `env_files`; its values are secrets | Not `env`, whose values are committed |
| agent file | `~/.claude/CLAUDE.md` or `~/.codex/AGENTS.md`: the user's instructions for all agents, with a marked section of ours | Not this project's own AGENTS.md |
| cap | The most previews allowed to run at once | Avoid "quota" |
