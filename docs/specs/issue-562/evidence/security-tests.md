---
type: evidence
workItem: "issue-562"
---

# Security tests: one negative test for each abuse case

Run on commit `2d72ee49`.

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG \
  uv run python -m pytest -v tests/test_channels_pr_room_integration.py tests/test_channels_room_owner.py \
  -k "claim or other_work_item or declared_by or unauthorized or names_another or unreadable or proof or collaborator"
```

```text
collecting ... collected 45 items / 32 deselected / 13 selected
tests/test_channels_pr_room_integration.py::test_a_pull_request_that_only_claims_a_work_item_does_not_post_in_its_room PASSED
tests/test_channels_pr_room_integration.py::test_a_pull_request_posts_only_in_the_room_of_the_other_work_item_it_is_bound_to PASSED
tests/test_channels_pr_room_integration.py::test_a_pull_requests_post_leaves_the_room_declared_by_its_work_item_only PASSED
tests/test_channels_pr_room_integration.py::test_an_unauthorized_reply_under_a_pull_requests_message_is_refused PASSED
tests/test_channels_pr_room_integration.py::test_a_collaborator_on_the_work_item_is_still_heard_under_a_pull_requests_message PASSED
tests/test_channels_pr_room_integration.py::test_a_reply_that_names_another_pull_request_is_delivered_by_its_thread_alone PASSED
tests/test_channels_room_owner.py::test_the_registry_binding_alone_is_a_claim_and_moves_nothing PASSED
tests/test_channels_room_owner.py::test_only_an_exact_true_is_a_proof PASSED
tests/test_channels_room_owner.py::test_the_pull_request_ledger_is_not_a_proof PASSED
tests/test_channels_room_owner.py::test_a_pull_request_that_only_claims_a_work_item_is_its_own PASSED
tests/test_channels_room_owner.py::test_unreadable_session_records_answer_the_ref_itself PASSED
tests/test_channels_room_owner.py::test_a_proof_that_raises_answers_the_ref_itself PASSED
tests/test_channels_room_owner.py::test_no_config_builds_no_proof PASSED
====================== 13 passed, 32 deselected in 1.29s =======================
```

## Abuse case to test

| # | Abuse case | Test |
|---|---|---|
| S1 | A pull request names W by branch or body only | `test_a_pull_request_that_only_claims_a_work_item_does_not_post_in_its_room` (the pull request already has the registry binding a routed event writes; poller and channel), `test_the_registry_binding_alone_is_a_claim_and_moves_nothing`, `test_the_pull_request_ledger_is_not_a_proof`, `test_only_an_exact_true_is_a_proof`, `test_a_pull_request_that_only_claims_a_work_item_is_its_own` |
| S2 | A pull request bound to V, to reach W's room | `test_a_pull_request_posts_only_in_the_room_of_the_other_work_item_it_is_bound_to` |
| S3 | A pull request's events take over the room | `test_a_pull_requests_post_leaves_the_room_declared_by_its_work_item_only` |
| S4 | An unauthorized member replies under a labelled message | `test_an_unauthorized_reply_under_a_pull_requests_message_is_refused`; `test_a_collaborator_on_the_work_item_is_still_heard_under_a_pull_requests_message`, which also refuses a collaborator on another work item and a member granted on the pull request alone |
| S5 | A reply's text names another pull request | `test_a_reply_that_names_another_pull_request_is_delivered_by_its_thread_alone` |
| S6 | A private repository's comment is read in the room | no test: an accepted, documented property (`docs/capabilities/channels.md`) |
| fail closed | A record or a proof that cannot be read | `test_unreadable_session_records_answer_the_ref_itself`, `test_a_proof_that_raises_answers_the_ref_itself`, `test_no_config_builds_no_proof`; also `test_room_subject_fails_closed_when_the_binding_cannot_be_checked` in the unit run |

The `-k` selection grew by `proof` and `collaborator` after the plan was written, to
take in the tests the reviews added.
