# fix(issue-525): an event never moves a node whose exit chain is empty — reviewer briefing

Fixes #525.

## The short version

The review loop's `review` step has `exit: []`. A chain with no checks always passes.
Issue-551 made an inbound event read an agent node without recording anything, but it
still let a met gate advance. So the first unrelated event, for example a CI check
30 seconds after the spawn, moved `review` to `follow-up` and posted "ready for
review" before the reviewer had written anything.

Now an inbound event at an agent-owned or `code` node with an empty exit chain is not
evaluated, and nothing is written. Only the session's own `the-loop graph complete`
moves such a node. Every other inbound rule from issue-551 stays as it was.

**What to check:** that no flow needs an event to advance an empty-chain node.

## Review effort

**1**: a 12-line guard in one function, one scenario test and one doc rule.

## Guided tour

1. [`cli/the_loop/graph/runtime.py:1522`](https://github.com/MadaraUchiha-314/the-loop/blob/the-loop/issue-525-empty-chain-event/cli/the_loop/graph/runtime.py#L1522):
   the guard. It applies only when `read_only` is true: an inbound event, at a node that
   is not human-owned, whose exit chain declares no event-reading hook. It returns a
   `wait` report and saves no state.
2. [`cli/tests/test_graph_review.py:883`](https://github.com/MadaraUchiha-314/the-loop/blob/the-loop/issue-525-empty-chain-event/cli/tests/test_graph_review.py#L883): the
   real review loop. An event at `review` leaves the state file byte-identical and posts
   nothing. Then a claim moves the item to `follow-up`. Without the fix, this test fails
   with `'pass' == 'wait'`.
3. [`docs/capabilities/process-graph.md:1164`](https://github.com/MadaraUchiha-314/the-loop/blob/the-loop/issue-525-empty-chain-event/docs/capabilities/process-graph.md#L1164):
   the rule and a history row. Skim.

## What changed (map)

```mermaid
flowchart TD
  E[Event reaches the session] --> G{Pointer's node}
  G -->|human-owned, or a hook reads events| A[Evaluate with the event, as before]
  G -->|agent or code node, exit: empty| N["NEW: not evaluated, nothing written"]
  G -->|agent or code node, real exit chain| R[Read-only evaluation, as issue-551]
  R -->|met| ADV[Advance one boundary]
  R -->|unmet| NO[Nothing written]
  C["Session: the-loop graph complete"] --> ADV
```

## Key decisions & why (education)

- **The guard is in `Runtime._advance`, not in `GraphLink`.** The issue suggested a
  guard in `on_event`, and the first attempt (#528) put one there. Since then, issue-551
  routed every inbound event through `Runtime.advance_on_event` (`inbound=True`). The
  rule therefore needs to live in one place only, and it covers the issue session and
  a pull request's inner loop alike.
- **Only empty chains, not every agent node.** Issue-551 requires that a met exit gate
  still advances on an event (R5.2). For example, a committed self-review record moves
  `self-review` on. A real chain checks real artifacts, so that pass means something. An
  empty chain checks nothing, so its pass is not evidence. Leaving R5.2 alone keeps the
  change small. It also protects any future agent node whose chain is empty.
- **A real exit check on `review` was not chosen.** That check would be "a review-round
  comment exists since the brief". It fixes one node, needs a new hook, and still leaves
  other empty chains open.
- **Side effect at terminal nodes.** `complete` also has `exit: []`. Before, an event
  there emitted `graph.completed` again. Now it is silent. No caller relies on the
  repeat: the outer `implementation` node waits on inner loops through its own chain,
  which is not empty.

## Evidence

- New scenario: red without the fix, green with it.
- `tests/test_graph_review.py` and `tests/test_inbound_readonly_integration.py`: 71 passed.
- Full suite: 8129 passed. The 46 failures come from this daemon session's `THE_LOOP_*`
  environment variables. All 46 pass with those variables unset.
- ruff, pyright, markdownlint: pass. Critic round (codex/gpt-6.1-sol): no findings.
- Records: [`evidence/verification.md`](https://github.com/MadaraUchiha-314/the-loop/blob/the-loop/issue-525-empty-chain-event/docs/specs/issue-525/evidence/verification.md),
  [`evidence/critic-review.md`](https://github.com/MadaraUchiha-314/the-loop/blob/the-loop/issue-525-empty-chain-event/docs/specs/issue-525/evidence/critic-review.md).

## Open questions for the reviewer

None blocking. Please confirm that dropping the repeated `graph.completed` at a terminal
node on each event is acceptable.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
