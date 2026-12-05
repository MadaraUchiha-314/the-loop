---
type: bugfix
phase: requirements-definition
workItem: "issue-564"
status: draft                # draft | in-review | approved
approvedBy: []
severity: high               # a cleaned-up work item with an open PR goes silent
collaborators: [engineer]
overrides: {}
---

# Bugfix spec: a respawn after `sessions cleanup` starts the harness in a missing checkout

> Phase 1 of 3 for a bug (bugfix → design → tasks). Ticket:
> [#564](https://github.com/MadaraUchiha-314/the-loop/issues/564).

## The short version

`the-loop sessions cleanup` deletes a work item's checkout. When a later event respawns
that work item's session, the respawn reuses the recorded checkout path without checking
that it exists. tmux starts the harness in the home directory instead. The harness stops
at its folder-trust prompt, and nobody sees it: the event log says the respawn worked.

The fix: before a respawn starts the harness, it checks the recorded directory. A
missing checkout is made again with the same step a first spawn uses. When that is not
possible, nothing is spawned, the failure is recorded, and the work item gets one comment
that says why. Two guards make the silent fallback impossible: trust is not reported for
a directory that does not exist, and tmux is never asked to start in one.

Check first: Requirement 2 (when the checkout cannot be made) and the Out of scope
section (cleanup is not refused while a pull request is open).

```mermaid
flowchart TD
    E["event finds the session dead"] --> C{"recorded checkout<br/>exists?"}
    C -->|yes| T["seed trust, start harness<br/>(unchanged)"]
    C -->|no, today| H["harness starts in $HOME<br/>stops at trust prompt"]
    C -->|no, after the fix| P["prepare the checkout again<br/>(workspace.prepared)"]
    P -->|ok| T
    P -->|fails| F["no spawn<br/>session.respawn_failed<br/>+ one comment on the work item"]
```

## Summary

A session is respawned when an event finds its tmux session dead (issue-80), and the
respawn resumes the conversation where it can (issue-89). The respawn takes every field
from the dead session's record, the working directory included. Nothing re-checks that
directory.

`sessions cleanup` (issue-186) removes the tmux session, the checkout and the
machine-local record. When the work item's record survives, or is found again, the next
forwarded comment respawns into a path that is gone. The operator saw this with
the-loop 21.0.0, harness `claude`, runner `tmux`, workspace strategy `clone`.

## Steps to reproduce

1. Run a session for a work item that has an open pull request. Let it go idle.
2. Run `the-loop sessions cleanup --work-item <ref>`. The tmux session and the checkout
   are deleted.
3. Post a comment on the pull request.
4. The poller forwards it (`poll.comment_forwarded`) and the dispatcher respawns the
   session (`session.respawned`, `resumed=True`).

## Expected vs actual

- **Expected:** the checkout is made again (`workspace.prepared`) before the harness
  starts. Or, when that cannot be done, the respawn fails with an event and a comment on
  the work item.
- **Actual:**

  ```
  workspace.cleaned            strategy=clone
  session.cleaned              removed=["workspace"]
  control.command              command=cleanup effect=cleaned
  poll.comment_forwarded       ...
  workspace.trusted            cwd=<work-items-root>/<item>/<host>/<org>/<repo>
  session.credentials_inherited
  session.respawned            resumed=True
  ```

  The trust entry is written for a directory that does not exist. tmux falls back to the
  home directory. The harness asks "Is this a project you created or one you trust?",
  and its default answer exits with status 1. Every later comment does the same. No
  `session.turn_started` follows and the agent never replies.

## Root cause (confirmed by reading the code)

`Dispatcher._respawn_tmux` (`cli/the_loop/webhook/dispatcher.py`) passes `session.cwd`
to three steps in order: `_prepare_environment` (trust seeding), `_try_resume` and
`tmux.spawn`. None of them checks that the directory exists:

| Step | What it does with a missing directory |
|---|---|
| `_prepare_environment` | writes a trust entry for it and emits `workspace.trusted` |
| `_try_resume` / `tmux.spawn` | runs `tmux new-session -c <cwd>`; tmux falls back to `$HOME` without an error |
| `tmux.survived` probe | the trust prompt keeps the process alive, so the resume "survives" |

A first spawn does not have this fault, because it calls `_prepare_workspace` before it
starts the harness. The respawn path never calls it.

## Requirements

"The recorded checkout" means the `cwd` of the session record that the respawn reuses.

### Requirement 1 — a respawn makes a missing checkout again before it starts the harness

#### Acceptance criteria (EARS)

1.1 WHEN a respawn finds that the recorded checkout is not an existing directory AND a
workspace root is configured THEN the system SHALL prepare the checkout with the same
workspace step a first spawn uses, before it seeds trust or starts the harness.

1.2 The checkout of criterion 1.1 SHALL be for the repository of the respawned session's
own ref (the work item, or the pull request for a pull request's own session), and not
for the repository the triggering event names.

1.3 WHEN the triggering event is a pull-request event for that same repository THEN the
prepared checkout SHALL be on the pull request's head branch, as for a first spawn.

1.4 WHEN the checkout is prepared THEN the system SHALL emit `workspace.prepared` for it.

1.5 WHEN the prepared directory differs from the recorded checkout THEN the respawned
session SHALL run in, and record, the prepared directory.

1.6 WHEN the recorded checkout exists THEN the respawn SHALL behave exactly as before
this change.

### Requirement 2 — a respawn that cannot get a checkout fails visibly and spawns nothing

#### Acceptance criteria (EARS)

2.1 IF the recorded checkout is missing AND (no workspace root is configured, OR the
workspace step fails, OR the workspace names no repository for the session) THEN the
system SHALL NOT start a harness process.

2.2 WHEN criterion 2.1 applies THEN the system SHALL emit a `session.respawn_failed`
event at error level that names the work item, the missing directory and the reason.

2.3 WHEN criterion 2.1 applies THEN the system SHALL post one comment on the work item
that owns the session. The comment SHALL say that the checkout is gone, that the event
was not handled, and how to recover. It SHALL carry the loop-prevention marker.

2.4 WHEN criterion 2.1 applies THEN the delivery SHALL NOT be released for an automatic
retry, so that one failure posts one comment. A later event SHALL try the respawn again.

2.5 WHEN criterion 2.1 applies to a pull request's own session THEN the work item's own
session SHALL be told, as for any other failed respawn (`respawn-failed`, issue-538).

### Requirement 3 — trust is never reported for a directory that does not exist

#### Acceptance criteria (EARS)

3.1 IF the directory to prepare the harness environment for does not exist THEN the
system SHALL NOT write a trust entry for it AND SHALL NOT emit `workspace.trusted`.

3.2 WHEN criterion 3.1 applies THEN the system SHALL emit `workspace.trust_failed` with
the reason.

### Requirement 4 — tmux is never asked to start a harness in a missing directory

#### Acceptance criteria (EARS)

4.1 IF the working directory given to a tmux spawn is not an existing directory THEN the
system SHALL NOT run `tmux new-session` AND SHALL return a failed result that names the
directory.

4.2 Criterion 4.1 SHALL hold for a fresh spawn and for a resume.

### Requirement 5 — the fix stays fixed

5.1 An integration test SHALL reproduce the reported order (checkout deleted, event
forwarded, session dead) and SHALL show `workspace.prepared` before the harness starts.

5.2 A test SHALL cover each failure reason of criterion 2.1.

## Security considerations

- **Untrusted actors.** Anyone who can comment on the repository can cause a respawn, as
  they can today. The fix adds no new trigger: only an event that already respawns a
  session reaches the new step.
- **Trust boundaries.** The repository and branch of the new checkout come from the
  session's own recorded ref and the-loop's config. Only the branch name of a
  pull-request event in the same repository is taken from the payload, exactly as a first
  spawn takes it. `Workspace` already validates host, owner, repo and slug components.
- **Abuse cases.** (a) A comment flood on a cleaned-up item: each event tries one
  respawn; a failure posts one comment per event and is not retried, so it cannot loop.
  An authorized user who wants the item quiet closes it or stops the poller, as today.
  (b) A crafted payload naming another repository cannot redirect the checkout, by
  criterion 1.2.
- **Fail-closed.** A missing checkout that cannot be made again spawns nothing
  (criterion 2.1). Trust is never seeded for a path that does not exist (criterion 3.1),
  which also stops a trust entry from being written for a directory that an attacker
  could create later.
- **Secrets.** The comment and the event name the directory and the reason. They carry
  no token or credential. The directory is under the operator's workspace root, which the
  `workspace.*` events already name.

## Out of scope

- **Refusing `sessions cleanup` while a pull request is open** (the ticket's suggestion
  4). With this fix a comment after cleanup recovers the session, so the refusal is not
  needed to fix the bug, and it would change a verb the operator uses on purpose. It can
  be a separate work item.
- **Restoring uncommitted work.** Cleanup deletes the checkout by design. The new
  checkout holds what is on the remote.
- **Why the record was found again after cleanup.** The fix works whatever record the
  respawn reuses.

## Open questions

None.
