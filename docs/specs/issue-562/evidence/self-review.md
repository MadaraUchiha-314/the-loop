---
type: evidence
phase: needs-review
workItem: "issue-562"
---

# Self-review: a pull request's events are posted in its work item's declared room

The operator's policy (`the-loop critic policy`): 2 self-review rounds, 1 critic round,
stop on no new findings.

## Review cycles

| Round | Reviewer | Outcome | Findings → disposition | Link |
|-------|----------|---------|------------------------|------|
| 1 | `[claude/claude-fable-5-2]` | new findings (4) | F1: a collaborator on the work item who replied under a pull request's message was refused, because the speaker check read only the pull request's roster. Before the change the same reply was the work item's and was heard, so criterion 5.3 was broken → fixed: the check also reads the room work item's roster for a reply attributed through the room, with a scenario that fails without it. F2: the pointer left in a pull request's old thread reused the work item's wording and called the room the pull request's "declared collaboration channel" → fixed: a string of its own. F3: the posting path asked for the room owner four times for one event, each a read of the records → fixed: the post asks once inside the lock and reuses the answer for the label. F4: production-code comments and docstrings added by the change cited the work item and requirement ids → fixed: citations removed, the explanations kept | [PR comment](https://github.com/MadaraUchiha-314/the-loop/pull/563#issuecomment-7429753973), commit `6678175` |
| 2 | `[claude/claude-fable-5-2]` | zero new findings | No finding to fix. Two behaviours are stated for the reviewer: a room shows one status reaction for the work item and one for each pull request, and a room whose conversation is still a thread attributes a reply to the work item | [PR comment](https://github.com/MadaraUchiha-314/the-loop/pull/563#issuecomment-7429753973) |

Round 2 produced no new finding, so the self-review converged.
