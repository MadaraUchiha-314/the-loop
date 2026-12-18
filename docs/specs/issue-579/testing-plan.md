---
type: testing-plan
phase: test-planning
workItem: "github:MadaraUchiha-314/the-loop#579"
status: draft
approvedBy: []
overrides: {}
---

# Testing plan: import-handoff keeps declared skips on a shape finding

> Derived from [`bugfix.md`](bugfix.md) and [`design.md`](design.md).

## The short version

The proof is pytest. Unit tests on the hook show the split between a shape finding
and an integrity failure. Scenario tests walk the runtime from `import-handoff`,
and the first of them is the reported case: it fails on `main` and passes with the
fix. One negative test covers each abuse case. The comment is tested against a
stub integration, so no network or credential is needed.

Check row T2 first: it is the regression test. Then T10, which keeps every
integrity demotion test unchanged.

## Test matrix

| # | Type | Applies? | Scope / what it proves | Where it runs |
|---|------|----------|------------------------|---------------|
| T1 | Unit | yes | the hook's check: an intact file with a section failure is verified with a finding, asks for no un-skip and no opt-in selection; each integrity failure still demotes; a finding then a later integrity failure does both | `make test` |
| T2 | Integration (scenario) | yes | runtime walks from `import-handoff`: declared skips kept, pointer at the routed node, `handoff.shapeFindings` recorded, lock applied, comment posted once | `make test` |
| T3 | Contract | n/a — no API route, MCP tool or handoff-record key changes | | |
| T4 | End-to-end | n/a — no CI environment runs a real poller against GitHub; the walk is fully reachable through the runtime in T2 | | |
| T5 | UI / visual | n/a — no rendered UI | | |
| T6 | Snapshot / text | yes | the comment body: names each artifact and its sections, says no phase was re-opened, comes from `strings/en.json` | `make test` |
| T7 | Performance | n/a — one extra comment per import; no hot path | | |
| T8 | Security / abuse case | yes | one negative test per abuse case in `design.md` §Security design | `make test` |
| T9 | Accessibility | n/a — no visual surface | | |
| T10 | Migration / regression | yes | every existing integrity test (missing, hash mismatch, symlink, forged lock) passes unchanged; a state file with section-check entries in `handoffDemoted` from an older version still loads | `make test` |
| T11 | Manual | n/a — the change is fully reachable by unit and scenario tests | | |
| T12 | Static checks | yes | ruff lint and format, pyright, config and graph validation, string-catalogue checks | `make check` |

## Scenarios & requirement trace

| Row | Requirement(s) | Scenario / case |
|-----|----------------|-----------------|
| T1 | R1.1, R1.3 | intact `requirements.md` with no sections → verified, finding, `unskip == []`, `demoted == []` |
| T1 | R1.2 | intact `current-state.md` failing its section check → no opt-in selection |
| T1 | R1.3 | finding on the first file; the files after it are still checked and verified |
| T1 | R2.1, R2.3 | missing file, wrong hash, symlink → demote exactly as before |
| T1 | R2.2 | `current-state.md` with a wrong hash → opt-in selection still recorded |
| T1 | R2.4 | finding on `requirements.md`, wrong hash on `design.md` → demote from `design`, finding still returned |
| T1 | R1.6 | the hook's result never names a skip to add |
| T2 | R1.1, R1.4, R4.1 | `Scenario: a design-settled handoff with an off-template design.md keeps the declared skips` |
| T2 | R1.1, R3.1 | `Scenario: a requirements.md missing Security considerations is kept and reported` |
| T2 | R1.5 | `Scenario: a spec-approved design that misses sections is locked and the gates stay skipped` |
| T2 | R1.5 | an approved-in-chat `brainstorm.md` with a finding is locked |
| T2 | R3.2, R3.3 | `Scenario: a shape finding is posted once` — second run with the finding stored posts nothing and records nothing |
| T2 | R3.4 | the integration raises on `add-comment` → hook passes, `error` recorded, the walk moves on |
| T6 | R3.2, R3.6 | comment body for two findings |
| T8 | abuse 1 | hollow intact `design.md`: `state.skips` equals the declared set; the comment is posted |
| T8 | abuse 2, R3.5 | carried file with hostile headings and front matter: neither the comment nor `shapeFindings` contains any of its text |
| T8 | abuse 3 | a stored `shapeFindings` entry naming an arbitrary node changes no skip and no pointer |
| T8 | fail-closed | an unreadable carried file demotes; it is never a finding |
| T10 | R2, R4.2 | existing `test_import_handoff` and `test_handoff_*` suites; older `handoffDemoted` entries load |

## Verification environment

- **Repositories:** this checkout only, branch `issue-579`.
- **Services / containers:** none.
- **Fixtures & data:** the fixtures already in `cli/tests/test_import_handoff.py`.
- **Credentials:** none.
- **Bring-up:** `make install-dev` · **Tear-down:** none.
- **If bring-up fails:** record it under Verification results, leave the
  activities unticked and escalate.

## Evidence plan

| Row | Evidence | Path under `evidence/` |
|-----|----------|------------------------|
| T2, R4.1 | the regression test failing on `main` and passing on the branch | `verification.md` |
| T1, T2, T6, T8, T10 | handoff suites: command, counts, the new test names per requirement | `verification.md` |
| all | full suite and static checks: command, counts | `verification.md` |

No secret or hostname appears in any of this output.

## Verification activities

- [x] A1 — run the regression test against `main`'s hook and show it fails, then on the branch and show it passes (`cd cli && uv run python -m pytest tests/test_import_handoff.py -q -k off_template`)
- [x] A2 — run the handoff suites (`cd cli && uv run python -m pytest tests/test_import_handoff.py tests/test_handoff_cmd.py tests/test_handoff_pickup.py tests/test_handoff_record.py tests/test_handoff_selection.py tests/test_handoff_state.py -q`) (T1, T2, T6, T8, T10)
- [x] A3 — run the full suite (`make test`)
- [x] A4 — run static checks (`make check`) (T12)

## Verification results

All four activities ran on 2026-12-17 on branch `issue-579`; detail in
[`evidence/verification.md`](evidence/verification.md).

| Activity | Command / procedure | Outcome | Evidence |
|----------|--------------------|---------|----------|
| A1 regression, red then green | the branch's test file run against `origin/main`'s code, then on the branch, `-k off_template` | `main`: 1 failed (`design` instead of `spec-quiz-write`); branch: 1 passed | [`verification.md`](evidence/verification.md) |
| A2 handoff suites | `pytest tests/test_import_handoff.py tests/test_handoff_*.py -q` | 270 passed | [`verification.md`](evidence/verification.md) |
| A3 full suite | `make test`'s command, from `cli/` | 9359 passed, 8 skipped, 1 failed: `test_channels.py::test_casefold_binding_first_wins`, which fails the same way on `origin/main` and is outside this diff | [`verification.md`](evidence/verification.md) |
| A4 static checks | ruff lint, ruff format check, pyright, markdownlint, `validate_config.py` | all clean; pyright 0 errors | [`verification.md`](evidence/verification.md) |

**Not executed:** none.

## Review comments
