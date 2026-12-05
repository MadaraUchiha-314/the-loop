---
type: evidence
workItem: "issue-562"
---

# Critic review: a pull request's events are posted in its work item's declared room

The operator's policy allows one critic round. The machine offers one critic,
`codex` (`the-loop critic list`).

## Review cycles

| Round | Critic (`<harness>/<model>`) | Outcome | Findings → disposition | Link |
|-------|-----------------------------|---------|------------------------|------|
| — | `codex/gpt-6.1-sol` (18 s) | unavailable | The round ran in the daemon's own checkout and not in this work item's, so the critic found no diff and reviewed nothing. It does not count as a round. It was run again with `--root` and `--cwd` set to this checkout | — |
| 1 | `codex/gpt-6.1-sol` (69 s; 64,898 input and 2,191 output tokens) | new findings (4) | C1, high: a reply under a pull request's labelled message accepted a member granted only on the pull request, where the room refused that member before (criterion 5.3, abuse case S4) → will-fix, fixed: such a reply is judged on the room work item's roster in place of the pull request's. C2, high: unreadable session records fell through to the pull-request ledger, which may name an earlier owner → will-fix, fixed: they answer the ref itself. C3, medium: the resolved form of a pull request's stall notice lost its label (Requirement 4) → will-fix, fixed, and the test now asserts the text. C4, low: `design.md` described the reply memory's structure, lookup order and eviction → fixed in part: the structure and eviction are gone; the precedence stays as one sentence because it is the behaviour under review | [PR comment](https://github.com/MadaraUchiha-314/the-loop/pull/563#issuecomment-7429894534), commit `d6ccd12` |

Each of the three tests was red without its fix: with the production change reverted,
`test_a_collaborator_on_the_work_item_is_still_heard_under_a_pull_requests_message`,
`test_a_stall_note_of_a_pull_requests_session_is_posted_and_closed_in_the_room` and
`test_unreadable_session_records_answer_the_ref_itself_whatever_the_ledger_says` failed
(3 failed, 39 passed), and all 42 pass with it.

**Stated gap:** the policy's single round is used, so the critic did not re-read the
fixes. C1 narrows who is heard, C2 narrows when a room is chosen, and C3 adds a line of
text; none of them widens what the change does.
