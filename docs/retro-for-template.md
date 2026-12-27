# Retro notes for the template

Fixes that every app built from the template would want. Each section is one retro.

## 2026-12-27: KanKan, all five milestones, the rename and the first install

Applied: https://github.com/Jay-Ahuja/callista/pull/28 (all but the reviewers' scratch folder in fix 5, which needs its own decision)

Template version: 4.1.0, with `/build-spec` from the Unreleased part. A Python command-line tool, built unattended. Already fixed in the template, so not listed: the refused `chmod` that cost milestone 5 two tries, and the package that the spec didn't approve in milestone 3.

### 1. State that others change too, and work that stops halfway

- **What happened:** reviewers found the same kind of mistake in four of five milestones. A `start` could replace, then delete, someone else's Tailscale entry, and TERM skipped its undo (milestone 1). An interruption while a server was being ended left the work half done (2). A repository that couldn't be read counted as deleted, so `cleanup` could stop a healthy server (4). An edit to `~/.claude/CLAUDE.md` made while the installer ran was overwritten (5).
- **Evidence:** fix commits 7b5c3aa, d443158, 7603767 and f7d697c. Each cost a fix cycle after the review.
- **Root cause:** no rule covers state that the app shares with others.
- **Existing rule checked:** `.claude/rules/backend.md`, first paragraph. It covers only the app's own flags and timestamps.
- **Change:** in `backend.md`, after that paragraph, add: "**State that others change too** (a config file, a system setting, a process): check it again right before acting, and act only on a clear yes. "Can't tell" is never "gone" or "free". For work in several steps, say what is left if it stops between any two, and test an interruption at each."

### 2. Masked secrets

- **What happened:** hiding env file values in log output took three fixes. Values got through escaped, split over lines, overlapping another value, and cut in half by a trim.
- **Evidence:** 0fbba6b, dcd8339, 7603767.
- **Root cause:** the rule says that secrets stay out of logs, not how to test it when output is masked.
- **Existing rule checked:** `backend.md`, last paragraph: "Keep secrets in env vars and out of logs."
- **Change:** extend it with: "Where output is masked, test a secret that is escaped, split over lines or reads, cut by a trim, and overlapping another."

### 3. A flaky test with a known cause was only written down

- **What happened:** the final review session found why a test failed by chance (it read a PID file that existed but was still empty), wrote the cause and the one-line fix in progress.md, and left it because the reviewer hadn't raised it. It failed again the next day, during unrelated work.
- **Evidence:** noted in 65f8f1f, fixed in 353b454.
- **Root cause:** the rule asks for deterministic tests, not what to do with one that turns out not to be.
- **Existing rule checked:** `.claude/rules/testing.md`, first line.
- **Change:** replace "Keep tests deterministic; never weaken an assertion to make it pass." with "Keep tests deterministic: fix one that fails by chance as soon as its cause is known, never just note it. When waiting for a file, wait for its content. Never weaken an assertion to make it pass." The file is near its word cap, so shorten something else by about 25 words without losing an instruction.

### 4. progress.md recorded things that weren't true

- **What happened:** milestone 3 recorded an e2e result before that run had finished; its reviewer caught it. "Nothing has been pushed" stayed after the push. After the user installed the tool outside a skill, Next step still said to install it, and the user had to ask for the update.
- **Evidence:** milestone 3's review, finding 3; f23eebe; 6351b90.
- **Root cause:** `/build` step 5 says where a test count comes from, not that the run must have ended, and nothing says to leave out what Git already shows.
- **Existing rule checked:** `/build` step 5, "any test count you write down comes from the runner". AGENTS.md is at its word cap, so the change belongs in the skill.
- **Change:** sharpen that line: "any result you write down comes from a run that has finished, and a test count from the runner's own summary, never from memory; leave out what Git shows (pushed, merged), because nobody updates it". In `/handoff`, also check that no Next step has already been done outside a skill.

### 5. Unattended sessions couldn't run one test file, and reviewers couldn't run probes

- **What happened:** `.venv/bin/pytest tests/unit/test_status.py -q` and three runs like it were refused, although test-first work needs exactly that. The reviewers of milestones 3 and 5 were refused their scratch scripts in `/tmp`, so those findings came from reading only.
- **Evidence:** the "Refused" lists in the run's report, and the reviews of milestones 3 and 5, which say that nothing was reproduced.
- **Root cause:** `bootstrap-project` step 6 allows the listed commands, and the command for one test file isn't one of them. The reviewer's instructions allow scripts in `/tmp`, but an unattended session's permissions don't.
- **Existing rule checked:** `bootstrap-project` step 6, `/build-spec`'s "Allowed commands, with Claude Code", and `agents/reviewer.md`.
- **Change:**
  - `bootstrap-project` step 6: list the command that runs a single test file under Commands, and allow it too.
  - `/build-spec`, "Allowed commands": name that command among those a session needs.
  - Reviewer probes: give an unattended session a scratch folder that it may write to and run scripts from. How is open, because it changes `scripts/build-spec.mjs` and what a session is allowed to do. If that is too much for one fix, skip it and say so.
