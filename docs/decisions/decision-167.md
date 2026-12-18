<!-- Written per the `the-loop:writing` skill. -->

# Decision 167: A "spec approved" handoff approves every carried file and skips every approval gate

- **Status:** accepted
- **Date:** 2026-12-17
- **Deciders:** the-loop (the design); L-u-k-e (asked for the stage);
  MadaraUchiha-314 (ran the item with its approval gates declared skipped)
- **Work item:** [issue-578](https://github.com/MadaraUchiha-314/the-loop/issues/578)
  (PR #580)
- **Spec:** [`docs/specs/issue-578/`](../specs/issue-578/)
- **Related:** narrows R8.3 of [decision-150](decision-150.md) (issue-517, the handoff)

## The short version

A handoff record may name a sixth stage, `spec-approved`. It carries the requirements
(or bugfix), the design and the testing plan, enters at `spec-quiz-write`, and must list
**every** carried file in `approved-in-chat`. `import-handoff` locks them all. Every
other stage keeps the rule that the furthest artifact waits for its gate.

## Context

Issue-517 decided that a chat confirmation never approves the furthest carried
artifact (R8.3): its gate on the ticket does. A developer who reviewed and approved the
whole spec in conversation then had to approve the design and testing plan a second
time, or untick `design-approval` and leave both files `status: draft`.

## Decision

- `STAGES` gains `spec-approved`; `stage_entry` maps it to `spec-quiz-write`, the node
  after the last approval gate and still before `tasks-breakdown`.
- For that stage alone, `approved-in-chat` must equal the carried set. A record that
  leaves a file out is refused, so no file reaches the quiz unapproved and ungated.
- The `import-handoff` hook locks the furthest file only when the stored record
  re-validates as a whole `spec-approved` record (`may_lock`), because the state file
  is agent-writable.
- No required-approver check: the-loop has none, any authorized user's approval locks a
  gate, and a record is admitted only from an authorized author.

## Consequences

- The skill's confirmation says on its own line that the "yes" approves every carried
  file and skips every approval gate; the quoted reply in the record is the audit trail.
- A carried file that fails its check is not locked and demotes the walk, which puts
  `design-approval` back.
- *Design settled* is unchanged, for a developer who wants the design approved on the
  ticket.
