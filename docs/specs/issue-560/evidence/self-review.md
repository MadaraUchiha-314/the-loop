---
type: evidence
phase: needs-review
workItem: "issue-560"
---

# Self-review: a collaborator grant reaches every pull request bound to its work item

The operator's policy (`the-loop critic policy`): 2 self-review rounds, 1 critic round,
stop on no new findings.

## Review cycles

| Round | Reviewer | Outcome | Findings → disposition | Link |
|-------|----------|---------|------------------------|------|
| 1 | `[claude/claude-fable-5-2]` | new findings (4) | F1: production-code comments added by the change cited the work item (`issue-560`), and edited comments kept `issue-307` and `decision-074` → fixed, citations removed. F2: the poller's scope docstring said the fallback scope used "this machine's registry"; it uses none → fixed. F3: two edited comments ran past the line width → fixed, re-wrapped. F4: the unit tests of the grant-scope check and the state proof were written after the code, so they had no red run → kept, and their strength shown by two mutation runs (the proof weakened to "any row", then dropped from the check): 4 and 5 tests failed, see `unit.md` | [PR comment](https://github.com/MadaraUchiha-314/the-loop/pull/561#issuecomment-7413671189), commit `26d0424` |
| 2 | `[claude/claude-fable-5-2]` | new findings (1) | F5: the state proof runs `git` and reads the checkout, and any stranger's comment on a registry-bound pull request triggered it → fixed: the rosters are read first, with `test_a_stranger_never_costs_a_proof` | [PR comment](https://github.com/MadaraUchiha-314/the-loop/pull/561#issuecomment-7413671189), commit `1922943` |

Round 2 was the last round the policy allows. It still produced a finding, so the
self-review did not converge on "zero new findings"; the critic round and the security
review followed it.
