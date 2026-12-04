# Integration scenarios

Testing-plan row T2. File: `cli/tests/test_collaborator_scope_integration.py`.

Run from `cli/` at commit `bf546e23`, with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and
`THE_LOOP_CLI_CONFIG` unset. This session runs under the daemon, which sets them, and
three unrelated test files read them (see `checks.md`).

## Scenario table

```sh
uv run the-loop scenarios --root "$PWD" --glob 'cli/tests/test_collaborator_scope_integration.py' --format markdown
```

| # | Feature | Scenario | Requirement | Location |
|---|---|---|---|---|
| 1 | a collaborator grant reaches the pull requests its work item delivers | a collaborator's comment on a cross-repository pull request is forwarded | docs/specs/issue-560/bugfix.md R1.1, R1.5 | cli/tests/test_collaborator_scope_integration.py:102 |
| 2 | a collaborator grant reaches the pull requests its work item delivers | a collaborator's review and inline review comment on a bound pull request are forwarded | docs/specs/issue-560/bugfix.md R1.2 | cli/tests/test_collaborator_scope_integration.py:189 |
| 3 | a collaborator grant reaches the pull requests its work item delivers | a collaborator's webhook comment on a bound cross-repository pull request is routed | docs/specs/issue-560/bugfix.md R1.3 | cli/tests/test_collaborator_scope_integration.py:231 |
| 4 | a collaborator grant reaches the pull requests its work item delivers | a revoked collaborator is refused on a bound pull request | docs/specs/issue-560/bugfix.md R1.4 | cli/tests/test_collaborator_scope_integration.py:254 |
| 5 | a collaborator grant reaches the pull requests its work item delivers | a pull request that only claims a work item does not carry its grant | docs/specs/issue-560/bugfix.md R2.1, R2.2 (abuse cases S1, S5) | cli/tests/test_collaborator_scope_integration.py:286 |
| 6 | a collaborator grant reaches the pull requests its work item delivers | a grant does not reach another work item's pull request | docs/specs/issue-560/bugfix.md R2.3 (abuse case S2) | cli/tests/test_collaborator_scope_integration.py:349 |
| 7 | a collaborator grant reaches the pull requests its work item delivers | a collaborator's comment on a bound pull request never starts a session | docs/specs/issue-560/bugfix.md R3.1, R3.3 (abuse case S3) | cli/tests/test_collaborator_scope_integration.py:396 |
| 8 | a collaborator grant reaches the pull requests its work item delivers | a collaborator's control keyword on a bound pull request is refused | docs/specs/issue-560/bugfix.md R3.2 (abuse case S4) | cli/tests/test_collaborator_scope_integration.py:442 |
| 9 | a refusal by the poller is visible | a refused comment leaves exactly one event | docs/specs/issue-560/bugfix.md R4.1, R4.2, R4.3 (abuse cases S6, S7) | cli/tests/test_collaborator_scope_integration.py:488 |
| 10 | a refusal by the poller is visible | a refusal on another tracker is reported too | docs/specs/issue-560/bugfix.md R4.4 | cli/tests/test_collaborator_scope_integration.py:536 |
| 11 | a collaborator grant reaches the pull requests its work item delivers | a collaborator's comment reaches only the work item that granted it | docs/specs/issue-560/bugfix.md R2.3 (abuse case S2) | cli/tests/test_collaborator_scope_integration.py:570 |

## Run

```sh
uv run python -m pytest -v tests/test_collaborator_scope_integration.py
```

```text
tests/test_collaborator_scope_integration.py::test_a_collaborators_comment_on_a_cross_repository_pull_request_is_forwarded PASSED
tests/test_collaborator_scope_integration.py::test_a_collaborators_review_and_inline_review_comment_are_forwarded PASSED
tests/test_collaborator_scope_integration.py::test_a_collaborators_webhook_comment_on_a_bound_pull_request_is_routed[issue_comment] PASSED
tests/test_collaborator_scope_integration.py::test_a_collaborators_webhook_comment_on_a_bound_pull_request_is_routed[pull_request_review] PASSED
tests/test_collaborator_scope_integration.py::test_a_collaborators_webhook_comment_on_a_bound_pull_request_is_routed[pull_request_review_comment] PASSED
tests/test_collaborator_scope_integration.py::test_a_revoked_collaborator_is_refused_on_a_bound_pull_request PASSED
tests/test_collaborator_scope_integration.py::test_a_pull_request_that_only_claims_a_work_item_does_not_carry_its_grant PASSED
tests/test_collaborator_scope_integration.py::test_a_grant_does_not_reach_another_work_items_pull_request PASSED
tests/test_collaborator_scope_integration.py::test_a_collaborators_comment_on_a_bound_pull_request_never_starts_a_session PASSED
tests/test_collaborator_scope_integration.py::test_a_collaborators_control_keyword_on_a_bound_pull_request_is_refused PASSED
tests/test_collaborator_scope_integration.py::test_a_refused_comment_leaves_exactly_one_event PASSED
tests/test_collaborator_scope_integration.py::test_a_refusal_on_another_tracker_is_reported_too PASSED
tests/test_collaborator_scope_integration.py::test_a_collaborators_comment_reaches_only_the_work_item_that_granted_it PASSED
============================== 13 passed in 1.52s ==============================
```
