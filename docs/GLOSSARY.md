# Glossary

One meaning per term. Code, UI copy, tests and docs all use these words. The grilling skill (via /callista:interview and /callista:bootstrap-project) adds terms as they settle; /callista:build and the reviewer keep names in line with them.

| Term | Means | Not to be confused with / avoid |
| ---- | ----- | ------------------------------- |
| preview | One dev server managed by the CLI for one worktree, with its port and URL | Avoid "deployment", "instance" |
| worktree | A Git working folder, including the main checkout | Not the repository |
| main checkout | The repository's original working folder | Avoid "root repo" |
| Serve entry | The Tailscale Serve rule that makes one port reachable on the tailnet | Not Funnel, which is public and never used |
| stopped | Not running after `stop` or a reboot | Not crashed |
| crashed | Its process ended without `stop` | Not stopped |
| orphaned | Its worktree no longer exists | Avoid "stale" |
| cap | The most previews allowed to run at once | Avoid "quota" |
