---
type: evidence
workItem: "issue-576"
---

# Security review: one repository, three names, on GitHub Enterprise

## Security review (gate)

- **Mechanism:** security-review skill, run on the branch's diff by a reviewer that had not written the change. Read-only.
- **Outcome:** pass. No finding at or above the skill's reporting threshold (confidence 8 of 10). One security-relevant finding came from the critic round and is fixed.
- **Findings:**

  | Finding | Source | Disposition |
  |---|---|---|
  | On an enterprise deployment, a pull request ref on github.com writes no host, so it was read as a repository on the enterprise host and reached that repository's inner-loop folder | critic round 1, finding 1 | Fixed. The daemon names the host when a pull request's host differs from the origin's, and the resolver refuses it. Negative test: `test_abuse_a1_a_repository_on_another_host_is_refused_and_nothing_is_written` |
  | The PR-spec citation check skips text after `<!--` wherever it appears, including inside inline code, until `-->` | security review, confidence 4 of 10 | Not a vulnerability; recorded. The PR spec's author is the-loop's own agent, the check is a citation-quality check and not an authorization, and nothing can be fabricated through it |
  | Removing the `<host>__` prefix from a folder name could join two repositories | security review, confidence 2 of 10 | Not reachable. A host must contain a dot or a port and an owner name cannot, and a joined group only adds a hold, never removes one |

  Judged safe after reading the code: every name segment is validated before it becomes a path part, and `.` and `..` are refused; a name on another host counts as outside the origin, so it never relaxes the PR-spec requirement; a group of folders is finished only when every state file in it is; the folders that are read are a fixed list built from validated names and the configured host.

  Checklist item 7 (every abuse case has a passing negative test): [`security-tests.md`](security-tests.md).

- **Human sign-off:** n/a (risk tier 3: no sensitive path is touched)
