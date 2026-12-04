# Security tests: one negative test for each abuse case

Testing-plan row T8. Abuse cases are those of `design.md` § Security design.

Run from `cli/` at commit `bf546e23`, with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and
`THE_LOOP_CLI_CONFIG` unset. This session runs under the daemon, which sets them, and
three unrelated test files read them (see `checks.md`).

## Abuse case to test

| # | Abuse case | Test |
|---|---|---|
| S1 | A stranger's pull request names W by branch or body | `test_a_pull_request_that_only_claims_a_work_item_does_not_carry_its_grant`, `test_a_ref_the_pull_request_only_names_is_not_asked` |
| S2 | A collaborator on W comments on another work item's pull request, or on W's pull request that also names another work item | `test_a_grant_does_not_reach_another_work_items_pull_request`, `test_a_grant_on_one_work_item_does_not_reach_anothers_pull_request`, `test_a_collaborators_comment_reaches_only_the_work_item_that_granted_it`, `test_the_refs_a_grant_covers_are_the_ones_an_event_is_narrowed_to` |
| S3 | A collaborator's comment starts a session | `test_a_collaborators_comment_on_a_bound_pull_request_never_starts_a_session` |
| S4 | A collaborator types a control command on a bound pull request | `test_a_collaborators_control_keyword_on_a_bound_pull_request_is_refused` |
| S5 | An unauthorized act creates a binding the check relies on | `test_a_pull_request_that_only_claims_a_work_item_does_not_carry_its_grant` (the binding is written by the routing writer first), `test_a_registry_binding_alone_proves_nothing`, `test_a_row_routing_inferred_is_not_the_proof` |
| S6 | Hostile text reaches the event log | `test_a_refused_comment_leaves_exactly_one_event` (exact field set; the body is absent) |
| S7 | A flood of refused comments floods the log | `test_a_refused_comment_leaves_exactly_one_event` (two poll cycles, one event), `test_a_refusal_on_another_tracker_is_reported_too` |

Fail-closed reads are `test_a_proof_that_cannot_be_made_grants_nothing` and
`test_a_state_that_cannot_be_read_proves_nothing` (in `unit.md`).

## Run

```sh
uv run python -m pytest -v tests/test_collaborator_scope_integration.py tests/test_collaborators.py \
  -k "claims or another_work_item or only_the_work_item or covers or never_starts or control_keyword or refused_comment or another_tracker or registry_binding_alone or only_names or does_not_reach or cannot_be_made or routing_inferred"
```

```text
tests/test_collaborator_scope_integration.py::test_a_pull_request_that_only_claims_a_work_item_does_not_carry_its_grant PASSED
tests/test_collaborator_scope_integration.py::test_a_grant_does_not_reach_another_work_items_pull_request PASSED
tests/test_collaborator_scope_integration.py::test_a_collaborators_comment_on_a_bound_pull_request_never_starts_a_session PASSED
tests/test_collaborator_scope_integration.py::test_a_collaborators_control_keyword_on_a_bound_pull_request_is_refused PASSED
tests/test_collaborator_scope_integration.py::test_a_refused_comment_leaves_exactly_one_event PASSED
tests/test_collaborator_scope_integration.py::test_a_refusal_on_another_tracker_is_reported_too PASSED
tests/test_collaborator_scope_integration.py::test_a_collaborators_comment_reaches_only_the_work_item_that_granted_it PASSED
tests/test_collaborators.py::test_a_collaborators_comment_does_not_reach_a_human_gate PASSED
tests/test_collaborators.py::test_a_registry_binding_alone_proves_nothing PASSED
tests/test_collaborators.py::test_a_ref_the_pull_request_only_names_is_not_asked PASSED
tests/test_collaborators.py::test_a_grant_on_one_work_item_does_not_reach_anothers_pull_request PASSED
tests/test_collaborators.py::test_a_proof_that_cannot_be_made_grants_nothing[broken0] PASSED
tests/test_collaborators.py::test_a_proof_that_cannot_be_made_grants_nothing[broken1] PASSED
tests/test_collaborators.py::test_a_proof_that_cannot_be_made_grants_nothing[broken2] PASSED
tests/test_collaborators.py::test_a_proof_that_cannot_be_made_grants_nothing[broken3] PASSED
tests/test_collaborators.py::test_a_proof_that_cannot_be_made_grants_nothing[broken4] PASSED
tests/test_collaborators.py::test_a_scope_with_no_registry_or_proof_covers_the_work_item_only PASSED
tests/test_collaborators.py::test_a_row_routing_inferred_is_not_the_proof[rows0] PASSED
tests/test_collaborators.py::test_a_row_routing_inferred_is_not_the_proof[rows1] PASSED
tests/test_collaborators.py::test_a_row_routing_inferred_is_not_the_proof[rows2] PASSED
tests/test_collaborators.py::test_a_row_routing_inferred_is_not_the_proof[rows3] PASSED
tests/test_collaborators.py::test_the_refs_a_grant_covers_are_the_ones_an_event_is_narrowed_to PASSED
====================== 22 passed, 77 deselected in 0.94s =======================
```

The selection also matches `test_a_collaborators_comment_does_not_reach_a_human_gate`,
an existing test, which passes.
