---
type: evidence
workItem: "github:MadaraUchiha-314/the-loop#579"
---

# Final validation: import-handoff keeps declared skips on a shape finding

Summarised from [`verification.md`](verification.md) and the Verification results of
[`testing-plan.md`](../testing-plan.md).

## Final validation evidence

| Acceptance criterion | How it was proved | Where |
|----------------------|-------------------|-------|
| R1.1, R1.4 — an intact file missing sections removes no skip; the walk leaves for the same node | The reported case as a scenario test: fails on `main` (walk enters `design`), passes on the branch (walk reaches `spec-quiz-write`, skips equal the declared set) | `verification.md` § A1 |
| R1.2 — no opt-in selection for a shape finding | `test_a_current_state_that_fails_its_shape_check_selects_nothing` | `verification.md` § tests |
| R1.3 — the file is verified, later files are still checked, nothing in `handoffDemoted` | `test_a_finding_does_not_stop_the_check_of_later_files` | same |
| R1.5 — approved in chat and intact means locked | two lock tests, one under `spec-approved` | same |
| R1.6 — the hook never adds a skip | `test_a_shape_finding_neither_adds_nor_removes_a_skip` | same |
| R2.1–R2.4 — integrity failures demote as before | hash, symlink, missing-file and unreadable-file tests; the mixed case | same |
| R3.1–R3.3 — recorded, posted once | walk test reads `handoff.shapeFindings` and the stub's posted comments; repeat and blocked-chain tests | same |
| R3.4 — a failed post is a degradation | `test_a_comment_that_cannot_be_posted_does_not_stop_the_walk` | same |
| R3.5 — no carried text in the comment or record | hostile headings and front matter test; confirmed by the security review | `security-review.md` |
| R3.6 — text in `strings/en.json` | three `graph.handoff.findings.*` keys | the diff |
| R4.1, R4.2 — regression test; integrity tests kept | A1 and A2 (270 passed) | `verification.md` |
| R4.3 — docs describe both kinds of failure | two capability docs, the observability reference, the hook docstring | `documentation.md` |
| No regression elsewhere | Full suite: 9359 passed, 8 skipped, 1 failed that also fails on `main` and is outside the diff | `verification.md` § A3 |
