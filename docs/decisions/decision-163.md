<!-- Written per the `the-loop:writing` skill. -->

# Decision 163: A stale walkthrough is rebuilt when a turn ends, inside the CLI

- **Status:** accepted
- **Date:** 2026-12-12
- **Deciders:** MadaraUchiha-314 (filed the issue, answered the brainstorm's questions
  and approved the requirements and the design on PR #571), the-loop (the design)
- **Work item:** [issue-568](https://github.com/MadaraUchiha-314/the-loop/issues/568)
  (PR #571)
- **Spec:** [`docs/specs/issue-568/`](../specs/issue-568/)
- **Related:** [decision-162](decision-162.md), [decision-161](decision-161.md)

## The short version

`the-loop sessions stop-check` rebuilds a stale walkthrough and refuses the turn until
its explanations are written and committed. No harness hook is added.

Every supported harness already calls that verb when a turn is about to end, so one
place covers Claude Code, Codex and Cursor.

## Context

The author wants the page rebuilt after every push. The first design used the plugin's
after-push hook. On PR #571 the author asked: "Is this hook available in all the
harnesses …? Can we use [the-loop CLI] as a hook instead of relying on the harness
hooks?" The after-push hook exists in Claude Code and Codex only. And a session pushes
with plain `git push`, which no the-loop verb sees.

## Decision

- The check runs inside `sessions stop-check`, in the folder the verb is run in, before
  the service is asked. Only the checkout has the code.
- A work item with no `walkthrough/` folder is not checked. A current page costs one
  digest. Only a page that no longer matches the code is rebuilt.
- The refusal has the stop check's own answer shape, with `reason: "walkthrough-stale"`
  and the command that lists the explanations to write. Each harness wrapper passes its
  text to the session unchanged.
- The check never raises. A rebuild that cannot run refuses the turn and says why.
- `--gave-up` skips the check: that call reports a stop the wrapper already allowed.

## Alternatives considered

- **The plugin's after-push hook.** Rejected: two harnesses of three, and it does not
  see a plain `git push`.
- **A git pre-push hook.** Rejected: it must be installed in every checkout, and an
  agent cannot write explanations inside a hook.
- **A CI job.** Rejected: it could report a stale page and could not write the
  explanations.

## Consequences

- The wrapper lets a turn end after a fixed number of refusals. The gate
  ([decision-162](decision-162.md)) then still fails on a stale page, so nothing stale
  reaches review.
- A rebuild longer than the wrapper's time limit for the verb gets no answer, and the
  wrapper falls back to `the-loop check`. The gate is again the second net.
