# Architecture review, 2026-12-27

At `0c95fc7`, after milestone 5, the rename to KanKan and three small fixes. First run. Everything in `src/` and `scripts/` was read (about 3,000 lines), and the claims below that say "measured" were tried.

**In short:** the code is in good shape. Most modules are deep: `registry`, `locks`, `logs`, `tailscale`, `frameworks` and `settings` each hide a lot behind a few functions, and nothing outside them knows their internals. Glossary terms are used throughout. The cost has gathered in one file, `previews.py`: 734 lines, 50 functions and classes, and touched by 16 of the 20 commits to `src/`.

All milestones of the spec are built and no new one is planned, so payoff is ranked by what can go wrong in daily use and by which code the latest fixes kept touching.

## Overview

| # | Opportunity | Payoff | Cost | Risk |
| - | ----------- | ------ | ---- | ---- |
| 1 | One runner for `ps`, `lsof`, `git` and `tailscale`, with a time limit and a check for failure | High: removes a hang that Ctrl-C can't end, and a false error message | Small: 4 files, about 80 lines | Low |
| 2 | One home for a preview's status: `status.py` | High: two of today's fixes came from one rule that is spread over five places | Medium: 4 files, about 150 lines, mostly moved | Low |
| 3 | One way to say what was done when a command is interrupted | Medium: `stop` stops being silent about what it did | Small: 3 files, about 50 lines | Low |
| 4 | Move the launch of a server out of `previews.py`: `server.py` | Medium: the most-changed file halves, with 2 | Medium: 1 new file, about 200 lines moved | Medium: the undo of a failed start |

**Done on 2026-12-27:** 1 (`programs.py`), and 2, as `statuses.py`, because `status` is a common variable name.

Suggested order: 1, 3, 2, 4. Number 4 is only worth it before the next change to how servers start.

## 1. One runner for outside programs

**Problem.** Six places run another program, and only the one in `tailscale.py:124` has a time limit and checks the result.

- **No time limit** for `git` (`git.py:107`), `ps` (`processes.py:68`) or `lsof` (`processes.py:166`, `185`, `206`).
  - Measured: with a `git` that hangs for 15 seconds, `kankan list` takes 15 seconds. Nothing bounds it.
  - Measured: Ctrl-C while `end` waits for `lsof` acts only when `lsof` is done, because `uninterrupted` holds it back (`previews.py:583`). If `lsof` never returns, neither Ctrl-C nor TERM ends `kankan stop`. Its worktree's lock stays held, so other commands for that worktree wait too. A network drive that went away is a known cause of a hanging `lsof`.
- **Failure isn't noticed** in the three `lsof` calls. `lsof` ends with 1 both when it finds nothing and when it fails; only its stderr tells them apart. Measured: when `lsof` fails, the check of a new server says "Another program answered on 127.0.0.1:3000". `start` then undoes itself, so a healthy server is ended for a false reason. This breaks the rule in `.claude/rules/backend.md` that "can't tell" is never "gone" or "free".

**Shape.** A small module, `programs.py`:

```python
def run(command: Sequence[str], env: Mapping[str, str] | None = None) -> CompletedProcess[str]:
    """Run another program and wait for it, but not for ever. Fails if it is missing or too slow."""
```

`tailscale._run` and `git._run` keep their own reading of the result. The three `lsof` calls go through one `_lsof(*selection)` in `processes.py`, which reads the fields and fails when stderr isn't empty.

**Payoff.** No command can hang without end, every "can't tell" becomes an error, and the next program that is added gets both for free.

**Cost and risk.** `programs.py`, `git.py`, `processes.py`, `tailscale.py`. Four things need care: a program that is stuck in the system itself can't be killed, so `run` must stop waiting for it as well; `is_gone` must answer "no" when Git is too slow, because `cleanup` removes previews on a "yes"; `end` must keep its record when `ps` or `lsof` is too slow, as it does for other failures; and `end_group` must not take a `ps` that is too slow after TERM for a server that has ended.

**Verify.** Existing: `test_processes.py`, `test_tailscale.py`, `test_status.py`, `test_cleanup.py`, all e2e. New: a hanging `git` on the `PATH` for `list` and `cleanup` (keeps the preview), and a hanging and a failing `lsof` for `start` and `stop`. Then `make live`.

## 2. One home for a preview's status

**Problem.** What a preview's status is, and what follows from it, is worked out in several places with plain strings.

- "This start was cut off", meaning `starting` without a PID, is decided in `previews.py:194`, `363`, `425` and `630`, and in `cleanup.py:52`. Whether it is a start in progress needs the lock as well, which two comments explain (`previews.py:124`, `cleanup.py:53`) and only the cap's message checks (`_was_cut_off`, `previews.py:358`). Two fixes today, `cbc6e77` and `0c95fc7`, were this rule missing in one more place.
- The stored state (3 values), the status (5) and `Stopped.was` (4, a different set) are all `str`, so mypy can't catch a wrong or forgotten one. `cleanup.py:50` tells "ended by a reboot" from "stopped" by comparing the two.
- `look` can't say "cut off", so `list` and `url` still call such a preview `starting`, and the README says of that status that `kankan start` waits for it.

**Shape.** `status.py`, which only reads and never changes anything:

```python
Status = Literal["starting", "running", "stopped", "crashed", "orphaned"]

def look(previews: Sequence[Preview]) -> list[Seen]: ...
def counts(previews: Sequence[Preview]) -> list[Preview]:   # those that take up a place under the cap
def was_cut_off(registry: Registry, preview: Preview) -> bool: ...
```

`Preview` gets a property `has_server` for "a PID is on record". `look`, `_states`, `_alive`, `_is_replaced` and `_current_branch` move there unchanged.

**Payoff.** The next command or message about a status asks one module. A new status is one change that mypy follows to every place that must handle it.

**Cost and risk.** `status.py`, `previews.py`, `cleanup.py`, `cli.py`. Mostly moved code. Behaviour stays the same. Showing "cut off" in `list` would be a change to the output that agents read, and needs your decision first.

**Verify.** Existing: `test_status.py`, `test_many_agents.py`, `test_cleanup.py`, `test_previews.py`, all e2e. No new behaviour, so no new tests except for `has_server`.

## 3. One way to say what was done when interrupted

**Problem.** Three commands end servers, and each reports an interruption differently: `start` and `restart` add notes to the exception, `cleanup` fills a `Report` that its caller passes in, and `stop` does nothing. Measured: `kankan stop` that gets Ctrl-C prints only "Interrupted.", and one that gets TERM prints nothing at all, although both did stop the preview. An agent whose time limit sends TERM can't tell.

`_signals_as_interrupts` is also put around each command by hand (`cli.py:129`, `141`, `244`). `stop` is the one that was forgotten.

**Shape.** `main` puts it around every command that changes something, from one list. `end` returns a small result instead of a pair, and `stop` prints it even when interrupted, as `_cleanup` does. `check_end` then no longer needs its unused `_registry` parameter (`previews.py:613`), which is there only to look like `end`.

**Payoff.** The last known gap in docs/progress.md is closed, and a new command can't forget it.

**Cost and risk.** `cli.py`, `previews.py`, `cleanup.py`. Exit codes stay 130 for an interruption; for TERM, `stop` changes from being ended by the signal to 130, like `start` already does. `logs -f` must stay out of the list: it treats Ctrl-C as a success.

**Verify.** Existing: `test_a_cleanup_that_is_ended_says_what_it_did` and the interruption tests in `test_many_agents.py`. New: the same e2e test for `stop`, with INT, TERM and HUP.

## 4. Move the launch of a server out of `previews.py`

**Problem.** `previews.py` does three jobs: deciding (locks, cap, ports, records), looking (number 2), and launching one server and proving that it works (`_launch` to `_last_lines`, about 200 lines: the environment, waiting for an answer, who listens, the Next.js question, the last log lines). `_launch` alone holds launching, recording, checking and undoing. Tests reach its parts through private names: `_check_listeners`, `_answer`, `_wait_until_ready` and `_launch`.

**Shape.** `server.py`, which knows nothing of the registry or the cap:

```python
def launch(command, folder, environment, port, log, tailnet) -> Running   # process and identity
def prove(running, plan) -> str | None   # answers, listens where it should; returns a warning
```

`previews._launch` keeps the order of the steps, the records and the undo.

**Payoff.** With number 2, `previews.py` drops to about 400 lines, all about what is recorded and when. How a server is started and checked can change without touching that.

**Cost and risk.** The undo depends on what was done so far (whether a PID is on record, whether the exit code was collected). That order must not change. Do it as moves only, with no other edits.

**Verify.** All of `test_previews.py`, `test_many_agents.py` and `test_project_settings.py`, all e2e, and `make live`, because the proof with real frameworks is there.

## Looked at and left alone

- **`frameworks.py` and `settings.py`** are long, but each has one job and four or fewer functions that others use.
- **"Can't be proven … left alone … end it yourself"** is written three times (`previews.py:538`, `636`, `processes.py:119`). Each says something different around it; number 2 would bring two of them together.
- **`started_at`** is written and never read. The spec asks for it, and it costs nothing.
- **`_unrecorded_server`** compares with `created_at`, the first start of the preview, not the one that was cut off. The port was free when it was reserved, so this matters only for a program that took it afterwards, and the message says "probably".
- **Fixture helpers** `running` (unit) and `alive` (e2e) do the same in two ways. The e2e one deliberately doesn't use the code under test.
- **Test gaps:** none found in important logic beyond the hanging and failing programs of number 1.
