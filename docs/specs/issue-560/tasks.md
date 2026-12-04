---
type: tasks
phase: tasks-breakdown
workItem: "issue-560"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Tasks: a collaborator grant reaches every pull request bound to its work item

> The last spec artifact. A DAG of implementation tasks derived from
> [`design.md`](design.md) and [`testing-plan.md`](testing-plan.md).

## The short version

Seven tasks in one track. Task 1 records the bug as a failing test. Tasks 2 and 3 build
the grant-scope check and its read of the work-item state. Tasks 4 and 5 wire it into the
poller and the two webhook call sites. Task 6 adds the refusal event. Task 7 updates the
docs and records the decision.

The risk sits in tasks 2 and 5: task 2 decides what proves a binding, and task 5 keeps
the spawn seam and the router giving the same answer.

## Task list

- [ ] 1. Record the bug as a failing integration test
  - New file `cli/tests/test_collaborator_scope_integration.py`. Work item in repository
    A with a live session; pull request in repository B with an `issue-<n>` head branch
    and no closing reference, linked with the explicit link; a collaborator granted on
    the work item comments on the pull request through the poller.
  - Run it on the unfixed code and keep the failing output for `evidence/red-green.md`.
  - _Depends on:_ none
  - _Requirements:_ 1.1, 1.5
  - _Test:_ T2 — `Scenario: a collaborator's comment on a cross-repository pull request is forwarded` (red)
- [ ] 2. Build the grant-scope check
  - In `cli/the_loop/collaborators.py`: one check that takes the actor, the event's refs
    and, when the event is on a pull request, that pull request's ref. For an issue
    event it answers as the roster store does today. For a pull request it asks the
    pull request's own roster, then the roster of the work item that the session
    registry names and the state proof confirms.
  - Every lookup failure answers "no". The check writes nothing.
  - _Depends on:_ 1
  - _Requirements:_ 1.1, 2.1, 2.2, 2.3, 2.4, 3.4
  - _Test:_ T1, T10 — the truth-table cases in `cli/tests/test_collaborators.py`, including the negative cases for S1, S2 and S5 (red→green)
- [ ] 3. Read the delivering pull requests from the work-item state
  - A read-only query on the graph link: does this work item's checked-in state list
    this pull request with `linkedBy: session`, and not as the work item itself? It
    applies the same checkout-ownership guard as the writers and takes no lock.
  - _Depends on:_ 2
  - _Requirements:_ 2.2, 2.4
  - _Test:_ T1, T10 — `linkedBy: event`, self row, missing file, foreign checkout and disabled graph each answer "no" (red→green)
- [ ] 4. Wire the check into the poller
  - The per-comment decision passes the item's ref when the item is a pull request.
  - _Depends on:_ 2, 3
  - _Requirements:_ 1.1, 1.2, 1.4, 2.1
  - _Test:_ T2 — task 1's scenario goes green; the review, inline-review, revoked and claim-only scenarios (red→green)
- [ ] 5. Wire the check into the webhook router and the dispatcher's spawn seam
  - Both receive the same check object the poller uses, built once where the dispatcher
    is built.
  - _Depends on:_ 2, 3
  - _Requirements:_ 1.3, 3.1, 3.2, 3.3
  - _Test:_ T2, T8 — the webhook scenario; S3 (`collaborator-no-spawn` on a bound pull request with no session); S4 (a collaborator's `the-loop start` is rejected and not forwarded) (red→green)
- [ ] 6. Emit `poll.comment_dropped` for a comment refused for its author
  - Register the type in the event catalogue and its description in
    `cli/the_loop/strings/en.json`. Emit it in the poller's refusal branch for GitHub and
    for other providers, and not for the-loop's own comments.
  - _Depends on:_ 4
  - _Requirements:_ 4.1, 4.2, 4.3, 4.4
  - _Test:_ T1, T8 — the catalogue case; `Scenario: a refused comment leaves exactly one event` with S6 and S7 (red→green)
- [ ] 7. Update the docs and record the decision
  - `docs/capabilities/webhook-triggers.md`: the grant's scope and the new event, with
    a history row. `docs/config/cli/polling-options.md`: the event. A decision record
    under `docs/decisions/` for "a claim is not a binding". The skill reference where it
    describes what a grant covers.
  - Update any existing test that asserted the claim-only behaviour, and list it in the
    verification results.
  - _Depends on:_ 4, 5, 6
  - _Requirements:_ 2.1, 3.4
  - _Test:_ T12 — `make check`

## Dependency graph (DAG)

```mermaid
flowchart LR
    T1["1 failing test"] --> T2["2 grant-scope check"]
    T2 --> T3["3 state proof"]
    T2 --> T4["4 poller"]
    T3 --> T4
    T2 --> T5["5 router and spawn seam"]
    T3 --> T5
    T4 --> T6["6 refusal event"]
    T4 --> T7["7 docs and decision"]
    T5 --> T7
    T6 --> T7
```

## Checkpoints

Run the task's own tests after each task. Run the collaborator, poller, router and
dispatcher suites after tasks 4 and 5. Run `make check` after task 7. Each task's commit
carries its red→green transition. Then the verification node executes
`testing-plan.md`, and the review rounds and the security review follow.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109).
