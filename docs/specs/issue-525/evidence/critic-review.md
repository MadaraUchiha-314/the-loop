# Critic review — issue-525

Policy (`the-loop critic policy`): `criticReviewCount: 1`, `stopOnNoNewFindings: true`.
Configured critic: `codex` (gpt-6.1-sol).

## Review cycles

| Round | Critic | Scope | Findings | Outcome |
|-------|--------|-------|----------|---------|
| 1 | [codex/gpt-6.1-sol] | `git diff origin/main...HEAD`: every inbound-event path (`on_event`, `on_pr_event`, webhook callers), terminal and `code` nodes with `exit: []`, declared-skip routing on an empty pointer, `NodeReport` consumers, test adequacy | no findings | pass |

A first attempt ran in the wrong directory and reviewed nothing. It is not counted. The
round above ran with `--root`/`--cwd` set to this worktree.

Author's check of the one behaviour change outside the bug: an event at a terminal
`complete` node (also `exit: []`) used to emit `graph.completed` again on every event.
It now writes nothing. No caller relies on the repeat: the outer `implementation` node
waits on inner loops through its own, non-empty chain (`await-inner-loops`).
