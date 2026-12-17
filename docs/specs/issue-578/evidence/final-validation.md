---
type: evidence
workItem: "github:MadaraUchiha-314/the-loop#578"
---

# Final validation: a "Spec approved" handoff that skips every approval gate

> Summarised from `testing-plan.md` § Verification results and
> [`verification.md`](verification.md), mapped onto the acceptance criteria.

## Final validation evidence

| Acceptance criterion | How it was proved | Where |
|----------------------|-------------------|-------|
| R1.1–R1.4 the `spec-approved` stage, its entry and its files | parser unit tests, round trip through `render` | `test_handoff_record.py` (issue-578 section) |
| R1.5 older stages unchanged | the existing handoff suites, 242 → 243 tests green | `make test` |
| R2.1–R2.3 approve-all for this stage only | parser tests; `design-settled` still refuses its furthest file | `test_handoff_record.py` |
| R3.1, R3.3 every file locked; the lock recognised on re-run | hook scenario tests | `test_import_handoff.py` |
| R3.2 no furthest lock for other stages, even from a stored record | abuse tests, probed against a weakened `may_lock` | `test_import_handoff.py` |
| R3.4 a failing file demotes and restores `design-approval` | scenario tests (shape failure, hash mismatch) | `test_import_handoff.py` |
| R4.1–R4.4 checklist rows and the walk, quiz kept and dropped | checklist text test; runtime walks to `spec-quiz-write` and `tasks-breakdown` | `test_handoff_selection.py`, `test_import_handoff.py` |
| R5.1–R5.4 the skill's answer, table row, confirmation line, safety exception | text review of the diff; markdownlint clean | `skills/handoff-to-the-loop/SKILL.md` |
| NFR docs, strings, no new state shape | `make check`, `make validate` clean; record stays v1 | verification.md |

Known and outside this diff: `test_channels.py::test_casefold_binding_first_wins` fails
on `origin/main` too.
