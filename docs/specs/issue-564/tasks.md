---
type: tasks
phase: tasks-breakdown
workItem: "issue-564"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Tasks: a respawn re-prepares a missing checkout instead of stalling at the trust prompt

> The last spec artifact. A DAG of implementation tasks derived from
> [`design.md`](design.md) and [`testing-plan.md`](testing-plan.md).

## The short version

Seven tasks in one track. Task 1 writes the failing regression scenario. Tasks 2 and 3
add the two low guards (tmux, trust). Task 4 adds the checkout check that makes the
scenario pass, and task 5 its failure path. Task 6 moves existing tests off made-up
paths. Task 7 writes the docs.

The risk sits in task 6: every existing respawn test that used a path such as `/w` now
meets a missing checkout. Each one is moved to a real temporary directory; none is
deleted or weakened.

## Task list

- [ ] 1. Write the regression scenario and record it red
  - New file `cli/tests/test_respawn_checkout_integration.py`: a session record whose
    checkout was deleted, its tmux session dead, a comment arrives. A real `Workspace`
    with the clone strategy over a local bare repository; the fake tmux the dispatcher
    tests use.
  - Assert `workspace.prepared` before the spawn, and the spawn's directory exists.
  - Record the failing run in `evidence/red-green.md`.
  - _Depends on:_ none
  - _Requirements:_ 1.1, 1.4, 5.1
  - _Test:_ T2-red
- [ ] 2. The tmux runner refuses a missing working directory
  - `TmuxRunner.spawn_in` (`cli/the_loop/runner.py`): before it builds the command,
    a working directory that is not an existing directory returns a failed result that
    names it. No tmux command runs; no credential file is written.
  - _Depends on:_ none
  - _Requirements:_ 4.1, 4.2
  - _Test:_ T1 — `tests/test_tmux_runner.py -k missing`
- [ ] 3. The trust step refuses a missing directory
  - `Dispatcher._prepare_environment`: a directory that does not exist emits
    `workspace.trust_failed` with the reason and does not call the adapter.
  - _Depends on:_ none
  - _Requirements:_ 3.1, 3.2, abuse case A3
  - _Test:_ T1, T8 — `tests/test_respawn_checkout.py -k trust`
- [ ] 4. A respawn prepares a missing checkout again
  - `Dispatcher._respawn_tmux`: after the adapter check, a new step resolves the
    directory. An existing one passes through. A missing one is prepared by the
    workspace for the repository of the session's own ref (`_repo_payload`), the slug of
    the session's ref, and the event's pull-request head branch only when the event is in
    that repository. Emit `workspace.prepared` with `respawn: true`.
  - The rest of the respawn (hook, trust, resume, spawn, record) uses the resolved
    directory.
  - _Depends on:_ 1
  - _Requirements:_ 1.1–1.6, abuse case A2
  - _Test:_ T2 — the reported scenario goes green; the branch, other-repository,
    different-directory and unchanged-path scenarios
- [ ] 5. A respawn that cannot get a checkout fails visibly
  - No workspace root, no repository, or a `WorkspaceError`: emit
    `session.respawn_failed` (registered in `eventlog.py`, described in
    `strings/en.json`), post one marked comment on the owning work item (text in
    `strings/en.json`), tell the work item's session for a pull request's endpoint, and
    return without releasing the delivery.
  - _Depends on:_ 4
  - _Requirements:_ 2.1–2.5, 5.2, abuse case A1
  - _Test:_ T2, T8 — the three failure scenarios, the no-retry scenario and the
    pull-request endpoint scenario
- [ ] 6. Move existing tests off made-up checkout paths
  - Run the whole suite. Every respawn or spawn test that fails only because its
    recorded directory is made up gets a real temporary directory. A test that fails for
    any other reason is a regression and is fixed in the code.
  - _Depends on:_ 2, 3, 4
  - _Requirements:_ 1.6
  - _Test:_ T12 — `make check`
- [ ] 7. Document the behaviour
  - The capability doc that covers respawn and the workspace states the checkout check,
    the failure event and comment, and the two guards, with a history row for issue-564.
  - _Depends on:_ 4, 5
  - _Requirements:_ all (documentation)
  - _Test:_ the `capability-docs` node

## Dependency graph (DAG)

```mermaid
flowchart LR
    T1["1 red scenario"] --> T4["4 checkout check"]
    T4 --> T5["5 failure path"]
    T2["2 tmux guard"] --> T6["6 test paths"]
    T3["3 trust guard"] --> T6
    T4 --> T6
    T4 --> T7["7 docs"]
    T5 --> T7
```

## Checkpoints

- After task 1: the red run is committed in `evidence/red-green.md`.
- After task 5: the new integration file is green.
- After task 6: `make check` is green.

## Review comments

None yet.
