---
type: design
phase: design
workItem: "github:MadaraUchiha-314/the-loop#578"
status: draft
approvedBy: []
collaborators: [engineer, approver]
riskTier: 3
overrides: {}
---

# Design: a "Spec approved" handoff that skips every approval gate

## The short version

Four small changes, no new node, no new key, no record version bump:

1. `core/handoff.py` learns a sixth stage, `spec-approved`, that enters
   `spec-quiz-write`. For that stage alone, `approved-in-chat` must name **every**
   carried file; for every other stage the furthest-artifact rule stands.
2. `graph/hooks/handoff.py` asks one shared predicate, `may_lock(record, name)`, which
   says yes to the furthest file only for a record that re-validates as
   `spec-approved`. The lock loop and the lock-recognition check both use it.
3. The checklist needs nothing new: it already unticks every row before `enter` and
   ticks the quiz. It gains the words "spec approved" for its handoff line.
4. The handoff skill gains the fifth answer, the stage-table row and the confirmation
   line; the docs follow.

Check closely: the `may_lock` predicate (C2) — it is where a stored, agent-writable
record could otherwise lock a file no gate saw.

## Interfaces

The record's wire format is unchanged except for two value sets:

| Key | Before | After |
|---|---|---|
| `stage` | `exploring` · `context-settled` · `brainstorm-settled` · `requirements-settled` · `design-settled` | + `spec-approved` |
| `enter` (allowed) | `context-approval` · `brainstorming` · `brainstorm-approval` · `requirements-approval` · `test-planning` · `design-approval` | + `spec-quiz-write` |

New stage-table row:

| Stage picked | Artifacts carried | `enter` | `approved-in-chat` | First approval asked |
|---|---|---|---|---|
| Spec approved | `requirements.md` or `bugfix.md`, `design.md`, `testing-plan.md` (+ `brainstorm.md`, `current-state.md`) | `spec-quiz-write` | every carried file | none (the quiz, then `human-approval` on the PR) |

Python surface (`the_loop.core.handoff`):

- `STAGES` gains `"spec-approved"`; `ALLOWED_ENTRY` gains `"spec-quiz-write"`.
- `stage_entry("spec-approved", names) == "spec-quiz-write"`.
- New `approves_all(stage) -> bool`: true only for `spec-approved` — the one place the
  rule's exception is named, read by the parser and the hook.

Python surface (`the_loop.graph.hooks.handoff`):

- New `may_lock(record, name) -> bool`.

## Architecture

```mermaid
flowchart TD
  P[parse_with_reason] -->|stage fits?| F[_stage_fits<br/>+ spec-approved row]
  P -->|enter ok?| E[stage_entry<br/>spec-approved → spec-quiz-write]
  P -->|approved-in-chat ok?| A{approves_all stage?}
  A -->|yes| ALL[must name every carried file]
  A -->|no| NF[must not name the furthest]
  H[import_handoff hook] --> M[may_lock record, name]
  L[locked_by_handoff] --> M
  M -->|not furthest| Y[lock if approved in chat]
  M -->|furthest| R[re-validate: stage, enter,<br/>fit, every file approved]
```

### C1 — the record (`core/handoff.py`)

- `_stage_fits("spec-approved", names)`: after removing `current-state.md`, the set
  holds exactly one of `requirements.md` / `bugfix.md`, plus `design.md` and
  `testing-plan.md`, and nothing but `brainstorm.md` besides.
- `stage_entry` returns `spec-quiz-write` for it.
- The `approved-in-chat` block keeps its "carried only" and "no duplicates" checks,
  then branches on `approves_all(stage)`: if true, `set(approved) == set(names)` or
  reject ("spec-approved must approve every carried artifact"); else the existing
  furthest check.
- The module docstring's "no record reaches implementation" stays true: the furthest
  `enter` is now `spec-quiz-write`, still before `tasks-breakdown`.

### C2 — the hook (`graph/hooks/handoff.py`)

`may_lock(record, name)` is true when `name` is in `record.approved_in_chat` and
either `name` is not the furthest carried file, or the record re-validates as a full
`spec-approved` record: `approves_all(record.stage)`, `record.enter ==
stage_entry(record.stage, names)`, `_stage_fits(record.stage, names)` holds (exposed as
`stage_fits`), and `set(record.approved_in_chat) == set(names)`.

The state file is agent-writable, so the re-validation runs at the hook, not only at
the parser — the same reason the hook already re-checks the furthest rule today. Both
`import_handoff`'s lock loop and `locked_by_handoff` call `may_lock`, so a lock and the
recognition of that lock can never disagree.

Demotion is unchanged. `_path_to(producer, enter)` now runs up to `spec-quiz-write`,
so a refused `design.md` un-skips `design`, `test-planning` and `design-approval`
(and the opt-in `design-critic-review` stays as selected). The lock loop already skips
any file not in `found.verified`, and `demotion` stops at the first failure, so a file
after a refused one is never locked.

### C3 — the checklist (`graph/hooks/selection.py`)

No logic change. `_before_enter` unticks every row before `spec-quiz-write`, which is
every spec phase and approval gate; the `quiz` setting row is always rendered ticked.
`HANDOFF_STAGE_WORDS` gains `spec-approved` → `graph.selection.handoff-stage.spec-approved`
("spec approved").

### C4 — the walk (`graph/runtime.py`)

No change. `_handoff_landing` lands on `enter` when a skip edge would jump past it;
`spec-quiz-write` sits after `design-approval`, so a walk from `import-handoff` whose
skips cover every node in between lands on it. With the quiz unticked, `enter` is
itself declared skipped, `_handoff_landing` steps aside, and the skip edges reach
`tasks-breakdown`.

### C5 — the skill and the docs

`skills/handoff-to-the-loop/SKILL.md`: the fifth interview answer, the stage-table
row, the confirmation line ("Your yes approves every file listed and skips every
approval gate: the item starts at the spec quiz."), the "approved in chat" section and
the safety rule's exception. Docs: `spec-workflow.md` table and history row,
`process-graph.md` lock paragraph, `docs/cli/commands/handoff.md`, the skill's
`reference/workflow.md`. One decision record, decision-167, for lifting R8.3 for this
stage.

## Technology choices

None new. Python standard library, the existing hook registry and strings catalogue.

## UI/UX design

No visual surface. The user-facing text is the skill's interview answer, its
confirmation line and the checklist's handoff line, specified above.

## Security design

Each requirements-phase trust boundary and abuse case, and where it is enforced:

| Boundary / abuse case | Enforced by |
|---|---|
| Record comment → state (trust boundary): an unauthorized author (abuse case 1) | `find_record`, unchanged |
| `enter` beyond the stage's value (abuse case 2) | `parse_with_reason`: `ALLOWED_ENTRY` and `stage_entry` equality; `spec-quiz-write` is the furthest allowed, before `tasks-breakdown` |
| Furthest artifact named by another stage (abuse case 3) | parser furthest check (unchanged for every stage but `spec-approved`) and `may_lock` in the hook |
| A `spec-approved` record that skips approving a file (abuse case 4) | parser: `set(approved) == set(names)`; `may_lock` re-checks it |
| Tampered bytes (abuse case 5) | `demotion`: sha256 + shape check before any lock; failure un-skips up to `spec-quiz-write`, putting `design-approval` back |
| Stored handoff edited in the state file (abuse case 6), the state-file trust boundary | `may_lock` re-derives `stage_entry` and `stage_fits` from the stored record, so an edit that breaks the rules locks nothing furthest |

Fail closed: every new branch rejects on doubt; no path adds a skip; the
`the-loop execute` reply is still what authorizes the walk.

**Accepted limit (critic round 1).** `may_lock` checks that the stored record is
consistent, not that it is the comment the developer posted. An agent that rewrites
`work-item-state.json` consistently (a `design-settled` record turned into a whole
`spec-approved` one) gets the furthest file locked. This is the trust model issue-517
already runs on: the same file holds `skips`, the replier's declared skips, so whoever
can rewrite it can already route around any gate. Re-reading the comment at the hook
would add a network call to a deterministic check and still trust the same file for
`skips`; it is left to a change that hardens the state file as a whole.

## Testing strategy

Unit tests beside the existing ones: `cli/tests/test_handoff_record.py` (parser),
`cli/tests/test_import_handoff.py` (hook locks, demotion, re-run recognition),
`cli/tests/test_handoff_selection.py` (checklist rows and the walk, quiz kept and
dropped). Each abuse case is a negative test. The full suite and the repo's lint run
before review. Detail in `testing-plan.md`.

## Open questions

None.

## Review comments
