---
type: evidence
workItem: "github:MadaraUchiha-314/the-loop#579"
---

# Verification: import-handoff keeps declared skips on a shape finding

Run on branch `issue-579` at `06835579` (the last code commit), 2026-12-17, macOS,
Python 3.15 from `uv sync` with uv 0.12.24. The machine's uv is 0.13, which the
repository's `required-version` refuses, so the pinned version was run through
`uvx --from 'uv>=0.12,<0.13' uv`. The session's own `THE_LOOP_CLI_CONFIG`,
`THE_LOOP_INSTANCE` and `THE_LOOP_WORK_ITEM` were unset for the full run: they leak a
live daemon's config into unrelated tests.

## Verification results

| Activity | Command | Outcome |
|---|---|---|
| A1 — regression on `main` | `origin/main` (`3c182880`) checked out to a scratch worktree, this branch's `cli/tests/test_import_handoff.py` copied in, `pytest tests/test_import_handoff.py -q -k off_template` | 1 failed |
| A1 — regression on the branch | the same command | 1 passed |
| A2 — handoff suites (T1, T2, T6, T8, T10) | `pytest tests/test_import_handoff.py tests/test_handoff_cmd.py tests/test_handoff_pickup.py tests/test_handoff_record.py tests/test_handoff_selection.py tests/test_handoff_state.py -q` | 270 passed |
| A3 — full suite | `cd cli && python -m pytest -q` | 9359 passed, 8 skipped, 1 failed |
| A4 — static checks (T12) | `ruff check cli hooks`, `ruff format --check cli hooks`, `pyright cli`, `markdownlint-cli2 "**/*.md"`, `scripts/validate_config.py` | all passed; pyright 0 errors; 2211 markdown files, 0 errors; every config VALID |

### A1 on `main`

```text
E       AssertionError: assert 'design' == 'spec-quiz-write'
FAILED tests/test_import_handoff.py::test_an_off_template_design_keeps_the_declared_skips
1 failed, 54 deselected in 0.24s
```

The walk entered `design`, the phase declared skipped: the reported bug.

### A3, the one failure

```text
FAILED tests/test_channels.py::test_casefold_binding_first_wins
1 failed, 9359 passed, 8 skipped, 1 warning in 376.85s (0:06:16)
```

The same test fails alone on `origin/main` (`3c182880`). This branch changes neither
`test_channels.py` nor anything under `cli/the_loop/channels`. It was also red in
issue-578's verification.

## New and rewritten tests by requirement

| Requirement | Test |
|---|---|
| R1.1, R1.4, R3.1, R3.2, R4.1 | `test_an_off_template_design_keeps_the_declared_skips` |
| R1.1, R1.3, R3.1 | `test_a_requirements_md_missing_security_considerations_is_kept` |
| R1.1, R1.6 | `test_a_shape_finding_neither_adds_nor_removes_a_skip`, `test_the_hook_never_adds_a_skip` |
| R1.2 | `test_a_current_state_that_fails_its_shape_check_selects_nothing` |
| R1.3 | `test_a_finding_does_not_stop_the_check_of_later_files`, `test_an_empty_required_section_is_a_finding` |
| R1.5 | `test_an_approved_artifact_with_a_shape_finding_is_locked`, `test_a_spec_approved_design_that_misses_sections_is_locked` |
| R2.1–R2.3 | the demotion-order tests, now driven by a wrong `sha256`; the hash, symlink and missing-file tests, unchanged |
| R2.4 | `test_a_finding_then_a_later_integrity_failure_does_both` |
| R3.2, R3.6 (T6) | `test_the_finding_comment_names_each_file_and_its_sections` |
| R3.3 | `test_a_shape_finding_is_posted_once`, `test_a_finding_is_kept_when_a_later_hook_blocks_the_chain`, `test_a_hook_that_blocks_on_a_lock_hands_over_no_finding` |
| R3.4 | `test_a_comment_that_cannot_be_posted_does_not_stop_the_walk` |
| R3.5, abuse 2 | `test_abuse_text_in_a_carried_file_never_reaches_the_comment` |
| abuse 1 | `test_abuse_a_hollow_intact_file_adds_no_skip_and_is_reported` |
| abuse 3 | `test_abuse_a_forged_finding_in_state_routes_nothing` |
| fail closed | `test_a_check_failure_that_is_not_a_missing_section_still_demotes`, `test_an_unreadable_carried_file_demotes` |
