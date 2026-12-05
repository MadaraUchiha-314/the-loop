# Learning 023: run a critic in the checkout under review, and expect `gate` to be red mid-loop

- **Date:** 2026-12-04
- **Source:** system-feedback
- **Work items:** issue-564

## What happened

The first `the-loop critic run codex` of issue-564 ran in the critic's default
directory, a different checkout of the repository on `main`. The critic reported that
it could not find the branch or the base commit, and reviewed nothing. Its envelope
still said `ok: true`. A retry with `--cwd` set to the work item's worktree produced the
real round, which found a defect (an `OSError` escaping the failure path).

Separately, the pull request's `gate` check failed on four commits in a row. Each time
`the-loop check` reported the work item `UNMET` at the node it had reached
(implementation, verification, critic review, security review), not a defect in the
code. The CI policy then asked for an escalation.

## Learning

- Always pass `--cwd "$PWD"` (the work item's checkout) to `the-loop critic run` from a
  daemon-spawned worktree, and read the critic's output before recording the round: an
  `ok: true` envelope can hold a review that never happened.
- A `gate` failure that names the current node as `BLOCK`/`UNMET` is the loop's
  progress, not a code defect. Diagnose it, change no code for it, say so on the pull
  request, and push each node's record promptly so the gate catches up.
