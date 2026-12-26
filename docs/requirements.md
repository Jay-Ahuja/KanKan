# Requirements

Status: approved. Source of truth: docs/specs/01-preview-cli.md

## Goals

- An agent in any Git worktree runs `preview start` and gets an HTTPS URL that opens only on the user's tailnet.
- Many worktrees can run previews at once without affecting each other.

## Non-goals

- Several named apps per worktree
- Restore after reboot, automatic crash restart, idle shutdown, scheduled cleanup
- Installing dependencies or editing app files
- Production builds, public access, Tailscale Funnel, a web dashboard

## Acceptance criteria

- [x] AC1: `start` in a Vite worktree returns an HTTPS URL that loads the page, and the server outlives the terminal that started it [e2e]
- [x] AC2: `stop` ends the whole process group and removes only its own Serve entry [e2e]
- [x] AC3: 20 simultaneous allocations give 20 different ports, skipping busy, registered and Serve-configured ones [unit]
- [x] AC4: Two simultaneous starts in one worktree give one server and one URL [e2e]
- [x] AC5: At the cap, `start` fails, lists what is running and stops nothing [unit]
- [x] AC6: A reused PID or a start-time mismatch is never signalled [unit]
- [x] AC7: A failed or timed-out start leaves no process, Serve entry or running record [e2e]
- [x] AC8: A server listening beyond 127.0.0.1 is stopped and `start` fails [e2e]
- [ ] AC9: Each listed framework is detected with the right command; ambiguous or unknown projects fail with guidance [unit]
- [ ] AC10: Next.js, Vite, Flask and FastAPI sample apps each load through their URL [e2e]
- [ ] AC11: Missing dependencies produce the right install command for the lockfile [unit]
- [ ] AC12: `preview.toml` settings apply; env files fall back to the main checkout; values never appear in output or the registry [unit]
- [ ] AC13: A Next.js project without the needed `allowedDevOrigins` gets the exact line; with it, live reload works through the URL [e2e]
- [ ] AC14: `list` reports running, stopped, crashed and orphaned correctly [unit]
- [ ] AC15: `cleanup` removes orphans and leftovers, and leaves healthy previews and unrelated processes alone; `--dry-run` changes nothing [e2e]
- [ ] AC16: `logs` shows and follows output, and logs stay within their limits [unit]
- [x] AC17: Without an ID, stop and restart touch only the current worktree's preview [unit]
- [x] AC18: With Tailscale disconnected, `start` launches nothing [unit]
- [ ] AC19: Install, reinstall and uninstall work without sudo and keep other text in the agent files [unit]
- [ ] AC20: Two worktrees run together, both URLs work, and stopping one leaves the other working: sample apps, then daydreamer [e2e]
- [ ] AC21: The Serve entries on 443 and 10443 are identical before and after the full test run, and Funnel is off [e2e]
