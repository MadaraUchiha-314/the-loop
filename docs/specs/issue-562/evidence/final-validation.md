---
type: evidence
workItem: "issue-562"
---

# Final validation: a pull request's events are posted in its work item's declared room

Summarised from the executed verification in
[`testing-plan.md`](../testing-plan.md) § Verification results. The first table maps the
ticket's acceptance; the second maps the criteria of `bugfix.md`.

## Final validation evidence

| Acceptance (ticket #562) | How it was proved | Where |
|----------------------|-------------------|-------|
| A work item that declares a room and a session-linked pull request in another repository: a human comment and an agent comment on the pull request, through the poller and through the webhook router, are each posted in the room | One parametrized scenario, four cases. All four failed on the unfixed code, where each comment went to the central channel, and pass on the fix | [`red-green.md`](red-green.md) |
| The same test without a declaration posts where it does today | Two cases, poller and webhook: the root and the reply in the central channel, a binding for the pull request there and none for the work item. They passed before the fix and pass after it with the same assertions | [`red-green.md`](red-green.md) |
| `docs/capabilities/channels.md` states the rule | A new rule under *Current behaviour* and an `issue-562` history row | [`documentation.md`](documentation.md) |

| `bugfix.md` criterion | How it was proved | Where |
|---|---|---|
| 1.1 to 1.4, 1.7 | the four regression cases, red then green | [`red-green.md`](red-green.md) |
| 1.5 | a stall notice and a question from a pull request's session are posted in the room; the notice is edited there and keeps its label. The design lists every event that carries a pull request's ref | [`integration.md`](integration.md), `design.md` |
| 1.6, 3.5 | after the declaration is cleared the next comment goes to the central channel and nothing holds the room | [`integration.md`](integration.md) |
| 2.1, 2.2, 2.4 | the "no declaration" cases; an instance with no declaration never reads the records; no existing test changed and the whole suite passes | [`red-green.md`](red-green.md), [`unit.md`](unit.md), [`checks.md`](checks.md) |
| 2.3 | a pull request that only names the work item, and already has the session binding a routed event writes, is not posted in the room; the session binding and the ledger are each shown not to be a proof | [`security-tests.md`](security-tests.md), S1 |
| 2.5 | the Jira mirror has the same defect and asks the same lookup: a linked pull request's comment is mirrored, a claim-only one is not | [`integration.md`](integration.md) |
| 3.1 to 3.3 | after a pull request's post the room is declared by the work item alone, the pull request holds no conversation and no declaration, and a top-level message is attributed to the work item | [`security-tests.md`](security-tests.md), S3 |
| 3.4 | the long form of a pull request's comment follows in the thread of its short message, all in the room | [`integration.md`](integration.md) |
| 4.1, 4.2 | the message opens with a line naming `octo/service#281`, linked to it and built from the ref; the ticket's own message has no such line | [`integration.md`](integration.md) |
| 5.1, 5.2, 5.4 | a reply in the thread of a labelled message is attributed to the pull request, and the session registry serves that ref with the pull request's endpoint, or with the work item's record when sessions are not split. A reply that names another ref is delivered by its thread alone | [`integration.md`](integration.md), [`security-tests.md`](security-tests.md), S5 |
| 5.3 | an unauthorized member is refused there as under one of the work item's messages; a collaborator on the work item is heard; a collaborator on another work item and a member granted on the pull request alone are refused | [`security-tests.md`](security-tests.md), S4 |
| 6.1 to 6.3 | a pull request with a central thread gets one pointer there over two events, loses its binding, and is still posted in the room when the pointer fails | [`integration.md`](integration.md) |
| 7.1 | the capability doc, the Slack guide and the operating-model skill state the rule | [`documentation.md`](documentation.md) |

**Not proved by a live run:** no test used a real Slack workspace or two real GitHub
repositories (testing-plan row T4, `n/a`). The scenarios drive the real channel, poller,
router and inbound pipeline against the fake Slack client. The reply scenarios stop at
the delivery seam and do not type into a tmux pane.

**A limit a reviewer should know:** a pull request's events move to the room only when
the-loop linked the pull request and its work item has a live session on this machine.
That is narrower than the ticket's wording, "the session binding and the pull-request
ledger". The security review showed that a routed event writes both of those for a pull
request that only names a work item, so neither can be trusted alone
([`security-review.md`](security-review.md)).
