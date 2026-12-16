---
type: design
phase: design
workItem: "issue-569"
status: draft
approvedBy: []
overrides: {}
---

# Design: concurrent spawns for one repository race on the shared clone

> Phase 2 of 3 (bugfix → design → tasks). Derives from
> [`bugfix.md`](bugfix.md).

## The short version

Every clone the workspace makes goes through one guarded path with three
properties. A lock file per clone destination lets one caller at a time check,
clone, repair or fetch. A new clone is built in a staging directory and renamed
into place only when git reports success. A destination whose HEAD does not
resolve is repaired in place with git's own commands, never deleted.

Nothing an operator configures or calls changes. The workspace root gains two
hidden directories, `.locks/` and `.clone-staging/`.

Start at Architecture for the flow, then Technology choices for the one decision
that departs from the ticket: repair in place instead of rebuild.

## Interfaces

- **CLI:** No change.
- **Configuration:** No change. The lock wait uses the timeout the caller
  already passes for git commands (`dispatchTimeoutSeconds`).
- **API and schema:** No change. A lock timeout surfaces as the existing
  `session.spawn_failed` event with `will_retry`, like any other workspace error.
- **Persisted formats:** two new directories under the workspace root, both
  owned by the-loop and safe to delete while no spawn is running:

  | Path | Holds | Lifetime |
  |---|---|---|
  | `<root>/.locks/<destination relative to root>.lock` | an empty lock file per clone destination | kept; never removed |
  | `<root>/.clone-staging/<destination relative to root>/` | one directory per clone attempt | emptied after the attempt, and by the next caller |

  The existing layout (`<host>/<owner>/<repo>`, `.worktrees/`, `.work-items/`)
  is unchanged.
- **User-visible behaviour:**
  - Concurrent starts of one repository all succeed; later callers wait for the
    first clone, then fetch.
  - A repaired clone logs one `warning` naming the path.
  - A caller that waits longer than its timeout fails with a workspace error
    naming the lock file, and the spawn is retried as today.

## Architecture

The guarded path sits inside the workspace module. Both strategies use its
lock and staging: the shared clone of the `worktree` strategy and the
per-work-item clone of the `clone` strategy. Only the shared clone is checked
and repaired. Worktree creation stays outside the lock.

```mermaid
flowchart TD
    A[caller wants a clone at destination] --> L[take destination's lock, wait up to timeout]
    L -- timeout --> E[WorkspaceError, spawn retried]
    L --> C{destination has .git?}
    C -- no --> S[remove stale staging, clone into staging]
    S -- git failed --> X[remove staging, WorkspaceError]
    S -- ok --> R[rename staging to destination]
    C -- yes --> V{shared clone whose HEAD does not resolve?}
    V -- no --> F[best-effort fetch, as today]
    V -- yes --> P[repair in place]
    P -- failed --> E2[WorkspaceError, directory untouched]
    P -- ok --> W[log warning]
    R --> U[release lock, return destination]
    F --> U
    W --> U
```

Why this arrangement:

- **One lock covers check, clone, repair and fetch.** The race is between the
  check and the clone, so the check must be inside the lock. Fetch is inside it
  too, because concurrent fetches into one repository contend on git's ref locks.
- **The lock is keyed by destination, not by repository.** Two repositories never
  share a lock (Requirement 1.3), and the same helper serves both strategies.
- **Staging is a folder per destination, with a fresh directory per attempt.**
  Anything found in the folder on entry is left over from a dead process, so
  the holder removes it before cloning (Requirement 2.3). The lock dies with
  its process but a `git clone` it started may live on; a directory per attempt
  keeps such an orphan from sharing a directory with the next attempt.
- **Rename is the commit point.** Staging and destination are on the same
  filesystem, so the rename is atomic: the destination is absent or complete
  (Requirement 2.1).
- **Repair never deletes.** Worktrees keep their git data inside the shared
  clone's `.git`. The repair fetches from origin and points the clone's HEAD,
  detached, at the tip of origin's default branch. It writes only the clone's own
  HEAD, index and files; it touches no branch and no worktree entry
  (Requirement 3.2).
- **A session's own clone is never repaired.** Nobody works in the shared clone,
  so a HEAD that does not resolve there can only be an aborted clone. In a
  per-work-item clone it can be the session's unborn branch, and moving HEAD
  would disturb live work. Staging already keeps new clones of that kind whole.
- **An empty origin is not a broken clone.** When origin has no commits, HEAD
  cannot resolve and there is nothing to repair. The clone is accepted, as today.

The order of operations a waiter sees:

```mermaid
sequenceDiagram
    participant A as spawn A
    participant B as spawn B
    participant K as lock
    participant D as destination
    A->>K: acquire
    B->>K: acquire (waits)
    A->>D: clone via staging, rename
    A->>K: release
    K-->>B: acquired
    B->>D: valid clone, fetch only
    B->>K: release
```

## Technology choices

| Choice | Chosen | Alternatives | Why |
|---|---|---|---|
| Mutual exclusion | An advisory file lock (`flock`) per destination, polled without blocking until the caller's timeout | An in-process lock keyed by path; a lock directory made with `mkdir` | `flock` excludes threads and processes alike, and the kernel drops it when the holder dies, so there is no stale lock. The repository already uses it this way for the per-item lock and the run lock. An in-process lock misses a second process on the same root. A `mkdir` lock survives a crash. |
| Platform without `flock` | An in-process lock only | Fail the spawn | The run lock already degrades this way. Losing cross-process exclusion there is better than refusing to spawn. |
| Lock file location | `<root>/.locks/…`, mirroring the destination's path | A sibling `<repo>.lock` | A sibling can collide with a repository of that name. The root already keeps its own state in dot-directories. |
| Atomic clone | Clone into `<root>/.clone-staging/…`, then rename | Clone in place and delete on failure | Delete-on-failure does not cover a killed process. A rename does. |
| Broken clone | Repair in place: fetch, then detach HEAD at origin's default branch | Delete and clone again (the ticket's suggestion) | A rebuild removes `.git/worktrees/`, which cuts every live session's worktree off from its branch and commits. The reported state has all objects and remote refs; only HEAD is wrong. |
| Repaired HEAD | Detached | Check the default branch out | A worktree may already hold that branch, and git refuses one branch in two trees. A detached HEAD resolves, which is all the clone needs: worktrees are created from `origin/<branch>`. |
| Validity test | `.git` exists and HEAD resolves to a commit, or origin has no commits | Compare HEAD with `refs/heads/.invalid` | The placeholder name is a git internal and only one of the ways a clone can stop early. |

No decision record: the choices are local to one module and follow patterns
already recorded for the run lock and the per-item lock.

## UI/UX design

N/A. No user-facing surface.

## Security design

- **Trust boundary — the filesystem under the workspace root:** the one boundary
  `bugfix.md` names. It is enforced by three mechanisms below: every path the
  change writes is derived from the destination relative to the root, the only
  directory it deletes is its own staging path, and every wait is bounded.
- **AuthN/AuthZ:** No change. The workspace acts after the dispatcher has
  authorized the event.
- **Input validation & injection surfaces:** no new input. Lock and staging
  paths are the destination's path relative to the workspace root, and the
  destination is built from repository coordinates and a slug that already
  passed the workspace's path-component validation. git is run with an argument list, never a shell.
- **Secrets handling:** none. Lock files are empty.
- **Least privilege:** lock files are created owner-only. Nothing outside the
  workspace root is written.
- **Fail-closed behaviour:**
  - Lock not acquired in time: workspace error, no git command runs.
  - Clone fails: staging removed, destination absent, workspace error.
  - Repair fails: workspace error, the directory is not handed to a session.
- **Abuse-case coverage:**

  | Abuse case (bugfix.md) | Mechanism | Negative test |
  |---|---|---|
  | 1. Files only inside the root | Paths derived from the destination relative to the root; a destination, lock or staging path that leaves the root is refused, also when a symlinked parent leads out | a destination outside the root raises; a symlinked staging parent raises and the directory it points at is untouched |
  | 2. Delete only our own unfinished clone | The only directory removed is the staging path; repair runs no delete | a failed clone leaves the destination absent and a sibling repository intact; a repair leaves a worktree's uncommitted file in place |
  | 3. No permanent block, no stale lock | Bounded wait; kernel-released `flock` | a held lock makes a second caller raise after its timeout; a lock file left by a finished holder does not block |

## Testing strategy

Unit tests in the existing workspace test module prove every requirement against
real git and local repositories, with no network. A concurrency test starts
several callers for one repository behind a barrier and asserts one clone ran
and all callers got a usable clone; it fails on today's code (Requirement 1.5).
A repair test builds the reported state (HEAD at `refs/heads/.invalid`, no local
branches, one worktree with a commit and an uncommitted file) and asserts the
clone resolves and the worktree is unchanged (Requirement 3.5). Further tests
cover a failed clone, a stale staging directory, the lock timeout, an empty
origin, a different repository not waiting, and the `clone` strategy. The
existing workspace and dispatcher tests prove Requirement 4. No contract or
integration scenario changes: the dispatcher's view of the workspace is the same.

## Open questions

None.

## Review comments
