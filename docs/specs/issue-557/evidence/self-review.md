---
type: evidence
phase: needs-review
workItem: issue-557
---

# Self-review: quiz only

> The `self-review` node's proof. The operator's policy (`the-loop critic policy`) is two
> self-review rounds at most, stopping on a round with no new finding.

## Review cycles

| Round | Reviewer | Outcome | Findings → disposition | Link |
|-------|----------|---------|------------------------|------|
| 1 | `[claude/fable-5.2]`, a fresh reviewer over the whole diff against the spec | new findings: 11, none high | See the table below | [PR comment](https://github.com/MadaraUchiha-314/the-loop/pull/558#issuecomment-7294335153) |

### Round 1

The reviewer found no way for a commenter who is not an authorized user to do more than
add their login to the record, get a reaction, and cause the banner block to be
rewritten.

| # | Finding | Severity | Disposition | Commit |
|---|---|---|---|---|
| 1 | A failed read of the fallback comment was treated as "gone", so another comment was posted | medium | fixed: only a 404 means gone | `e000ff58` |
| 2 | `quiz-published` accepted a record with `Location` `none` and questions | medium-low | fixed | `567ad9eb` |
| 3 | The banner was written with LF into a CRLF description on replace, costing one redundant write | low | fixed | `0ab891d1` |
| 4 | A `#` line inside a code fence was read as the next heading when placing the banner | low | fixed | `27a0a88e` |
| 5 | A whitespace-only description edit was dropped as the-loop's own | low | fixed: a banner block must be on one side. Text typed inside the marker pair is still dropped: the block is the-loop's | `825de186` |
| 6 | The poller baselined a `quiz-taken` reply that was there at first sight | low | fixed | `5d5a5126` |
| 7 | The reviewer-change refresh runs inside the router, before authorization | low | won't fix: bounded, and only for a pull request with a posted code quiz | — |
| 8 | The taken record's lock is per process | low | won't fix: the collaborator roster's guarantee; a lost reply is restored by replying again | — |
| 9 | An event description listed a reason nothing emits | low | fixed | `180ba94e` |
| 10 | The checkbox sentences are Python literals | low | won't fix: a matching vocabulary, compared verbatim with comments already posted | — |
| 11 | `design.md` § Templates and documentation read like a file list | low | fixed | `c4242bc5` |
