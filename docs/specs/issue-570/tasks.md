---
type: tasks
phase: tasks-breakdown
workItem: "issue-570"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Tasks: the trust step also trusts the repository root of the spawn directory

> The last spec artifact. A DAG of implementation tasks derived from
> [`design.md`](design.md) and [`testing-plan.md`](testing-plan.md).

## The short version

Five tasks in one track. Task 1 writes the failing worktree test. Task 2 adds the
repository-root lookup and the extra key, which makes it pass. Task 3 adds the guards
and their negative tests. Task 4 adds the dispatcher scenario. Task 5 writes the docs
and the decision record.

The risk sits in task 2: the existing trust tests must pass unchanged, because they
prove that everything written today is still written.

## Task list

- [x] 1. Write the worktree regression test and record it red
  - New file `cli/tests/test_trust_repository_root.py`: a real repository and a linked
    worktree in a temporary directory, a fake home. Assert that the trust write for the
    worktree includes the main clone's key.
  - Record the failing run in `evidence/red-green.md`.
  - _Depends on:_ none
  - _Requirements:_ 1.1, 5.1
  - _Test:_ T1-red
- [x] 2. The trust store looks up the repository root and trusts it
  - `cli/the_loop/trust.py`: `repository_root`, the main worktree of the repository
    holding a directory, read from its `.git` entry. It is the Codex adapter's
    `_worktree_main_root` moved here and extended to answer for a subdirectory;
    `codex_agent.py` calls it in its linked-worktree-only form. `ClaudeTrustStore.trust` appends that
    directory's `project_keys` to the trust keys when they are not already there.
  - The applied note names the repository root: a new string
    `trust.applied.repository-scope` in `cli/the_loop/strings/en.json`.
  - Update the module docstring to describe the third reader.
  - Tests in the same file: subdirectory, symlinked path, plain clone, second call,
    both scopes through the adapter, flags per key, the note.
  - _Depends on:_ 1
  - _Requirements:_ 1.1–1.6, 2.1–2.3, 4.1, 4.2, 5.2, 5.3
  - _Test:_ T1 — `tests/test_trust_repository_root.py` (red→green); T12 — `tests/test_trust.py` unchanged
- [x] 3. Guard the new key
  - A repository root that `is_too_broad` refuses is dropped with a warning. A bare
    repository, a non-repository, an unreadable or malformed `.git` entry and a root that is
    not a directory all give "no answer".
  - Negative tests named `test_guard_…`: the home directory as repository root; broken
    git metadata (three shapes); no subprocess; a non-repository; a bare repository; the exact key set of a
    worktree write.
  - _Depends on:_ 2
  - _Requirements:_ 3.1–3.3, 5.4, the abuse cases of `design.md` §Security design
  - _Test:_ T8 — `tests/test_trust_repository_root.py -k guard`
- [x] 4. The dispatcher scenario
  - `cli/tests/test_trust_integration.py`: `Scenario: a worktree spawn trusts the shared
    clone`. The dispatcher spawns into a real linked worktree; the written config holds
    the main clone's key. Gherkin docstring with `Requirement:`.
  - _Depends on:_ 2
  - _Requirements:_ 1.1, 1.5
  - _Test:_ T2 — `tests/test_trust_integration.py -k shared_clone`
- [x] 5. Docs and the decision record
  - `docs/capabilities/interactive-sessions.md`, `webhook-triggers.md` and
    `standing-sessions.md`: state the rule where `harnessTrust` is described, and add the
    history row.
  - The `scope` description in `cli/the_loop/schemas/cli-config.schema.json`,
    `.the-loop/cli-config.schema.json` and `skills/the-loop/templates/cli-config.yaml`,
    where it says what each value trusts.
  - `docs/decisions/decision-165.md` and its row in `decisions.md`: `scope` decides the
    workspace root only; the repository root is always trusted. Revises decision-052.
  - _Depends on:_ 2, 3
  - _Requirements:_ documentation of 1.1, 2.1, 3.1
  - _Test:_ T12 — `make check` (markdown and config validation)

## Dependency graph (DAG)

```mermaid
flowchart LR
    T1["1 red test"] --> T2["2 lookup + key"]
    T2 --> T3["3 guards"]
    T2 --> T4["4 dispatcher scenario"]
    T2 --> T5["5 docs + decision"]
    T3 --> T5
```

## Checkpoints

- After task 1: the red run is recorded.
- After task 2: the new test file and `tests/test_trust.py` pass.
- After task 4: `tests/test_trust*.py`, the standing-session and checkpoint suites pass.
- After task 5: `make check`.

Then the `verification` node executes `testing-plan.md`, T11 included.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109).
