---
type: testing-plan
phase: test-planning
workItem: "github:MadaraUchiha-314/the-loop#578"
status: draft
approvedBy: []
overrides: {}
---

# Testing plan: a "Spec approved" handoff that skips every approval gate

> Derived from `requirements.md` and `design.md`, before `tasks.md`. **This file is
> executable content**: it names commands an agent will run. No credential appears here.

## Test matrix

The proof is pytest: unit tests for the parser and the hook, scenario tests that walk
the runtime from `import-handoff`, and one negative test per abuse case. Static checks
cover the skill and doc edits.

| # | Type | Applies? | Scope / what it proves | Where it runs |
|---|------|----------|------------------------|---------------|
| T1 | Unit | yes | `core/handoff.py`: `spec-approved` parses, `stage_entry`, the approve-all rule, the unchanged furthest rule for other stages; `may_lock` | `make test` |
| T2 | Integration (scenario) | yes | `import-handoff` locks every file of a `spec-approved` record; the walk lands on `spec-quiz-write`, or `tasks-breakdown` with the quiz dropped; a refused file demotes and puts `design-approval` back | `make test` |
| T3 | Contract | n/a | no API route or MCP tool changes; the record keeps v1 and its keys | |
| T4 | End-to-end | n/a | no environment runs a real poller in CI; the skill text is reviewed at `human-approval` | |
| T5 | UI / visual | n/a | no rendered UI; the checklist is text, covered by T6 | |
| T6 | Snapshot / text | yes | the checklist body for a `spec-approved` handoff: every row before `spec-quiz-write` unticked, `quiz` ticked, handoff line says "spec approved" | `make test` |
| T7 | Performance | n/a | no hot path changes | |
| T8 | Security / abuse case | yes | one negative test per abuse case 1–6 in `requirements.md` | `make test` |
| T9 | Accessibility | n/a | no visual surface | |
| T10 | Migration | yes | every existing handoff test stays green: a v1 record of the five older stages parses and walks as before | `make test` |
| T11 | Manual | n/a | the change is fully reachable by unit and scenario tests | |
| T12 | Static checks | yes | ruff lint/format, pyright, markdownlint over the skill and docs, graph validation | `make check`, `make validate` |

## Scenarios & requirement trace

| Row | Requirement(s) | Scenario / case |
|-----|----------------|-----------------|
| T1 | R1.1, R1.2 | a `spec-approved` record with requirements, design, testing plan and all approved parses; `stage_entry` → `spec-quiz-write` |
| T1 | R1.3 | `spec-approved` without `testing-plan.md`, or without `design.md` → rejected |
| T1 | R1.4 | `spec-approved` carrying `brainstorm.md` and `current-state.md` (all approved) parses |
| T1 | R1.5, R2.3 | `design-settled` still enters `design-approval`; naming its furthest in `approved-in-chat` still rejected |
| T1 | R2.1, R2.2 | `spec-approved` approving all → ok; approving all but one → rejected |
| T2 | R3.1 | `Scenario: a spec-approved handoff locks every carried file` |
| T2 | R3.3 | `Scenario: a re-run recognises its lock on the furthest file` |
| T2 | R3.4 | `Scenario: a spec-approved handoff whose design fails demotes to design and un-skips design-approval` |
| T2 | R4.3 | `Scenario: a spec-approved handoff walks to spec-quiz-write` |
| T2 | R4.4 | `Scenario: a spec-approved handoff with the quiz dropped walks to tasks-breakdown` |
| T6 | R4.1, R4.2 | checklist for a `spec-approved` handoff |
| T8 | abuse 2 | `stage: spec-approved` with `enter: implementation` / `design-approval` → rejected |
| T8 | abuse 3, R3.2 | stored `design-settled` record naming `testing-plan.md` in `approved-in-chat` → hook does not lock it |
| T8 | abuse 4 | `spec-approved` leaving one file out of `approved-in-chat` → rejected |
| T8 | abuse 5 | `spec-approved` with a tampered `design.md` → not locked, demoted |
| T8 | abuse 6 | stored record edited to `spec-approved` with a wrong `enter` or a missing approval → `may_lock` false for the furthest |
| T8 | abuse 1 | covered by the unchanged `find_record` tests (authorization is stage-blind) |
| T10 | NFR | existing `test_handoff_*` and `test_import_handoff` suites green |

## Verification environment

- **Repository:** this checkout, branch `the-loop/issue-578`.
- **Bring-up:** `make install-dev` (uv sync). No service, fixture server or
  credential.
- **Commands:** `make test` (or `uv run pytest cli/tests -q`), `make check`,
  `make validate`.

## Evidence plan

- `evidence/verification.md`: the commands run, pass/fail counts, and the new test
  names per requirement. No secret or hostname appears in any output.

## Activities

- [x] A1 — run the new and existing handoff tests (T1, T2, T6, T8, T10)
- [x] A2 — run the full suite (`make test`)
- [x] A3 — run static checks (`make check`, `make validate`) (T12)

## Verification results

All three activities ran on 2026-12-17; detail in
[`evidence/verification.md`](evidence/verification.md).

| Activity | Outcome |
|---|---|
| A1 handoff suites | 242 passed; the negative tests fail when `may_lock` is weakened |
| A2 full suite | 9342 passed, 1 failed: `test_casefold_binding_first_wins`, red on `origin/main` too and outside this diff |
| A3 static checks | `make check` lint, format, pyright and `make validate` all clean |
