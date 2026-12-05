---
type: evidence
workItem: "issue-562"
---

# Security review: a pull request's events are posted in its work item's declared room

## Security review (gate)

- **Mechanism:** the harness's built-in `security-review` skill. Its identification pass
  ran as an independent sub-agent that read `git diff f6cca12c..HEAD -- cli/the_loop`
  and the surrounding code, read-only, at commit `d6ccd12`. A second pass by the
  session, against the-loop's checklist, covered the one change made after it.
- **Outcome:** pass after one fix. The pass reported no vulnerability at its confidence
  bar. It reported one candidate below the bar that contradicted this work item's own
  abuse case S1. The session judged it a real defect and fixed it.
- **Findings:**

  | # | Finding | Disposition |
  |---|---|---|
  | SEC1 | The lookup treated the session registry binding as proof that a pull request delivers a work item. The dispatcher writes that binding for any pull request whose branch or body names a live work item, when an event is routed, and a CI event has no actor to refuse. So a stranger's claim-only pull request could have its events posted in the work item's room and mirrored to its Jira ticket, and a collaborator on the work item could be heard as input on it. This is the case criterion 2.3 and abuse case S1 forbid, and issue-560 had already ruled the registry out as a proof | **will-fix**, fixed in `2d72ee49`. The room owner is the registry's candidate confirmed by the delivery row in the work item's checked-in state, the proof a collaborator grant uses. The pull-request ledger is no longer read, because the poller fills it from the same unconfirmed answer. The claim-only tests now start from a pull request that already has the registry binding; with the proof forced to "yes", 6 tests fail |

  Why the pass rated SEC1 below its bar: the stranger's own comments are still not
  published, the text that would have moved rooms is written by authorized users or
  the agent, and the collaborator is already trusted as input on the work item. Those
  limit the harm. They do not make the behaviour match the requirement, so it was
  fixed and not accepted.

  Candidates the pass examined and rejected:

  | Candidate | Why it does not hold |
  |---|---|
  | The room work item's roster makes a stranger a collaborator | It is read only for a reply attributed through the room, it is the roster read for that reply before the change, and the allow-list check is untouched |
  | Reply text or Slack fields choose the session | The reply map is keyed by channel and thread, and is written only after the-loop's own post. Text is never read |
  | A thread ts collides across channels, or an entry goes stale | The key includes the channel, and the entry is used only while the proof still binds the pull request to the room's work item |
  | An exception fails open | Every lookup falls back to the ref itself or to the room's work item; the speaker check still fails closed |
  | A pull request bound to V reaches W's room | The lookup returns the one work item the records name, and only when that one declared a room |
  | Slack markup is injected through the label | The label is built from a parsed ref: owner and repository are limited to letters, digits, `.`, `_` and `-`, the number is numeric, and the URL has its separators escaped |
  | The pointer string carries event text | It carries the ref and a channel id from state |
  | A ref reaches a file path | Refs are parsed before they reach a store, which uses the slug. The map key is a dictionary key, not a path |
  | The state file is deserialized unsafely | It is JSON, and the new values are coerced to strings |
  | The Jira mirror relays attacker text as the operator's | The mirror still defangs markers and marks its comment. Only the ticket chosen changed |

  **The change made after that pass** (commit `2d72ee49`) narrows the lookup: a candidate
  that was accepted on the registry alone now also needs the proof, and the ledger path
  is removed. It adds no new source of a binding. Checklist items 1, 5 and 7 were
  checked against it: S1 is enforced where the design now says it is, every failure of
  the proof answers "not bound", and each abuse case has a passing negative test
  ([`security-tests.md`](security-tests.md)).

  **Outside this change, reported and not fixed here:** the pass noted that the webhook
  router publishes a comment that carries the self-comment marker as `comment.agent`
  before the actor check, and that the marker is text a commenter could type. It did
  not verify this end to end. This change alters only which room such a comment is
  posted in, and only for a proven pull request. It is raised on the ticket for an
  authorized user to judge.

  **Residual risk, accepted and stated:** a comment from a pull request in a private
  repository is read by everyone in the work item's room (abuse case S6). The proof
  trusts the work item's checked-in `work-item-state.json`, with the same trust the
  graph's own position has.
- **Human sign-off:** n/a. The inferred risk tier is 3: no sensitive path is touched
  and the front matter sets no tier. The change moves where text is posted and which
  session a Slack reply reaches, so the reviewer briefing asks the human reviewer to
  read the security design first.
