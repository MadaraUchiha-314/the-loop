---
type: evidence
workItem: "issue-560"
---

# Security review: a collaborator grant reaches every pull request bound to its work item

## Security review (gate)

- **Mechanism:** the harness's built-in `security-review` skill. Its identification pass
  ran as an independent sub-agent that read `git diff origin/main...HEAD -- cli/the_loop`
  and the surrounding code, read-only. A second pass by the session, against the-loop's
  checklist, covered the one change made after it (the critic's finding C1).
- **Outcome:** pass. No high-confidence vulnerability found.
- **Findings:** none. The sub-agent examined and rejected thirteen candidates. The ones
  a reviewer is most likely to ask about:

  | Candidate | Why it does not hold |
  |---|---|
  | An event on a pull request for which no pull request is recognised, so the old "ask every named ref" rule survives | Every event shape that carries an actor yields the pull request's ref: `pull_request*`, a webhook `issue_comment` with `issue.pull_request`, and the poller's synthesised payload. CI events yield none, and they carry no actor, so no roster is asked |
  | The router or poller admits a collaborator that the spawn seam does not recognise | All three ask the same check object with the same inputs |
  | The spawn seam treats "not a collaborator" as "authorized" | True as a design property, but unreachable: the seam runs only when no live record serves any ref, and in that state the ingress has already refused the same actor through the same lookup |
  | A collaborator's control command is executed | The control path still requires a named actor on `authorizedUsers`; the diff does not touch it. Test S4 |
  | The registry binding alone grants reach | The state proof must also answer exactly `True`. Tests S1, S5 |
  | An untrusted event writes a `linkedBy: session` row | The only writers are the local `sessions link-pr` path and the self row, which the proof rejects. A missing `linkedBy` reads as `event` |
  | A forged state file in a checkout of a contributor's pull request | The roster is read before the proof, so the forger must already be a collaborator on that same work item, and reaches only the session they may already feed |
  | An exception or a missing value fails open | Every lookup failure answers "no"; the proof must be exactly `True` |
  | Path traversal or injection through the new state read | The spec id is an integer or a Jira key; the pull request's ref is only compared as a string |
  | `poll.comment_dropped` leaks content | It carries the ref, the comment id, the login, a constant reason and the provider |

  **The change made after that pass** (commit `ccbc407`) narrows an event accepted on a
  grant to the refs the grant covers. It removes refs and adds none, so it cannot widen
  delivery. The control path and the spawn seam see the narrowed refs and answer as
  before; tests S3 and S4 pass on it.

  **Residual risk, accepted and stated:** the proof trusts the work item's checked-in
  `work-item-state.json`, with the same trust the graph's own position has. Someone
  who can write that file in the work item's checkout can also move its gates.
- **Human sign-off:** n/a. The inferred risk tier is 3: no sensitive path is touched and
  the front matter sets no tier. The change does move an authorization boundary, so the
  reviewer briefing asks the human reviewer to read the security design first.
