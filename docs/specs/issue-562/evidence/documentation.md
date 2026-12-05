---
type: evidence
workItem: "issue-562"
---

# Documentation: a pull request's events are posted in its work item's declared room

## Capability docs

| Capability doc | What changed | History row |
|----------------|--------------|-------------|
| [`docs/capabilities/channels.md`](../../../capabilities/channels.md) | A new rule under *Current behaviour*: the room owner, what "bound" means, the labelled top-level message, the one pointer in a central thread, where a reply goes, the `subjects` map, the fail-closed answers and the private-repository property. One sentence in the Jira mirror rule | `issue-562` row added |

## Documentation

| Document | What changed |
|----------|--------------|
| [`docs/guide/slack.md`](../../../guide/slack.md) | *A room for one work item* says the room carries the linked pull requests, how to tell their messages apart, where a mention under one goes, and that a claim-only pull request stays in the central channel |
| [`skills/the-loop/reference/automation.md`](../../../../skills/the-loop/reference/automation.md) | The collaboration-channel rule in the operating-model skill states that the room carries the bound pull requests' events |

`README.md` is unchanged: it does not describe where a pull request's comments are
posted. No decision record is added: the change applies issue-375 and issue-560 and
decides nothing new about either. The label's wording is two strings in
`cli/the_loop/strings/en.json`, added with the code.
