---
type: evidence
workItem: issue-566
---

# Critic review: save a work item on one machine and resume it on another

The operator's policy asks for one critic round (`criticReviewCount: 1`) with the one
configured critic. A first run started in another checkout, saw an empty diff and
reviewed nothing; it is recorded as unavailable and does not count. The second run read
the pull request's diff.

## Review cycles

| Round | Reviewer | Outcome | Findings → disposition | Link |
|-------|----------|---------|------------------------|------|
| — | `codex/gpt-6.1-sol` | unavailable | Ran in the critic's default directory, not this checkout: empty diff, nothing reviewed. Re-run with the checkout named. | — |
| 1 | `codex/gpt-6.1-sol` | 5 new findings, 78 s | 1 an ownership check up to 15 s old reused for a later start or paste → fixed. 2 the lease write ignored the state it was decided on → fixed. 3 a failed checkout-list update was ignored → fixed. 4 production comments cite requirement ids and spec files → fixed, about 200 citations removed. 5 `design.md` holds algorithm detail → declined: the passages state guarantees and the arbitration choice approved at the design gate, and the design is locked. Fixes in `65f7152d`, with 16 tests. | [PR comment](https://github.com/MadaraUchiha-314/the-loop/pull/567#issuecomment-7515473201) |
