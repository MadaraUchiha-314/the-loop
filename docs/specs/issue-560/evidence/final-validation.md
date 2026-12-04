---
type: evidence
workItem: "issue-560"
---

# Final validation: a collaborator grant reaches every pull request bound to its work item

Summarised from the executed verification in
[`testing-plan.md`](../testing-plan.md) § Verification results. The first table maps the
ticket's five acceptance criteria; the second maps the criteria of `bugfix.md`.

## Final validation evidence

| Acceptance criterion (ticket #560) | How it was proved | Where |
|----------------------|-------------------|-------|
| A collaborator granted on W has comments delivered on every pull request bound to W's session, in any repository: issue comments, review bodies and inline review comments | Poll: three comments by the collaborator on a linked pull request in another repository are all handed on. Webhook: the router accepts `issue_comment`, `pull_request_review` and `pull_request_review_comment` from the collaborator | [`integration.md`](integration.md), scenarios 1 to 3 |
| A collaborator granted on W has no delivery on a pull request that only claims W and is not bound | A pull request with an `issue-764` branch, with a session binding already written by the routing writer and no state row: refused on poll and webhook, while the linked pull request beside it is delivered | [`security-tests.md`](security-tests.md), S1 and S5 |
| A collaborator still cannot arm an item or issue a control command | The spawn seam answers `collaborator-no-spawn` for the collaborator's comment on a bound pull request. A stop keyword from the collaborator is `control.rejected`, nothing is delivered, and the work item stays started | [`security-tests.md`](security-tests.md), S3 and S4 |
| Every comment refused for its author produces one event naming the actor and the reason | Two poll cycles over a stranger's comment emit one `poll.comment_dropped` with exactly `work_item`, `comment_id`, `actor`, `reason`, `provider` | [`security-tests.md`](security-tests.md), S6 and S7 |
| Regression test: work item in repository A, bound pull request in repository B with an `issue-<n>` branch and no closing reference; the collaborator's comment is forwarded | The test failed on the unfixed code and passes on the fix | [`red-green.md`](red-green.md) |

| `bugfix.md` criterion | How it was proved | Where |
|---|---|---|
| 1.1, 1.5 | the regression scenario, red then green | [`red-green.md`](red-green.md) |
| 1.2, 1.3 | scenarios 2 and 3 | [`integration.md`](integration.md) |
| 1.4 | the revoked-collaborator scenario, both ingress paths | [`integration.md`](integration.md) |
| 2.1, 2.2 | the claim-only scenario; `linkedBy: event` rows prove nothing | [`security-tests.md`](security-tests.md), [`unit.md`](unit.md) |
| 2.3 | a grant on #764 refused on a pull request linked to #900 | [`security-tests.md`](security-tests.md) |
| 2.4 | every unreadable registry or state answers "no" | [`unit.md`](unit.md) |
| 3.1, 3.3 | the router and the spawn seam give one answer | [`security-tests.md`](security-tests.md), S3 |
| 3.2 | the control keyword is rejected | [`security-tests.md`](security-tests.md), S4 |
| 3.4 | an event that is not on a pull request never reaches the new lookup; the whole suite passes | [`unit.md`](unit.md), [`checks.md`](checks.md) |
| 4.1 to 4.3 | one event, fixed fields, none for the-loop's own comment | [`security-tests.md`](security-tests.md) |
| 4.4 | the same event for a comment on a Jira ticket | [`integration.md`](integration.md) |

**Not proved by a live run:** no test used two real GitHub repositories and a second
account (testing-plan row T4, `n/a`). The scenarios drive the same code through the
providers' test doubles.
