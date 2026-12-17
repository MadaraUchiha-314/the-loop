---
type: tasks
phase: tasks-breakdown
workItem: "github:MadaraUchiha-314/the-loop#578"
status: draft
approvedBy: []
overrides: {}
---

# Tasks: a "Spec approved" handoff that skips every approval gate

## The short version

Five tasks in one track. Task 1 (the parser) and task 2 (the hook's `may_lock`) carry
the security weight; tasks 3–5 are the checklist words, the walk tests, and the skill
and docs.

## Task list

- [ ] 1. Parser: the `spec-approved` stage and the approve-all rule
  - `STAGES`, `ALLOWED_ENTRY`, `stage_entry`, `_stage_fits` (exposed as `stage_fits`),
    `approves_all`; the `approved-in-chat` branch.
  - _Depends on:_ none
  - _Requirements:_ R1, R2
  - _Test:_ T1, T8 — `uv run pytest cli/tests/test_handoff_record.py -q` (red→green)
- [ ] 2. Hook: `may_lock` for the lock loop and lock recognition
  - _Depends on:_ 1
  - _Requirements:_ R3
  - _Test:_ T2, T8 — `uv run pytest cli/tests/test_import_handoff.py -q` (red→green)
- [ ] 3. Checklist words for the new stage
  - `HANDOFF_STAGE_WORDS` + `graph.selection.handoff-stage.spec-approved` in `en.json`.
  - _Depends on:_ 1
  - _Requirements:_ R4.1, R4.2
  - _Test:_ T6 — `uv run pytest cli/tests/test_handoff_selection.py -q`
- [ ] 4. Walk scenarios: land on `spec-quiz-write`; quiz dropped → `tasks-breakdown`
  - _Depends on:_ 1, 2
  - _Requirements:_ R4.3, R4.4
  - _Test:_ T2 — `uv run pytest cli/tests/test_handoff_selection.py -q`
- [ ] 5. Skill, docs and decision record
  - `skills/handoff-to-the-loop/SKILL.md`, `docs/capabilities/spec-workflow.md`,
    `docs/capabilities/process-graph.md`, `docs/cli/commands/handoff.md`,
    `skills/the-loop/reference/workflow.md`, `docs/decisions/decision-167.md`.
  - _Depends on:_ 1, 2
  - _Requirements:_ R5, NFR
  - _Test:_ T12 — `make check`

## Dependency graph (DAG)

`1 → 2 → 4`, `1 → 3`, `2 → 5`
