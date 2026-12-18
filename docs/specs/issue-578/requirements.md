---
type: requirements
phase: requirements-definition
workItem: "github:MadaraUchiha-314/the-loop#578"
status: draft
approvedBy: []
collaborators: [engineer, approver]
riskTier: 3
overrides: {}
---

# Requirements: a "Spec approved" handoff that skips every approval gate

> Phase 1 of 3 (requirements → design → tasks). Tier 3 (`human-approves-pr`): the
> change widens what a machine-read comment may approve, so it touches an approval
> path. `requirements-approval` and `design-approval` were declared skipped at phase
> selection ([comment of 2026-12-17T16:26:03Z](https://github.com/MadaraUchiha-314/the-loop/issues/578#issuecomment-7812697606)),
> so this chain gets its human eyes at `human-approval` on the pull request.

## The short version

A developer who finished and approved the whole spec in conversation can now say so in
a handoff. A fifth answer to "How far did we get?", **Spec approved**, writes a record
with `stage: spec-approved` and `enter: spec-quiz-write`. It carries the requirements
(or bugfix), the design and the testing plan, and the developer's "yes" approves every
carried file. `import-handoff` locks each one, and the walk starts at the spec quiz,
with no approval gate on the ticket. *Design settled* is unchanged.

Read R2 and R3 closely: they are where the furthest-artifact rule (issue-517, R8.3) is
lifted, and only for this stage, and only when the record approves **every** carried
file.

```mermaid
flowchart LR
  chat[Conversation<br/>spec approved] --> rec[handoff record<br/>stage: spec-approved<br/>enter: spec-quiz-write]
  rec --> imp[import-handoff<br/>verify + lock all]
  imp --> sel[phase-selection<br/>gates unticked, quiz ticked]
  sel -->|the-loop execute| quiz[spec-quiz-write]
  quiz --> tasks[tasks-breakdown]
  imp -.a file fails.-> dem[demote to its<br/>producer + gates]
```

## Introduction

[Issue #578](https://github.com/MadaraUchiha-314/the-loop/issues/578). The furthest
choice a handoff offers today, *Design settled*, starts the item at `design-approval`.
A developer who already reviewed and approved the design and testing plan in chat must
approve them a second time on the ticket, or remember to untick the gate before
`the-loop execute` — and then the files stay `status: draft`.

Three rules cause this, all from issue-517:

- `stage_entry()` (`cli/the_loop/core/handoff.py`) maps `design-settled` with a
  `testing-plan.md` to `design-approval`, and the parser ignores any other `enter`.
- `approved-in-chat` may never name the furthest artifact (R8.3). The parser rejects
  such a record and the `import-handoff` hook refuses it again.
- The handoff skill tells the agent never to approve the furthest artifact in chat.

### Answers to the issue's open questions

1. **Does anything after `design-approval` assume the gate ran?** No. The nodes after
   it read files, not gate records: `spec-quiz-write` and `spec-quiz` hash and read
   the chain; `tasks-breakdown` checks its own sections; the PR-spec check
   (`prspec_verb._check_chain`) accepts a file that is `status: approved` *or* whose
   gate was declared skipped. `design-critic-review` runs before `test-planning`, so
   it is behind `enter` and declared skipped like every earlier node. No
   `request-review` record or feedback round is read later.
2. **When the repository requires approvers other than the developer?** the-loop has
   no required-approver set: any authorized user's approval locks a gate
   (`lock-artifacts`), and a handoff record is admitted only from an authorized author
   (`find_record`, `routing.authorizedUsers`). The record's author is therefore exactly
   who could have approved at the gate, so `spec-approved` is neither refused nor
   demoted for this reason. The `the-loop execute` reply that freezes the selection is
   still required.
3. **With the quiz unticked, does the item go straight to `tasks-breakdown`?** Yes, and
   it already does: `_handoff_landing` never redirects to an `enter` that is declared
   skipped, so the skip edges carry the walk past both quiz nodes to
   `tasks-breakdown`. This item keeps that behaviour and tests it.

## Requirements

### Requirement 1 — the `spec-approved` stage

**User story:** As a developer who finished and approved the spec in conversation, I
want a handoff stage that says so, so that the-loop starts at the spec quiz instead of
asking me to approve the same files again.

#### Acceptance criteria (EARS)

1. The handoff record SHALL accept a sixth stage value, `spec-approved`.
2. WHEN a record has `stage: spec-approved` THEN `stage_entry` SHALL return
   `spec-quiz-write`, and `spec-quiz-write` SHALL be an allowed starting step.
3. IF a `spec-approved` record does not carry `design.md`, `testing-plan.md` and
   exactly one of `requirements.md` / `bugfix.md` THEN the parser SHALL reject it.
4. A `spec-approved` record MAY also carry `brainstorm.md` and `current-state.md`.
5. The existing five stages SHALL keep their artifacts, `enter` values and behaviour
   unchanged; in particular `design-settled` SHALL still enter `design-approval` or
   `test-planning`.

### Requirement 2 — approval in chat covers every carried file

**User story:** As a reviewer of the audit trail, I want a `spec-approved` record to
approve every carried file explicitly, so that no file reaches the quiz unapproved.

#### Acceptance criteria (EARS)

1. WHEN a record has `stage: spec-approved` THEN `approved-in-chat` MAY name every
   carried artifact, the furthest included.
2. IF a `spec-approved` record's `approved-in-chat` does not name **every** carried
   artifact THEN the parser SHALL reject the record.
3. IF a record of any other stage names its furthest artifact in `approved-in-chat`
   THEN the parser SHALL still reject it (R8.3 of issue-517 is unchanged there).

### Requirement 3 — `import-handoff` locks every carried file

**User story:** As a later phase, I want every file of a `spec-approved` handoff to be
`status: approved`, so that the chain reads as an approved spec.

#### Acceptance criteria (EARS)

1. WHEN `import-handoff` verifies a `spec-approved` record's files THEN it SHALL lock
   each verified file named in `approved-in-chat`, the furthest included, writing
   `status: approved`, `approvedBy: [<record author>]` and
   `approvedVia: handoff <commentUrl>`.
2. WHEN `import-handoff` runs on a record of any other stage THEN it SHALL NOT lock
   the furthest artifact, even if the stored record names it.
3. WHEN a locked file is re-checked (a retry, or `the-loop handoff import`) THEN the
   hook SHALL recognise its own lock by content (`handoff.lockedSha256`), for the
   furthest file of a `spec-approved` record as for any earlier one.
4. IF a carried file fails its check THEN the hook SHALL demote as today: un-skip its
   producing node and every node after it up to `spec-quiz-write`, which includes
   `design-approval`, and SHALL NOT lock that file or any file after it.

### Requirement 4 — the phase-selection checklist and the walk

**User story:** As the developer, I want the checklist to arrive with the approval
gates unticked and the quiz ticked, so that one `the-loop execute` reply starts the
quiz.

#### Acceptance criteria (EARS)

1. WHEN the checklist is posted for a `spec-approved` handoff THEN every phase row
   before `spec-quiz-write` — every approval gate up to `design-approval` included —
   SHALL be unticked, and the `quiz` row SHALL be ticked.
2. The checklist's handoff line SHALL name the stage in words ("spec approved").
3. WHEN the selection keeps the quiz THEN the walk SHALL enter `spec-quiz-write` after
   `import-handoff`.
4. WHEN the selection drops the quiz THEN the walk SHALL go from `import-handoff` to
   `tasks-breakdown`.

### Requirement 5 — the handoff skill and its confirmation

**User story:** As the developer, I want to be told plainly what my "yes" does, so
that skipping every approval gate is a decision I see.

#### Acceptance criteria (EARS)

1. The handoff skill SHALL offer *Spec approved* as a fifth answer to "How far did we
   get?", after *Design settled*.
2. WHEN the developer picks *Spec approved* THEN the skill SHALL carry the requirements
   (or bugfix), design and testing plan, plus the brainstorm and current state when
   present, and SHALL list every carried file in `approved-in-chat`.
3. WHEN the stage is *Spec approved* THEN the confirmation summary SHALL say, on its
   own line, that the "yes" approves every carried file and skips every approval gate.
4. The skill's rule "never approve the furthest artifact in chat" SHALL read as applying
   to every stage except *Spec approved*.

## Non-functional requirements

- **No new state shape.** The record keeps v1 and its keys; only the value sets grow.
  A v1 record written before this change parses exactly as it did.
- **Docs move with the code.** `docs/capabilities/spec-workflow.md`,
  `docs/capabilities/process-graph.md`, `docs/cli/commands/handoff.md`,
  `skills/the-loop/reference/workflow.md` and the handoff skill are updated in the
  same PR.
- **Strings.** The new stage's words live in `cli/the_loop/strings/en.json`
  (issue-540).

## Security considerations

- **Actors & trust:** the record is a GitHub comment — untrusted text. Only a record
  whose comment author is an authorized user (`routing.authorizedUsers`) or the-loop
  itself is admitted (`find_record`, unchanged). The developer who picks *Spec
  approved* is that author.
- **Trust boundaries & data:** the record crosses into state-writing code
  (`import-handoff` writes front matter). This change widens what that code may write:
  it may now lock the furthest artifact. No secret or personal data moves.
- **Abuse cases (EARS):**
  1. WHEN an unauthorized user posts a `spec-approved` record THEN `find_record` SHALL
     ignore it, as today.
  2. WHEN a record says `stage: spec-approved` but names an `enter` other than
     `spec-quiz-write` (for example `implementation`) THEN the parser SHALL reject it.
  3. WHEN a record of any stage other than `spec-approved` names its furthest
     artifact in `approved-in-chat` THEN the parser SHALL reject it and the hook SHALL
     NOT lock that file, even if the agent-writable state file carries it.
  4. WHEN a `spec-approved` record leaves any carried file out of `approved-in-chat`
     THEN the parser SHALL reject it, so a file never reaches the quiz unapproved and
     ungated.
  5. WHEN a carried file's bytes do not match the record's `sha256` THEN the hook
     SHALL NOT lock it and SHALL demote to its producer, putting `design-approval`
     back in the walk.
  6. WHEN the state file's stored handoff is edited to `spec-approved` after the
     record was admitted THEN the hook SHALL re-check the stage–artifact–enter rules
     before locking the furthest artifact (it re-derives `stage_entry`), and SHALL NOT
     lock it when they do not hold.
- **Fail closed:** an unknown stage, a mismatched `enter`, a missing carried file in
  `approved-in-chat`, or a missing required artifact rejects the record, and the item
  walks from its first phase. The `the-loop execute` reply by an authorized user is
  still what authorizes the walk; nothing here reaches `implementation`.

## Out of scope

- A required-approver set per repository (none exists; see open question 2).
- Changing *Design settled*, or any stage before it.
- A record version bump: v1 grows a value, not a key.
- The phase label shown while the quiz runs (the quiz nodes carry no `phase:`, by
  design since issue-488).

## Open questions

None open. The issue's three questions are answered in the introduction from the code
as it stands.

## Review comments
