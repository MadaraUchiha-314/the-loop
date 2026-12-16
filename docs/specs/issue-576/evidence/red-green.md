---
type: evidence
workItem: "issue-576"
---

# Red before green: one repository, three names, on GitHub Enterprise

The two new test files were copied into a clean checkout of `301dbf32` (the spec commit, with none of the fix) and run there, then run on the fix.

## Red: `tests/test_repo_names.py` on `301dbf32`

The resolver and the lookup do not exist, so the file does not import.

```text
==================================== ERRORS ====================================
__________________ ERROR collecting tests/test_repo_names.py ___________________
E   ImportError: cannot import name 'first_with_state' from 'the_loop.graph.hooks.loops' 
ERROR tests/test_repo_names.py
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.09s
```

## Red: `tests/test_graph_ghe_multirepo_integration.py` on `301dbf32`

```text
FAILED tests/test_graph_ghe_multirepo_integration.py::test_a_pr_spec_recorded_with_the_host_spelling_is_found_by_its_gate
FAILED tests/test_graph_ghe_multirepo_integration.py::test_a_pr_spec_recorded_with_the_short_spelling_is_found_by_its_gate
FAILED tests/test_graph_ghe_multirepo_integration.py::test_the_origins_pull_request_named_with_pr_repo_uses_the_origins_state[acme/hub]
FAILED tests/test_graph_ghe_multirepo_integration.py::test_the_origins_pull_request_named_with_pr_repo_uses_the_origins_state[ghe.example.com/acme/hub]
FAILED tests/test_graph_ghe_multirepo_integration.py::test_a_declared_repository_is_matched_to_a_loop_the_daemon_started
FAILED tests/test_graph_ghe_multirepo_integration.py::test_every_graph_verb_reaches_the_same_folder_for_both_spellings[ghe.example.com/acme/api]
FAILED tests/test_graph_ghe_multirepo_integration.py::test_the_work_item_review_names_the_right_repository_for_a_host_folder
FAILED tests/test_graph_ghe_multirepo_integration.py::test_graph_complete_on_a_loop_that_has_not_started_writes_nothing
FAILED tests/test_graph_ghe_multirepo_integration.py::test_a_citation_inside_the_templates_comment_is_not_read
FAILED tests/test_graph_ghe_multirepo_integration.py::test_legacy_state_under_a_host_qualified_folder_is_still_used
FAILED tests/test_graph_ghe_multirepo_integration.py::test_legacy_pr_spec_record_under_the_other_folder_is_found
FAILED tests/test_graph_ghe_multirepo_integration.py::test_legacy_two_folders_for_one_pull_request_hold_the_gate_and_are_named
FAILED tests/test_graph_ghe_multirepo_integration.py::test_legacy_origin_folder_from_pr_repo_is_the_origins_loop
FAILED tests/test_graph_ghe_multirepo_integration.py::test_abuse_a1_a_repository_on_another_host_is_refused_and_nothing_is_written
FAILED tests/test_graph_ghe_multirepo_integration.py::test_abuse_a1_the_gate_does_not_address_a_pull_request_on_another_host
15 failed, 4 passed in 2.56s
```

The four that pass on the unfixed code: the origin pull request named with no `--pr-repo`; the verbs given the short spelling only; and the two A5 cases, where the old code counted each folder as its own unfinished loop and so also waited.

## Green: both files on the fix

```text
52 passed in 2.95s
```
