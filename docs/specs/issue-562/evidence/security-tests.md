---
type: evidence
workItem: "issue-562"
---

# Security tests: one negative test for each abuse case

Run on commit `ca5d2928`.

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG \
  uv run python -m pytest -v tests/test_channels_pr_room_integration.py tests/test_channels_room_owner.py \
  -k "claim or other_work_item or declared_by or unauthorized or names_another or unreadable"
```

```text
collected 41 items / 33 deselected / 8 selected
tests/test_channels_pr_room_integration.py::test_a_pull_request_that_only_claims_a_work_item_does_not_post_in_its_room PASSED
tests/test_channels_pr_room_integration.py::test_a_pull_request_posts_only_in_the_room_of_the_other_work_item_it_is_bound_to PASSED
tests/test_channels_pr_room_integration.py::test_a_pull_requests_post_leaves_the_room_declared_by_its_work_item_only PASSED
tests/test_channels_pr_room_integration.py::test_an_unauthorized_reply_under_a_pull_requests_message_is_refused PASSED
tests/test_channels_pr_room_integration.py::test_a_reply_that_names_another_pull_request_is_delivered_by_its_thread_alone PASSED
tests/test_channels_room_owner.py::test_a_pull_request_that_only_claims_a_work_item_is_its_own PASSED
tests/test_channels_room_owner.py::test_unreadable_session_records_fall_back_to_the_ledger_then_to_the_ref PASSED
tests/test_channels_room_owner.py::test_unreadable_portable_records_answer_the_ref_itself PASSED
8 passed, 33 deselected in 0.84s
```

## Abuse case to test

| # | Abuse case | Test |
|---|---|---|
| S1 | A pull request names W by branch or body only | `test_a_pull_request_that_only_claims_a_work_item_does_not_post_in_its_room` (poller), `test_a_pull_request_that_only_claims_a_work_item_is_its_own` (lookup) |
| S2 | A pull request bound to V, to reach W's room | `test_a_pull_request_posts_only_in_the_room_of_the_other_work_item_it_is_bound_to` |
| S3 | A pull request's events take over the room | `test_a_pull_requests_post_leaves_the_room_declared_by_its_work_item_only` |
| S4 | An unauthorized member replies under a labelled message | `test_an_unauthorized_reply_under_a_pull_requests_message_is_refused` |
| S5 | A reply's text names another pull request | `test_a_reply_that_names_another_pull_request_is_delivered_by_its_thread_alone` |
| S6 | A private repository's comment is read in the room | no test: an accepted, documented property (`docs/capabilities/channels.md`) |
| fail closed | Records that cannot be read | the two `unreadable` tests; also `test_room_subject_fails_closed_when_the_binding_cannot_be_checked` in the unit run |
