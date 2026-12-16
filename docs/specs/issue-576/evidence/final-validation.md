---
type: evidence
workItem: "issue-576"
---

# Final validation: one repository, three names, on GitHub Enterprise

Summarised from `testing-plan.md` § Verification results. Test names are in
`cli/tests/test_repo_names.py` (unit) and
`cli/tests/test_graph_ghe_multirepo_integration.py` (integration, an enterprise host
configured). All of them pass on the final commit; the runs are in
[`tests.md`](tests.md) and [`security-tests.md`](security-tests.md).

## Final validation evidence

| Acceptance criterion | How it was proved | Where |
|----------------------|-------------------|-------|
| 1.1 One name, one short spelling | `short_repo` unit tests: both spellings, either case of the host, give `owner/repo` | [`tests.md`](tests.md) T1 |
| 1.2 Every reader and writer uses that spelling | "every graph verb reaches the same folder for both spellings" (skip, advance, check, force), and "the work-item review names the right repository" | [`tests.md`](tests.md) T2 |
| 1.3, 1.4 A PR spec recorded with either spelling is found by its gate | "a PR spec recorded with the host spelling…" and "…with the short spelling is found by its gate" | [`tests.md`](tests.md) T2 |
| 1.5, 4.3 The origin's pull request named with `--pr-repo` uses the origin's state | "the origin's pull request named with --pr-repo uses the origin's state" (both spellings); "one pull request in the origin repository needs no PR spec" | [`tests.md`](tests.md) T2 |
| 1.6 A declared repository is matched to the loop the daemon started | "a declared repository is matched to a loop the daemon started" | [`tests.md`](tests.md) T2 |
| 1.7 The command a gate prints works as printed | "the command a gate message prints succeeds as printed" | [`tests.md`](tests.md) T2 |
| 1.8 The recorded row names the folder that is used | "a recorded row names the short folder on an enterprise host" | [`tests.md`](tests.md) T1 |
| 2.1 to 2.4 State an earlier version wrote is read in place; two folders hold the gate and are named | the four `legacy` scenarios | [`tests.md`](tests.md) T10 |
| 3.1, 3.2 The defect is covered by tests that fail without the fix | 15 of the integration tests fail and the unit file does not import on the commit before the fix | [`red-green.md`](red-green.md) |
| 4.1 `graph complete` on a loop that has not started writes nothing | "graph complete on a loop that has not started writes nothing" | [`tests.md`](tests.md) T2 |
| 4.2 The command's last step names what starts the loop | read of `commands/derive-pr-spec.md` step 8 | the file |
| 4.4 `graph skip --pr` posts its audit comment with no `--ref` | the verb test captures the comment and asserts the pull request ref it goes to | [`tests.md`](tests.md) T2 |
| 4.5 A citation inside the template's comment is not read | "a citation inside the template's comment is not read" | [`tests.md`](tests.md) T2 |
| A1 to A5 abuse cases | one negative test or more each, listed by case | [`security-tests.md`](security-tests.md) |
| Nothing else broke | lint, format, types, config validation pass; whole suite 9292 passed, 8 skipped, 1 failed, and that one fails the same way before the change | [`static-checks.md`](static-checks.md) |

## What was not proved

No run against a live GitHub Enterprise server: the project has none. The integration
tests drive the real verbs, gates and daemon link over real git checkouts with the
enterprise host configured and GitHub stubbed.
