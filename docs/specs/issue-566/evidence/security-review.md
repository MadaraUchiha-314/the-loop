---
type: evidence
workItem: issue-566
---

# Security review: save a work item on one machine and resume it on another

## Security review (gate)

- **Mechanism:** Claude Code's built-in security-review skill, run by a reviewer that
  had not written the code, plus the-loop's eight-point checklist. Two findings were
  confirmed with probe scripts.
- **Outcome:** findings fixed in `5b48d6a2`, with 27 tests in
  `cli/tests/test_checkpoint_security_review.py`. The human sign-off was given on
  2026-12-08.
- **Findings:**

| # | Severity | Finding | Disposition |
|---|----------|---------|-------------|
| 1 | high | The `checkpoint` verbs read the ownership comment from whatever host the work-item ref named, with the operator's GitHub token, before any other check. Reachable through the MCP tools and the HTTP API. | Fixed: a host that is not trusted is refused at the three verbs, in the lease store and in both lease providers, before a client is built. Jira was already limited to the configured site and now refuses the same way. |
| 2 | medium | The files left out of a checkpoint commit were a fixed list under `.the-loop/`. The daemon's env file, its config file, and a state root set elsewhere were published. | Fixed: the exclusions come from the instance's resolved layout, and everything under `.the-loop/` that is not project configuration is left out. |
| 3 | low | `save` did not list the untracked files it had published when the checkout row then failed. | Fixed: listed for every pushed row. |
| 4 | hardening | `--wait` had no upper limit while the item's lock is held. | Fixed: a maximum of 30 minutes on the CLI, the HTTP route and the MCP tool. |

- **Checklist:**

| # | Item | Result |
|---|------|--------|
| 1 | Every trust boundary of `design.md` § Security design is enforced where it says | Pass after finding 2 |
| 2 | Untrusted inputs are validated at their ingress | Pass after finding 1 |
| 3 | Untrusted content cannot steer privileged behaviour | Pass: the resumed message takes an instance name, a node id and commit ids only |
| 4 | No secrets in code, config, logs or fixtures | Pass |
| 5 | Authorization fails closed | Pass: an unreadable lease, an unknown own account and an untrusted editor all mean no act |
| 6 | Least privilege | Pass after finding 1 |
| 7 | Every abuse case has a passing negative test | Pass: cases 1 to 10 in `cli/tests/test_checkpoint_security.py`; 179 passed across the five security and review test files at the time of the review |
| 8 | New dependencies are justified | Pass: none added |

- **Left as designed, for the sign-off to accept:**
  1. A collaborator who can edit the ownership comment and is not an authorized user
     can make it unreadable, which blocks the item. They cannot change the owner.
  2. An agent that holds the operator's token could write a valid ownership comment
     directly. The MCP tool's refusal to take over is a second line of defence.
  3. Two machines that resume one saved item in the same second can both start. The
     first writer stands down at its next check.
- **Risk tier:** 4, inferred. The change adds trust boundaries: a ticket comment decides
  which machine works an item, and a comment and a pushed file decide which repository a
  machine checks out.
- **Human sign-off:** requested from `MadaraUchiha-314` on
  [pull request #567](https://github.com/MadaraUchiha-314/the-loop/pull/567) on
  2026-12-08. Given by `MadaraUchiha-314` on 2026-12-08 with the reply
  ["approved"](https://github.com/MadaraUchiha-314/the-loop/pull/567#issuecomment-7522370763),
  posted on the pull request where the sign-off question was the one open question.
  The reply asked for no change, so the three risks above stand as accepted.
- **Review:** [findings](https://github.com/MadaraUchiha-314/the-loop/pull/567#issuecomment-7516011436)
