# Verification: issue-578

Run on branch `the-loop/issue-578`, 2026-12-17, macOS, Python from `uv sync` (uv 0.12).
The session's own `THE_LOOP_CLI_CONFIG`, `THE_LOOP_INSTANCE` and `THE_LOOP_WORK_ITEM`
were unset for every run: they leak a live daemon's config into tests such as
`test_stop_check.py` (48 false failures with them set, 0 without).

| Activity | Command | Outcome |
|---|---|---|
| A1 — handoff suites (T1, T2, T6, T8, T10) | `pytest tests/test_handoff_record.py tests/test_import_handoff.py tests/test_handoff_selection.py tests/test_handoff_pickup.py tests/test_handoff_cmd.py -q` | 242 passed |
| A1 — the new and furthest-rule tests only | same files, `-k "spec_approved or furthest or stored_record"` | 23 passed |
| A1 — the negative tests bite | `may_lock` temporarily made to admit any approved file | the 3 `test_abuse_a_stored_record_cannot_lock_the_furthest_file` cases failed; restored |
| A2 — full suite | `make test` | 9342 passed, 8 skipped, 1 failed: `test_channels.py::test_casefold_binding_first_wins`, which fails identically on `origin/main` (`75cfb13e`) and touches no file this PR changes |
| A3 — static checks (T12) | `make check` (ruff lint, markdownlint, ruff format, pyright), `make validate` | all passed; pyright 0 errors; every config VALID |

## New tests by requirement

| Requirement | Test |
|---|---|
| R1.1, R1.2, R2.1 | `test_spec_approved_enters_the_spec_quiz_and_approves_every_file` |
| R1.3, R1.4 | `test_spec_approved_without_the_whole_spec_is_rejected`, `test_spec_approved_may_carry_a_bugfix_a_brainstorm_and_the_current_state` |
| R1.5, R2.3, abuse 3 | `test_design_settled_still_cannot_approve_its_furthest_artifact` |
| R2.2, abuse 4 | `test_spec_approved_leaving_a_file_unapproved_is_rejected` |
| abuse 2 | `test_spec_approved_with_another_enter_is_rejected` |
| R3.1, R4.3 | `test_a_spec_approved_handoff_locks_every_file_and_walks_to_the_quiz`, `test_a_spec_approved_handoff_walks_to_the_spec_quiz` |
| R3.3 | `test_a_rerun_recognises_its_lock_on_the_furthest_file` |
| R3.4 | `test_a_spec_approved_design_that_fails_demotes_and_restores_the_gate` |
| abuse 5 | `test_a_spec_approved_plan_with_a_wrong_hash_is_not_locked` |
| R3.2, abuse 3, 6 | `test_abuse_a_stored_record_cannot_lock_the_furthest_file` |
| R4.1, R4.2 | `test_a_spec_approved_checklist_unticks_every_gate_and_ticks_the_quiz` |
| R4.4 | `test_a_spec_approved_handoff_with_the_quiz_dropped_walks_to_tasks` |
| abuse 1 | unchanged `find_record` tests (`test_unauthorized_record_is_ignored`): authorization is stage-blind |
