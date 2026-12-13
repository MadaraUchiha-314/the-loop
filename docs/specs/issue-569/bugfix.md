---
type: bugfix
phase: requirements-definition
workItem: "issue-569"
status: draft
approvedBy: []
severity: medium
collaborators: [engineer]
overrides: {}
---

# Bugfix spec: concurrent spawns for one repository race on the shared clone

> Phase 1 of 3 for a bug (bugfix → design → tasks).
> Ticket: [issue #569](https://github.com/MadaraUchiha-314/the-loop/issues/569).

## The short version

When several work items of one repository start together, each spawn runs
`git clone` into the same shared clone directory. git does not support that: one
clone aborts, its spawn fails, and the directory can be left half-built. Later
spawns accept the half-built directory because the only check is "`.git` exists".

The fix has three parts. The first clone of a repository runs at most once at a
time. A clone that did not finish never sits at the real path. A clone already
broken is detected and repaired without destroying the worktrees that hang off
it.

Check first: Requirement 3, criterion 2. The repair must not delete a broken
clone that live sessions still depend on.

## Summary

`Workspace.ensure_clone` (`cli/the_loop/workspace.py`) has no mutual exclusion and
its validity check, `_is_clone`, only tests that `.git` exists. Observed on
the-loop 21.0.0, macOS, worktree strategy, poller hosted in the service:

- One of three concurrent spawns failed with `git clone exited -6` and
  `BUG: refs/files-backend.c:3188: initial ref transaction called with existing refs`.
  It succeeded on retry one poll cycle later.
- The shared clone was left with `HEAD` at `ref: refs/heads/.invalid`, an empty
  `refs/heads/` and nothing checked out. `git worktree list` reports the main
  entry as `00000000 (error)`.
- Worktrees created from it still work, because objects and `origin` refs are
  present. The damage stays hidden until something needs the clone's own HEAD.
  No later spawn repairs it.

## Steps to reproduce

1. Stop the poller. Make sure the repository has no clone under the workspace root.
2. Add an authorized `the-loop start` comment to three or more armed issues of
   that repository.
3. Start the service. The first poll cycle dispatches all of them within seconds.

```mermaid
sequenceDiagram
    participant A as spawn A
    participant B as spawn B
    participant D as shared clone dir
    A->>D: .git exists? no
    B->>D: .git exists? no
    A->>D: git clone
    B->>D: git clone (same directory)
    D-->>B: abort, exit -6
    Note over D: .git present, HEAD = .invalid
    B->>D: retry: .git exists? yes
    B->>D: git fetch only, clone stays broken
```

## Expected vs actual

- **Expected:** the first clone of a repository happens once however many spawns
  arrive together. Every spawn gets its worktree. An unfinished clone is never
  treated as usable.
- **Actual:** every spawn clones into the same directory. At least one fails:

  ```
  session.spawn_failed  harness=claude will_retry=True
  error=workspace: git clone exited -6: Cloning into '<workspace-root>/<host>/<owner>/<repo>'...
  BUG: refs/files-backend.c:3188: initial ref transaction called with existing refs
  ```

  The shared clone can stay half-built for good.

## Root cause (confirmed by reading the code)

Two defects in `cli/the_loop/workspace.py`:

1. **No mutual exclusion.** `ensure_clone` checks `_is_clone`, then clones. Nothing
   stops a second caller from passing the check before the first clone finishes.
   The dispatcher calls `Workspace.prepare` once per spawn, with no lock per
   repository.
2. **A weak validity check.** `_is_clone` returns `True` as soon as `.git` exists.
   git creates `.git` at the start of a clone, so an interrupted or aborted clone
   passes the check, and `ensure_clone` then only runs `fetch`.

`ensure_workitem_clone` (clone strategy) uses the same `.git`-exists test, so an
interrupted clone there is also accepted. It has no shared directory, so it does
not race across work items.

## Requirements

### Requirement 1 — one first clone per repository

**User story:** As an operator, I want many work items of one repository to start
together, so that a restart after downtime does not fail spawns.

#### Acceptance criteria (EARS)

1. WHEN two or more spawns for the same repository call `ensure_clone` at the same
   time and no clone exists THEN the system SHALL run `git clone` for that
   repository exactly once, and every caller SHALL receive the same usable clone.
2. WHILE one caller clones or fetches a repository's shared clone, the system
   SHALL make other callers for that repository wait, in the same process and in
   other processes on the same machine.
3. The system SHALL NOT make a caller for one repository wait on a clone or fetch
   of a different repository.
4. IF a caller cannot get exclusive access within the spawn's git timeout THEN the
   system SHALL raise `WorkspaceError`, so the existing fail-and-retry path
   handles it.
5. The fix SHALL include a regression test that starts concurrent `ensure_clone`
   calls for one repository, fails before the fix and passes after.

### Requirement 2 — an unfinished clone is never at the real path

**User story:** As an operator, I want a crash or failure during a clone to leave
nothing behind that looks like a clone.

#### Acceptance criteria (EARS)

1. WHEN a clone fails, times out or the process dies part-way THEN the shared
   clone path SHALL either not exist or hold the previous complete clone.
2. WHEN a clone fails or times out THEN the system SHALL remove what that clone
   wrote, and SHALL raise `WorkspaceError` as it does today.
3. WHEN a clone was interrupted by a process death THEN the next `ensure_clone`
   for that repository SHALL succeed without operator action.
4. The same two guarantees SHALL hold for the per-work-item clone of the `clone`
   strategy (`ensure_workitem_clone`).

### Requirement 3 — a broken clone is detected and repaired

**User story:** As an operator with a clone broken before this fix, I want the
next spawn to repair it, so that I do not have to stop sessions and delete
directories by hand.

#### Acceptance criteria (EARS)

1. WHEN the shared clone has `.git` but its HEAD does not resolve to a commit
   THEN the system SHALL NOT treat it as a usable clone.
   A per-work-item clone of the `clone` strategy is excluded: a session works in
   it, and a HEAD that does not resolve there can be the session's own unborn
   branch.
2. WHEN the shared clone is found broken THEN the system SHALL repair it so that
   its HEAD resolves, and SHALL keep every registered worktree of that clone
   usable, with its branch, commits and uncommitted files intact.
3. WHEN the repair succeeds THEN the system SHALL log it once at `warning` level
   with the clone path.
4. IF the repair fails THEN the system SHALL raise `WorkspaceError` and SHALL
   leave the directory and its worktrees as they were.
5. The fix SHALL include a regression test that builds a clone in the reported
   state (`HEAD` at `refs/heads/.invalid`, no local branches, one worktree
   attached) and proves the repair and the intact worktree.

### Requirement 4 — nothing else changes

1. WHEN a usable clone exists THEN `ensure_clone` SHALL behave as today: a
   best-effort `fetch --prune origin` whose failure is logged and not raised.
2. The workspace layout, the config keys and the `Workspace` public method
   signatures SHALL stay unchanged.

## Security considerations

The bug is not exploitable for access or data exposure. It is an availability
defect: any authorized user who starts several items at once can trigger it by
accident.

- **Untrusted actors:** none new. The repository coordinates reach `Workspace` as
  a `RepoTarget` the dispatcher has already validated; path components pass
  `_safe_component`. This change takes no new input.
- **Trust boundary touched:** the filesystem under the workspace root. The fix
  adds lock files, temporary clone directories and a repair step there.
- **Abuse cases, as acceptance criteria:**
  1. The system SHALL create lock files and temporary clone directories only
     inside the workspace root, at paths derived from the validated `RepoTarget`.
  2. The system SHALL delete only directories it created for an unfinished clone.
     The repair SHALL NOT delete the shared clone or any worktree.
  3. A caller that cannot get the lock SHALL fail with `WorkspaceError` after the
     timeout (Requirement 1.4). A stuck clone therefore cannot block every later
     spawn of that repository for ever. The lock SHALL be released by the
     operating system when its holder dies, so no stale lock survives a crash.
- **Fail closed:** a directory that fails the validity check is never handed to a
  session as a clone. When repair fails the spawn fails and is retried.
- **Secrets:** none read, written or logged. Clone URLs are logged as today.

## Out of scope

- Changing how the poller batches or orders dispatches after downtime.
- Locking worktree creation (`git worktree add`). git serialises it with its own
  lock, and the report shows no failure there.
- Repairing clones broken in other ways (corrupt objects, missing `origin`).
- Locking across machines. The workspace root is local to one instance.
- A command for an operator to repair or rebuild a clone on demand.

## Open questions

None. The ticket's three suggested fixes map to Requirements 1, 2 and 3. One
choice differs from the ticket: it suggests rebuilding a broken clone, and
Requirement 3.2 asks for a repair that keeps attached worktrees, because a
rebuild would cut live sessions off from their git data. The design settles how.
