---
type: design
phase: design
workItem: "issue-564"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Design: a respawn re-prepares a missing checkout instead of stalling at the trust prompt

> Phase 2 of 3 (bugfix → design → tasks). Derives from [`bugfix.md`](bugfix.md), and is
> reviewed with [`testing-plan.md`](testing-plan.md).

## The short version

The respawn gets one new step at its start: **checkout check**. It runs after the
harness adapter is found and before trust seeding, the resume and the spawn. A recorded
checkout that exists passes through untouched. A missing one is prepared again by the
same workspace component a first spawn uses, for the repository of the session's own ref.
If it cannot be prepared, the respawn stops there: one error event, one comment on the
work item, and no harness process.

Two guards sit lower down, so the silent `$HOME` fallback cannot come back through
another caller. The trust step refuses a directory that does not exist. The tmux runner
refuses to spawn into one.

Start at *Architecture*, then *Security design*.

```mermaid
flowchart TD
    D["delivery finds the session dead"] --> A{"harness adapter<br/>available?"}
    A -->|no| X1["dispatch.failed (unchanged)"]
    A -->|yes| C{"checkout check:<br/>recorded directory exists?"}
    C -->|yes| T
    C -->|no| W{"workspace root configured<br/>and the session's repository known?"}
    W -->|no| F["session.respawn_failed<br/>+ comment on the work item<br/>no spawn, no retry"]
    W -->|yes| P["workspace prepare<br/>(same step as a first spawn)"]
    P -->|fails| F
    P -->|ok: workspace.prepared| T["trust seeding<br/>(refuses a missing directory)"]
    T --> R["resume, else fresh spawn<br/>(tmux refuses a missing directory)"]
    R --> S["session.respawned<br/>record keeps the prepared directory"]
```

## Interfaces

Everything here is observable: events, a comment, and a failed spawn result. No new
command, flag or config key.

| Interface | Change |
|---|---|
| Event `workspace.prepared` | Also emitted by a respawn that rebuilt the checkout. It carries a new field `respawn: true` so the two cases can be told apart. |
| Event `session.respawn_failed` (new) | Error level. Fields: `work_item`, `harness`, `cwd` (the missing directory), `reason` (`no-workspace` \| `no-repository` \| `workspace-failed`), `error` (the workspace error text, when there is one), `gh_event`, `delivery_id`, `will_retry: false`. Its description goes in `strings/en.json` like every event type. |
| Event `workspace.trust_failed` | Also emitted when the directory to trust does not exist; `error` says so. `workspace.trusted` is no longer emitted for such a directory. |
| Event `session.respawned` | Unchanged fields. Its record now holds the prepared directory when that differs from the old one. |
| Comment on the owning work item | One marked comment per failed respawn: the checkout at `<cwd>` is gone, why it could not be made again, that the event was not handled, and how to recover. Text in `strings/en.json`. |
| Tmux spawn result | A spawn (fresh or resume) whose working directory does not exist fails with an error naming the directory, before any tmux command runs. |

### Which repository and branch the new checkout uses

- **Repository:** the repository of the respawned session's own ref, derived the way
  `sessions stop` and cleanup derive it (a Jira work item maps through its project). The
  triggering event's repository is not used: an event from a pull request in another
  repository can reach a work item's session (`sessionPerPr: never`).
- **Branch:** the triggering event's pull-request head branch, only when that event is a
  pull-request event in the same repository. Otherwise none, which gives the same
  detached default-branch checkout a first spawn of an issue gets. The agent's own
  branch is on the remote (its pull request is open), and the resumed conversation knows
  its name.
- **Slug:** the session's own ref, so the path is the one a first spawn made. When the
  configuration has not changed, the prepared directory equals the recorded one, and
  the resume finds its transcript.

### Recovery text in the comment

- With a workspace root that failed: the next comment on the work item tries again.
- Without a workspace root or a repository: recreate the directory, or run
  `the-loop sessions reset --work-item <ref>` and start the work item again.

## Architecture

The change is three local edits, each in the component that owns the fact.

1. **Dispatcher, respawn path.** The checkout check is a new step inside the existing
   respawn. It sits after the adapter check, so a respawn that would fail anyway for a
   missing harness CLI does not clone first. It sits before the lifecycle `session_spawn`
   hook and trust seeding, so both see the directory the harness will really run in. The
   rest of the respawn reads the checked directory instead of the record's field.
2. **Dispatcher, trust step.** The step that asks the adapter to pre-seed its config
   checks the directory first. A missing directory is reported as a trust failure and
   nothing is written. This covers first spawns and pull-request endpoint spawns too.
3. **Tmux runner.** The one spawn method that every tmux spawn goes through checks the
   working directory before it builds or runs the command. The failure flows through
   the callers' existing "spawn failed" handling.

**Failure handling.** A failed checkout check behaves like the existing "dead session
holds the name" skip (issue-146): the delivery id stays claimed, so the event is not
retried in a loop; the next event tries again. The respawn returns "not delivered". For
a pull request's own session the work item's session is told `respawn-failed`, as for
the respawn's other failures (issue-538).

**Why the delivery is not retried.** A workspace failure is often a network error that a
retry could fix. But every retry would post the comment again, and a retry storm on a
flaky remote is worse than one clear comment. A person's next comment is the retry.

## Technology choices

None new. The checkout is made by the existing workspace component (clone or worktree
strategy, `issue-76`), the comment by the existing marked-comment helper, the text by
`the_loop.strings` (issue-540).

## UI/UX design

n/a — the-loop has no product UI. The one human-facing surface is the comment text.

## Security design

| Trust boundary (from `bugfix.md`) | How it is enforced |
|---|---|
| Event payload → which repository is cloned | The repository is derived from the session's recorded ref and the config, never from the payload. |
| Event payload → which branch is checked out | Taken only from a pull-request event in the same repository, exactly as a first spawn takes it. `Workspace` already rejects unsafe host, owner, repo and slug components, and git rejects an invalid ref. |
| Repeated events → repeated work | No automatic retry. One failure = one event + one comment. |
| Trust config ← directory path | Nothing is written for a directory that does not exist, so a trust entry can never wait for an attacker-created path. |

Abuse cases:

| # | Case | Outcome |
|---|---|---|
| A1 | A commenter floods a cleaned-up work item | Each comment tries one checkout. A success is the normal respawn. A failure is one comment each, as the comments themselves are. No loop. |
| A2 | A payload names another repository | Ignored for the checkout (repository from the record). |
| A3 | A payload names a hostile branch name | Same validation as a first spawn; a bad ref fails the git command, which falls back to the default branch. |

The comment names the checkout directory under the operator's workspace root and the
git error text. Both are already in the event log; git errors do not carry credentials
(the clone URL is the public https/ssh form). No token is added anywhere.

## Testing strategy

- **Unit:** the tmux runner refuses a missing directory (fresh and resume); the trust
  step refuses a missing directory and emits `workspace.trust_failed`.
- **Integration (dispatcher, fake tmux, real temporary directories):** the reported
  scenario — record whose checkout was deleted, session dead, a comment arrives —
  shows `workspace.prepared` before the spawn and the spawn runs in the prepared
  directory; each failure reason of R2 spawns nothing, emits `session.respawn_failed`,
  posts one comment and leaves the delivery claimed; an existing checkout respawns
  exactly as before.
- Existing respawn tests that used made-up paths are moved to real temporary
  directories, since a made-up path is now (correctly) a missing checkout.

See [`testing-plan.md`](testing-plan.md).

## Open questions

None.

## Review comments

None yet.
