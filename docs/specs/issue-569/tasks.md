---
type: tasks
phase: tasks-breakdown
workItem: "issue-569"
status: draft
approvedBy: []
overrides: {}
---

# Tasks: concurrent spawns for one repository race on the shared clone

> The last spec artifact. Derived from [`design.md`](design.md) and
> [`testing-plan.md`](testing-plan.md).

## The short version

Four tasks in one line. Tasks 1 to 3 each add failing tests, then the code, all
in `cli/the_loop/workspace.py` and `cli/tests/test_workspace.py`. Task 2 carries
the risk: the repair runs on a clone that live worktrees depend on. Task 4
updates the capability doc.

## Task list

- [x] 1. Lock and stage the clone
  - A per-destination lock (`flock`, polled to the caller's timeout, in-process
    lock where `flock` is missing) under `<root>/.locks/`.
  - Clone into `<root>/.clone-staging/…`, remove stale or failed staging, rename
    into place. Refuse a destination outside the root.
  - Route `ensure_clone` through it; hold the lock across check, clone and fetch.
  - _Depends on:_ none
  - _Requirements:_ R1.1–R1.5, R2.1–R2.3, R4, abuse cases 1–3
  - _Test:_ T1, T8 — `pytest tests/test_workspace.py -k "concurrent or lock or staging or outside"` (red→green; negative tests: lock timeout, failed clone leaves no destination, destination outside root)
- [x] 2. Validity check and in-place repair
  - A clone is usable when `.git` exists and HEAD resolves to a commit, or origin
    has no commits.
  - Repair under the lock: fetch, detach HEAD at origin's default branch, log
    one warning. Raise and leave the directory alone when it fails.
  - _Depends on:_ 1
  - _Requirements:_ R3.1–R3.5, abuse case 2
  - _Test:_ T1, T10 — `pytest tests/test_workspace.py -k "repair or empty_origin"` (red→green; negative test: unreachable origin raises and the worktree's uncommitted file survives)
- [x] 3. The `clone` strategy uses the same path
  - `ensure_workitem_clone` clones through the lock and staging. It is not
    repaired: a session works in it (self-review round 1, finding 3).
  - _Depends on:_ 2
  - _Requirements:_ R2.4, R3.1 (the exclusion)
  - _Test:_ T1 — `pytest tests/test_workspace.py -k "workitem_clone"` (red→green)
- [x] 4. Capability doc
  - Describe the lock, the staging directory and the repair where the workspace
    is documented under `docs/capabilities/`, with an issue-569 row in its
    history table.
  - _Depends on:_ 3
  - _Requirements:_ R4.2 (documented layout)
  - _Test:_ T12 — `make check && make test`

## Dependency graph (DAG)

`1 → 2 → 3 → 4`

## Checkpoints

Run `cd cli && uv run python -m pytest -q tests/test_workspace.py` after each of
tasks 1 to 3, and `make check && make test` after task 4. Each commit records
its red→green test. Verification then executes `testing-plan.md`.

## Review comments
