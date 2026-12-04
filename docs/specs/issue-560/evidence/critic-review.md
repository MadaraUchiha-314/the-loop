---
type: evidence
workItem: "issue-560"
---

# Critic review: a collaborator grant reaches every pull request bound to its work item

The operator's policy allows one critic round. The machine offers one critic,
`codex` (`the-loop critic list`).

## Review cycles

| Round | Critic (`<harness>/<model>`) | Outcome | Findings → disposition | Link |
|-------|-----------------------------|---------|------------------------|------|
| 1 | `codex/gpt-6.1-sol` (87 s; 68,665 input and 2,445 output tokens) | new findings (2) | C1, high: an event accepted on a grant kept all its metadata-derived refs, and the dispatcher delivers to every session a ref resolves to, so a grant on W reached any work item the pull request's description names (criterion 2.3) → will-fix, fixed: a collaborator's event is narrowed to the refs the grant covers, on both ingress paths, with a new scenario that was red first. C2, low: `design.md` § Architecture held an implementation algorithm ("Order and cost") → fixed in part: the paragraph now states cost and who can trigger it; the flowchart stays because it states the authorization rule under review | [PR comment](https://github.com/MadaraUchiha-314/the-loop/pull/561#issuecomment-7413671895), commit `ccbc407` |

**Stated gap:** the policy's single round is used, so the critic did not re-read the fix
for C1. The fix only removes refs from an event; it is covered by the new scenario and
by the unit test of the covered refs.
