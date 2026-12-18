---
type: bugfix
phase: requirements-definition
workItem: "github:MadaraUchiha-314/the-loop#579"
status: draft
approvedBy: []
severity: medium
collaborators: [engineer, approver]
riskTier: 3
overrides: {}
---

# Bugfix spec: import-handoff un-skips phases the developer declared skipped

> Phase 1 of 3 for a bug (bugfix → design → tasks).

## The short version

A handed-off spec file that is intact but misses a template heading makes
`import-handoff` remove skips an authorized person declared at `phase-selection`.
The walk then re-enters a phase that person switched off, and can rewrite a spec
they had settled.

The fix: a missing heading on an intact carried file becomes a **warning**. It is
recorded and posted on the work item, and no skip changes. A file that is missing,
unreadable, linked out of the spec folder or different from the record's `sha256`
still demotes the walk, exactly as today.

Check first: Requirement 1 against Requirement 2. They draw the line between a
finding that is reported and a failure that still overrides a declared skip.

## Summary

[Issue #579](https://github.com/MadaraUchiha-314/the-loop/issues/579), seen on
21.4.0. `import-handoff` checks each carried artifact three ways: it exists, its
bytes hash to the record's `sha256`, and it passes the section check of the node
that produces it. On the first failure of **any** of the three, the hook names the
producing node and every node after it, up to the record's `enter`, and the runtime
deletes those from `state.skips`.

Every skip in that range was signed by the person who replied `the-loop execute`.
The handoff only pre-unticks the boxes; the reply is the authorization
(decision-068). So a section check on a file overrides a human declaration, without
asking.

Impact in the reported run: `design` and `test-planning` were un-skipped. The walk
entered `design` and blocked on its section gate. The session re-declared a skip,
forced the pointer forward with `graph force`, and later stopped to ask the
developer how to clear a gate they had switched off.

## Steps to reproduce

1. Hand off at *design settled* with `bugfix.md`, `design.md` and `testing-plan.md`.
   Write `design.md` by hand, without the template's "Architecture", "Security
   design" and "Testing strategy" headings. All three hashes match the record.
2. At `phase-selection`, leave `design` and `test-planning` unticked, untick
   `design-approval`, and reply `the-loop execute`.
3. Let `import-handoff` run (`the-loop graph complete <id>`).

## Expected vs actual

- **Expected:** the walk keeps every declared skip and moves past `design-approval`.
  The work item gets one warning that names `design.md` and its missing sections.
- **Actual:** `design` and `test-planning` leave `state.skips`. `handoffDemoted`
  gains `{node: design, artifact: design.md, reason: "required section is
  missing: …"}`. The walk enters `design` and blocks on its exit gate.

## Root cause (confirmed)

Two places, both in the code the issue names:

- `demotion()` in `cli/the_loop/graph/hooks/handoff.py` treats a shape finding from
  `_shape_findings` as the same kind of failure as a missing file or a wrong hash.
  All of them set `found.unskip` (and `found.select` for an opt-in producer).
- `_record_handoff_import` in `cli/the_loop/graph/runtime.py` removes every node in
  `handoffUnskip` from `state.skips`. It does not look at who declared the skip.

The hook's contract says un-skipping is safe because it "only ever adds work". That
is true of the walk's length. It is not true of the declaration: a person chose
that the phase does not run, and the added work can rewrite a file they settled.

The two kinds of failure differ in what they say about the declaration:

| Failure | What it means | Does the declared skip still hold? |
|---|---|---|
| Missing, unreadable, symlinked or wrong `sha256` | The file is not the one the record names | No. The person signed the skip for the record's files |
| Intact file, missing a required section | The file is the one the record names, and is off-template | Yes. Nothing they signed has changed |

## Requirements

### Requirement 1 — A shape finding on an intact carried file changes no skip

**User story:** As the person who answered `phase-selection`, I want the phases I
switched off to stay off when my handed-off spec is intact, so that the-loop does
not redo or rewrite work I settled.

#### Acceptance criteria (EARS)

1. WHEN a carried artifact exists inside the spec directory, matches the record's
   `sha256` and fails its producing node's section check THEN `import-handoff`
   SHALL remove no node from `state.skips`.
2. WHEN criterion 1 applies and the producing node is opt-in THEN `import-handoff`
   SHALL record no opt-in selection for it.
3. WHEN criterion 1 applies THEN the hook SHALL count the artifact as verified,
   SHALL keep checking the artifacts after it, and SHALL append nothing to
   `handoffDemoted`.
4. WHEN every carried artifact is intact THEN the walk SHALL leave `import-handoff`
   for the same node it reaches when no artifact has a shape finding.
5. WHEN an intact artifact with a shape finding is named in `approved-in-chat` and
   the handoff may lock it THEN the hook SHALL lock it as it locks any verified
   artifact. The approval was given to those bytes, and the hash proves the bytes.
6. The hook SHALL still never add a skip.

### Requirement 2 — An integrity failure still demotes

**User story:** As the operator, I want a carried file that is not the one the
record names to restart its phase, so that a tampered or lost spec is never walked
past.

#### Acceptance criteria (EARS)

1. WHEN a carried artifact is missing, cannot be read, is a symlink, lies outside
   the spec directory or does not match the record's `sha256` THEN `import-handoff`
   SHALL demote as it does today: the producing node and every node after it up to
   (not including) `enter` leave `state.skips`, and `handoffDemoted` gains the
   entry.
2. WHEN criterion 1 applies to a file whose producing node is opt-in THEN the hook
   SHALL record the opt-in selection as it does today.
3. WHEN no carried artifact passes the integrity checks THEN the walk SHALL start
   at `brainstorming`, as today.
4. WHEN one artifact has a shape finding and a later one fails an integrity check
   THEN the hook SHALL demote from the later artifact's producing node and SHALL
   still report the shape finding.

### Requirement 3 — The finding reaches a person

**User story:** As the developer who handed off the spec, I want to be told which
headings my file misses, so that I can decide whether to add them.

#### Acceptance criteria (EARS)

1. WHEN `import-handoff` passes with one or more shape findings THEN the runtime
   SHALL record each one in `work-item-state.json` with the artifact, the
   producing node and the reason.
2. WHEN criterion 1 applies THEN the-loop SHALL post one comment on the work item.
   The comment SHALL name each artifact and its missing sections, and SHALL say
   that no phase was re-opened.
3. WHEN the hook runs again on the same files THEN the-loop SHALL NOT record the
   same finding twice and SHALL NOT post the comment again.
4. IF the comment cannot be posted THEN the walk SHALL continue and the failure
   SHALL be recorded as a degradation, as the-loop's other outbound hooks do.
5. The comment and the recorded reason SHALL contain no text taken from the body
   of a carried file. They name the artifact (a fixed name from the chain) and the
   sections (from the compiled graph).
6. The comment's text SHALL live in `cli/the_loop/strings/en.json` (issue-540).

### Requirement 4 — Proof and docs

#### Acceptance criteria (EARS)

1. The fix SHALL include a regression test for the reported case — a *design
   settled* handoff, `design.md` intact and missing sections, `design`,
   `test-planning` and `design-approval` declared skipped — that fails before the
   fix and passes after.
2. The tests that today assert a shape demotion SHALL be rewritten to assert the
   warning, and the integrity demotions SHALL keep their tests unchanged.
3. `docs/capabilities/process-graph.md`, `docs/capabilities/spec-workflow.md` and
   the hook's module docstring SHALL describe the two kinds of failure.

## Security considerations

This change relaxes a check, so it is not "no new attack surface". It is bounded
as follows.

- **Untrusted actors.** The handoff record and the carried files are written
  outside the-loop. The body of a carried file is data: it is hashed and its
  headings are read.
- **Trust boundary kept: integrity.** The `sha256`, existence, symlink and
  containment checks are unchanged and still fail closed (Requirement 2). A file
  that differs from the record still overrides a declared skip.
- **Trust boundary kept: authorization.** No skip is created by this change
  (Requirement 1.6). Every skip that now survives a shape finding was declared by
  an authorized user's `the-loop execute`. The handoff cannot grant one.
- **Abuse case 1 — a hollow spec to dodge a phase.** An actor hands off a
  `design.md` with no real sections so that `design` is skipped. This needs an
  authorized user to reply `the-loop execute` with `design` unticked. That user
  can already skip `design` with no file at all, so the change grants nothing new.
  The warning makes the hollow file visible on the work item (Requirement 3).
- **Abuse case 2 — injected text in the warning.** A carried file tries to put
  text into the-loop's comment through a heading. Requirement 3.5 forbids any
  carried text in the comment or the record.
- **Abuse case 3 — a forged finding.** The state file is agent-writable. A finding
  recorded there is a report only; nothing routes on it.
- **Fail-closed.** An unknown failure kind SHALL be treated as an integrity
  failure and demote.

## Earlier requirements this narrows

- issue-517 R7.3 ("WHEN an artifact fails its shape check THEN the item SHALL start
  at the step that produces that artifact"). It now applies to integrity failures
  only.
- issue-578 R3.4 ("IF a carried file fails its check THEN the hook SHALL demote as
  today"). Its abuse case 5 is a hash mismatch and is unchanged; a *spec approved*
  file that is intact and off-template is now locked and its gates stay skipped.

## Out of scope

- **A section check in `the-loop handoff post` or the handoff skill.** The issue
  names it as a related improvement. It is a second change with its own surface
  (the skill runs where no compiled graph may be present). A follow-up ticket is
  the place for it.
- **`the-loop check --recompute` after a `graph force`.** The unmet `design` gate
  in the report came from the forced pointer, which this fix makes unnecessary.
- **Telling a pre-unticked box from one the developer unticked.** Both are signed
  by the reply and both are kept.

## Open questions

None open. Three were settled while writing this, and a reviewer can reverse any
of them on the pull request:

1. *Should a shape finding demote when the skip came from the handoff's
   pre-unticked box?* No. The reply signs every unticked box, and in the reported
   run `design` and `test-planning` were exactly such boxes.
2. *Should an integrity failure also respect a declared skip?* No. The issue asks
   that tampering is still caught, and a skip signed for the record's files does
   not cover other files.
3. *Should a file with a shape finding still be locked when approved in chat?*
   Yes (Requirement 1.5).
