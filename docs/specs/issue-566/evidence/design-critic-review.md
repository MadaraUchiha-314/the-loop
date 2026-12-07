---
type: evidence
workItem: issue-566
---

# Design critic review: save a work item on one machine and resume it on another

The operator's policy asks for one critic round (`criticReviewCount: 1`). It ran with
the one configured critic. The findings and what was done with each are in the linked
comment.

## Design critic review

| Round | Critic (`<harness>/<model>`) | Outcome | Findings → disposition | Link |
|-------|-----------------------------|---------|------------------------|------|
| 1 | `codex/gpt-6.1-sol` | 10 findings, 79 s | 1 resume acts before it owns → fixed (held state, lease written before any paste). 2 no arbitration between two writers → narrowed (read, write, read again), residual risk stated. 3 known-comment read misses a newer comment → fixed. 4 pause does not stop a running turn → fixed (post-push comparison). 5 CLI and daemon interleave → fixed (per-item lock). 6 no branch source without a comment → fixed. 7 partial failure leaves sessions working → fixed. 8 fence does not contain untrusted text → fixed (no free text in the message). 9 unbounded waits → fixed. 10 implementation detail in Interfaces → partly declined (persisted formats stay; local record trimmed). | [PR comment](https://github.com/MadaraUchiha-314/the-loop/pull/567#issuecomment-7493215983) |
