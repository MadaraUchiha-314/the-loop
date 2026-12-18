---
type: tasks
phase: tasks-breakdown
workItem: "github:MadaraUchiha-314/the-loop#579"
status: draft
approvedBy: []
overrides: {}
---

# Tasks: import-handoff keeps declared skips on a shape finding

> Derived from [`design.md`](design.md) and [`testing-plan.md`](testing-plan.md).

## The short version

Four tasks in one line. Task 1 is the fix in the hook and carries the regression
test. Task 2 makes the runtime record the finding. Task 3 posts the comment.
Task 4 updates the docs and the event descriptions. The risk sits in task 1: it
changes which failures demote, so its tests include every unchanged integrity case.

## Task list

- [ ] 1. The hook splits a shape finding from an integrity failure
  - In `cli/the_loop/graph/hooks/handoff.py`, an intact file that fails its
    producing node's section check is verified and adds `{node, artifact, reason}`
    to a findings list; the loop continues to the next artifact. Integrity failures
    keep the demotion path. The result data gains `handoffFindings`, and each
    finding prints as a warning message.
  - Rewrite the tests that assert a shape demotion; keep the integrity tests as
    they are. Update the module docstring.
  - _Depends on:_ none
  - _Requirements:_ R1.1–R1.6, R2.1–R2.4, R4.1, R4.2
  - _Test:_ T1, T2, T8, T10 — `tests/test_import_handoff.py`, first the scenario
    `a design-settled handoff with an off-template design.md keeps the declared skips`
    (red→green)
- [ ] 2. The runtime records findings in the stored handoff
  - In `cli/the_loop/graph/runtime.py`, copy `handoffFindings` from the
    `import-handoff` result into `handoff.shapeFindings`, without duplicates, and
    emit `handoff.shape_findings` for new ones. Register the event type and its
    description; correct the `handoff.demoted` and `handoff.imported` descriptions.
  - _Depends on:_ 1
  - _Requirements:_ R3.1, R3.3
  - _Test:_ T2, T8 (abuse 3) — `tests/test_import_handoff.py` (red→green)
- [ ] 3. The hook posts one comment for new findings
  - When the hook is about to pass and has findings not already in the stored
    handoff, post one comment through the work item's integration. Body from
    `cli/the_loop/strings/en.json`. A failed post records `error` and passes.
  - _Depends on:_ 2
  - _Requirements:_ R3.2–R3.6
  - _Test:_ T2, T6, T8 (abuse 1, 2) — `tests/test_import_handoff.py`; negative
    test: hostile headings and front matter never reach the comment (red→green)
- [ ] 4. Docs
  - `docs/capabilities/process-graph.md` and `docs/capabilities/spec-workflow.md`
    describe the two kinds of failure; add the issue-579 row to the history
    tables; check `skills/the-loop/` and `docs/capabilities/cli.md` for text that
    says a short section demotes.
  - _Depends on:_ 3
  - _Requirements:_ R4.3
  - _Test:_ T12 — `make check`

## Dependency graph (DAG)

`1 → 2 → 3 → 4`

## Checkpoints

Run `tests/test_import_handoff.py` after each of tasks 1–3, with the red→green
transition named in the commit. Run the handoff suites and `make check` after
task 4. The `verification` node then executes `testing-plan.md`.

## Review comments
