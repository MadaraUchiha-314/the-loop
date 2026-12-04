---
type: evidence
workItem: "issue-560"
---

# Documentation: a collaborator grant reaches every pull request bound to its work item

## Capability docs

| Capability doc | What changed | History row |
|----------------|--------------|-------------|
| [`docs/capabilities/webhook-triggers.md`](../../../capabilities/webhook-triggers.md) | The scope of a work-item collaborator grant: the work item and the pull requests it delivers, proven by the `linkedBy: session` row; a claim-only pull request is not covered; every failed proof answers "not a collaborator". The poller's `poll.comment_dropped` event | `issue-560` row added |

## Documentation

| Document | What changed |
|----------|--------------|
| [`docs/cli/commands/add-collaborator.md`](../../../cli/commands/add-collaborator.md) | What the grant covers, and that `sessions link-pr` extends it to a hand-opened pull request |
| [`docs/config/cli/routing-options.md`](../../../config/cli/routing-options.md) | The same scope statement under the collaborator keywords |
| [`docs/config/cli/polling-options.md`](../../../config/cli/polling-options.md) | A refused comment leaves `poll.comment_dropped`, and how to query it |
| [`skills/the-loop/reference/automation.md`](../../../../skills/the-loop/reference/automation.md) | The collaborator rule in the operating-model skill states the new scope |
| [`docs/decisions/decision-159.md`](../../../decisions/decision-159.md) and the index row | New decision record: a grant follows the explicit link, not the claim |

`README.md` is unchanged: it does not describe what a collaborator grant covers.
The event-type description shown by `the-loop events --types` is a string in
`cli/the_loop/strings/en.json`, added with the code.
