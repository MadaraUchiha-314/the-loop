---
type: evidence
workItem: "issue-564"
---

# Red, then green: the reported scenario

## T2-red — the unfixed code

The new test files were copied onto the base commit `2ea6aa54` (a temporary git
worktree, removed afterwards) and run there, with `THE_LOOP_INSTANCE`,
`THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset.

```sh
cd cli && uv run python -m pytest -q -rf tests/test_respawn_checkout_integration.py tests/test_respawn_checkout.py
```

```text
FAILED tests/test_respawn_checkout_integration.py::test_a_respawn_after_cleanup_prepares_the_checkout_again
FAILED tests/test_respawn_checkout_integration.py::test_a_pull_request_event_in_the_same_repository_checks_out_its_head
FAILED tests/test_respawn_checkout_integration.py::test_a_payload_naming_another_repository_does_not_change_the_checkout
FAILED tests/test_respawn_checkout_integration.py::test_a_prepared_directory_that_differs_is_used_and_recorded
FAILED tests/test_respawn_checkout_integration.py::test_without_a_workspace_root_a_respawn_with_no_checkout_fails_visibly
FAILED tests/test_respawn_checkout_integration.py::test_a_workspace_failure_fails_the_respawn_visibly
FAILED tests/test_respawn_checkout_integration.py::test_a_session_whose_repository_cannot_be_named_fails_visibly
FAILED tests/test_respawn_checkout_integration.py::test_a_failed_respawn_is_not_retried_and_each_event_posts_one_comment
FAILED tests/test_respawn_checkout_integration.py::test_a_pull_request_session_that_cannot_respawn_tells_the_work_item
FAILED tests/test_respawn_checkout.py::test_trust_is_not_written_or_reported_for_a_missing_directory
10 failed, 2 passed in 20.42s
```

The reported scenario fails because the harness is started in the deleted
directory: no `workspace.prepared`, no checkout on disk. The two that pass are the
unchanged paths (a checkout that exists; trust for an existing directory), which
must pass before and after.

## Green — the fix

```sh
cd cli && uv run python -m pytest -q tests/test_tmux_runner.py tests/test_strings_catalog.py tests/test_respawn_checkout.py tests/test_respawn_checkout_integration.py
```

```text
197 passed in 2.71s
```
