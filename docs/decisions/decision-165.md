<!-- Written per the `the-loop:writing` skill. -->

# Decision 165: The repository root of a spawn directory is always pre-trusted

- **Status:** accepted
- **Date:** 2026-12-13
- **Deciders:** MadaraUchiha-314 (proposed it in the ticket), the-loop (the design)
- **Work item:** [issue-570](https://github.com/MadaraUchiha-314/the-loop/issues/570)
  (PR #572)
- **Spec:** [`docs/specs/issue-570/`](../specs/issue-570/)
- **Related:** revises [decision-052](decision-052.md) (issue-136);
  [decision-037](decision-037.md) (issue-90)

## The short version

The pre-spawn trust step writes `hasTrustDialogAccepted` on the repository root of the
spawn directory, under both values of `routing.harnessTrust.scope`. `scope` now decides
one thing only: whether the workspace root is trusted as well.

## Context

Decision-052 put the trust key on the exact spawn directory, because the check that
gates Claude Code's trust dialog read that key with no ancestor walk. Claude Code
(seen on 2.1.345) now treats a git worktree as part of its repository and reads the key
of the main worktree instead. Every worktree spawn into a repository that ships
`.claude/settings.json` grants stopped on the dialog, although every key decision-052
asked for was written.

## Decision

- **The trust store reads the checkout's `.git` entry** to find the main worktree of the
  spawn directory, and adds its key to the same write. It runs no program: the lookup is
  the one the Codex adapter already had, moved into the trust module and shared. The lookup is in the store, so every caller of the trust step
  gets it, standing sessions included.
- **Under every scope.** `scope: directory` no longer means "one entry per work item".
  It means "not the workspace root". The repository root is the directory the dialog
  itself names, and no narrower key removes the dialog.
- **Guarded.** A repository root that is `/` or the home directory is refused with a
  warning. No answer (not a repository, a bare one, unreadable or malformed metadata, a root
  that is not a directory) writes
  nothing extra and does not fail the spawn.
- **Trust flag only.** `hasCompletedProjectOnboarding` stays on the spawn directory.
- **Everything decision-052 writes is still written**, for older Claude Code builds.

## Alternatives

| Alternative | Why not |
|---|---|
| The dispatcher passes the workspace's shared-clone path | Covers dispatcher spawns under the worktree strategy only; not standing sessions or subdirectories |
| A third `scope` value that leaves the repository root out | It would only select the state in which a worktree spawn cannot start unattended; `enabled: false` already turns the step off |
| Run `git worktree list` to find the root | Preparing an environment runs no program in this codebase; it would add a timeout, a git dependency and inherited `GIT_*` variables to guard |
| Trust the bare repository of a bare-repository worktree | Which key Claude Code reads there is not known; nothing is trusted on a guess |

## Consequences

- Under `scope: directory`, trusting one work item's worktree trusts the shared clone,
  and through it the other worktrees of that repository.
- Each spawn reads a few small files more.
- When Claude Code changes which key it reads again, this step has to follow it.
