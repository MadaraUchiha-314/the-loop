---
type: testing-plan
phase: test-planning
workItem: "issue-569"
status: draft
approvedBy: []
overrides: {}
---

# Testing plan: concurrent spawns for one repository race on the shared clone

> Derived from [`bugfix.md`](bugfix.md) and [`design.md`](design.md), before
> `tasks.md`. Completed at the `verification` node.
>
> **This file is executable content.** Review it like code. It needs no
> credentials.

## The short version

Unit tests against real git and local repositories carry the whole proof. Two
tests matter most: concurrent callers produce exactly one clone (red on today's
code), and a clone in the reported broken state is repaired with its worktree
intact. Abuse-case tests cover the lock timeout, the failed clone and the
staging directory. The full test suite proves nothing else moved. No service,
network or credential is needed. Check that T8's cases match the three abuse
cases in `design.md` § Security design.

## Test matrix

| # | Type | Applies? | Scope / what it proves | Where it runs |
|---|------|----------|------------------------|---------------|
| T1 | Unit | yes | The guarded clone path in `cli/the_loop/workspace.py`: one clone under concurrency, staged clone and rename, validity check, repair, empty origin, both strategies | `cd cli && uv run python -m pytest -q tests/test_workspace.py` |
| T2 | Integration (scenario) | n/a — the dispatcher's view of the workspace is unchanged; its existing scenario tests run in T12 | | |
| T3 | Contract (OpenAPI / GraphQL SDL) | n/a — no API or schema change | | |
| T4 | End-to-end | n/a — reproducing through a live poller needs three armed issues on a real repository; T1's concurrency test exercises the same call with real git | | |
| T5 | UI / visual | n/a — no user-facing surface | | |
| T6 | Snapshot | n/a — no rendered output changes | | |
| T7 | Performance / load | n/a — the lock adds one file open per spawn; waiters queue behind a fetch that already ran per spawn | | |
| T8 | Security / abuse case | yes | The three abuse cases: files only inside the root, delete only our own staging, bounded wait and no stale lock | `cd cli && uv run python -m pytest -q tests/test_workspace.py -k "lock or staging or repair or outside"` |
| T9 | Accessibility | n/a — no user-facing surface | | |
| T10 | Migration / upgrade | yes | A clone broken before the fix (the reported state) is repaired by the first call after upgrade | covered by T1's repair test |
| T11 | Manual exploratory | n/a — the failure and the repair are both reproduced by automated tests | | |
| T12 | Regression (full suite + lint) | yes | Requirement 4: existing workspace and dispatcher behaviour unchanged | `make check && make test` |

## Scenarios & requirement trace

| Row | Requirement(s) | Scenario / case |
|-----|----------------|-----------------|
| T1 | R1.1, R1.2, R1.5 | several threads call `ensure_clone` for one repository behind a barrier: one `git clone` runs, all get a clone whose HEAD resolves (red before the fix) |
| T1 | R1.3 | a held lock on repository A does not delay `ensure_clone` for repository B |
| T1 | R2.1, R2.2 | a clone of a bad URL raises, leaves no destination and no staging directory |
| T1 | R2.3 | a staging directory left by a dead process does not stop the next clone |
| T1 | R2.4, R3.1 | the same two cases through `ensure_workitem_clone`; a per-work-item clone on an unborn branch is left as it is |
| T1, T10 | R3.1, R3.2, R3.3, R3.5 | a clone with HEAD at `refs/heads/.invalid`, no local branches and one worktree holding a commit and an uncommitted file: after `ensure_clone` HEAD resolves, a warning is logged, the worktree's branch, commit and file are unchanged |
| T1 | R3.4 | a broken clone whose origin is unreachable raises and is left as it was |
| T1 | design: empty origin | a clone of an empty repository is accepted on the second call |
| T8 | R1.4, abuse 3 | with the lock held, a second caller raises `WorkspaceError` after its timeout; a lock file left by a finished holder does not block |
| T8 | abuse 1 | a destination outside the workspace root is refused |
| T8 | abuse 2 | a failed clone leaves a sibling repository's clone intact; the repair deletes nothing (covered by the repair case) |
| T12 | R4.1, R4.2 | the existing tests in `tests/test_workspace.py` and the dispatcher suites pass unchanged |

## Verification environment

- **Repositories:** this repository only.
- **Services / containers:** none.
- **Fixtures & data:** local git repositories the tests create under pytest's
  `tmp_path`. No network.
- **Credentials:** none.
- **Bring-up:** `uv sync` (once) · **Tear-down:** none.
- **If bring-up fails:** record it under Verification results, leave the
  activities unticked, and escalate.

## Evidence plan

| Row | Evidence | Path under `evidence/` |
|-----|----------|------------------------|
| T1, T10 | pytest output for `tests/test_workspace.py`, plus the concurrency test's failure on the pre-fix code | `unit.md` |
| T8 | pytest output for the abuse-case selection | `security-tests.md` |
| T12 | `make check` and `make test` summaries | `regression.md` |

## Verification activities

- [x] T1 — `cd cli && uv run python -m pytest -q tests/test_workspace.py`
- [x] T8 — `cd cli && uv run python -m pytest -q tests/test_workspace.py -k "lock or staging or repair or outside"`
- [x] T10 — the repair test in T1's run, named in `unit.md`
- [x] T12 — `make check && make test`

## Verification results

| Activity | Command / procedure | Outcome | Evidence |
|----------|--------------------|---------|----------|
| T1 | `cd cli && uv run python -m pytest -q tests/test_workspace.py` | pass: 54 passed. The concurrency test was red before the fix (3 of 4 callers failed to clone) | [`evidence/unit.md`](evidence/unit.md) |
| T8 | `cd cli && uv run python -m pytest tests/test_workspace.py -k "lock or staging or repair or outside" -v` | pass: 10 passed, every abuse case has its negative test | [`evidence/security-tests.md`](evidence/security-tests.md) |
| T10 | `test_broken_clone_is_repaired_and_its_worktree_kept` in T1's run | pass: the reported state is repaired, the worktree's branch, commit and uncommitted file are unchanged | [`evidence/unit.md`](evidence/unit.md) |
| T12 | `make check && make test` | no regression: lint, format, types and config pass; 9249 tests pass; 3 fail, and the same 3 fail on a clean `origin/main` on this machine | [`evidence/regression.md`](evidence/regression.md) |

**Deviations from the plan:**

- T12 did not exit 0 on this machine. Three tests outside the workspace fail
  here on `main` too, so the activity is recorded as "no regression" and the
  pull request's CI run confirms it on a clean machine.
- The suite was run with the session's `THE_LOOP_*` variables unset; with them
  set, 49 unrelated tests fail.
- The two task 3 tests (`workitem_clone`) were written with their code and were
  not observed red first.

## Review comments
