---
type: evidence
workItem: "issue-576"
---

# Test runs: one repository, three names, on GitHub Enterprise

Run on 2026-12-15 on the fix commit, with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM`, `THE_LOOP_CLI_CONFIG` and `GH_HOST` unset. `uv` on this machine is 0.13.13 and the repository pins `>=0.12,<0.13`, so the virtual environment was built with `uvx --from "uv>=0.12,<0.13" uv sync` and the commands below were run with its Python (`../.venv/bin/python -m pytest …`) in place of `uv run python -m pytest …`.

## T1: `tests/test_repo_names.py`

```text
tests/test_repo_names.py::test_both_spellings_resolve_to_the_short_name[acme/api-ghe.example.com] PASSED [  3%]
tests/test_repo_names.py::test_both_spellings_resolve_to_the_short_name[ghe.example.com/acme/api-ghe.example.com] PASSED [  6%]
tests/test_repo_names.py::test_both_spellings_resolve_to_the_short_name[GHE.Example.com/acme/api-ghe.example.com] PASSED [  9%]
tests/test_repo_names.py::test_both_spellings_resolve_to_the_short_name[acme/api-github.com] PASSED [ 12%]
tests/test_repo_names.py::test_both_spellings_resolve_to_the_short_name[github.com/acme/api-github.com] PASSED [ 15%]
tests/test_repo_names.py::test_both_spellings_resolve_to_the_short_name[github.com/acme/api-] PASSED [ 18%]
tests/test_repo_names.py::test_an_empty_name_stays_empty PASSED          [ 21%]
tests/test_repo_names.py::test_abuse_a1_a4_a_name_on_another_host_is_refused[ghe.example.com] PASSED [ 24%]
tests/test_repo_names.py::test_abuse_a1_a4_a_name_on_another_host_is_refused[github.com] PASSED [ 27%]
tests/test_repo_names.py::test_abuse_a1_a4_a_name_on_another_host_is_refused[] PASSED [ 30%]
tests/test_repo_names.py::test_abuse_a4_an_enterprise_name_is_refused_when_no_host_is_configured PASSED [ 33%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme/..] PASSED [ 36%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[../api] PASSED [ 39%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme/.] PASSED [ 42%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme/] PASSED [ 45%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[/api] PASSED [ 48%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme/a%2Fpi] PASSED [ 51%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme/a pi] PASSED [ 54%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[ghe.example.com/acme/..] PASSED [ 57%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[ghe.example.com//api] PASSED [ 60%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme] PASSED [ 63%]
tests/test_repo_names.py::test_abuse_a3_more_than_three_parts_is_refused PASSED [ 66%]
tests/test_repo_names.py::test_candidates_for_a_contributing_repository PASSED [ 69%]
tests/test_repo_names.py::test_candidates_for_the_origin_repository[] PASSED [ 72%]
tests/test_repo_names.py::test_candidates_for_the_origin_repository[acme/hub] PASSED [ 75%]
tests/test_repo_names.py::test_candidates_for_the_origin_repository[Acme/Hub] PASSED [ 78%]
tests/test_repo_names.py::test_github_com_has_no_host_qualified_candidate[github.com] PASSED [ 81%]
tests/test_repo_names.py::test_github_com_has_no_host_qualified_candidate[] PASSED [ 84%]
tests/test_repo_names.py::test_an_unknown_origin_qualifies_every_named_repository PASSED [ 87%]
tests/test_repo_names.py::test_the_lookup_returns_the_folder_that_holds_state PASSED [ 90%]
tests/test_repo_names.py::test_the_lookup_prefers_the_first_candidate_with_state PASSED [ 93%]
tests/test_repo_names.py::test_the_lookup_creates_nothing_and_defaults_to_the_short_folder PASSED [ 96%]
tests/test_repo_names.py::test_a_recorded_row_names_the_short_folder_on_an_enterprise_host PASSED [100%]
============================== 33 passed in 0.39s ==============================
```

## T2: `tests/test_graph_ghe_multirepo_integration.py`

```text
tests/test_graph_ghe_multirepo_integration.py::test_a_pr_spec_recorded_with_the_host_spelling_is_found_by_its_gate PASSED [  5%]
tests/test_graph_ghe_multirepo_integration.py::test_a_pr_spec_recorded_with_the_short_spelling_is_found_by_its_gate PASSED [ 10%]
tests/test_graph_ghe_multirepo_integration.py::test_the_origins_pull_request_named_with_pr_repo_uses_the_origins_state[] PASSED [ 15%]
tests/test_graph_ghe_multirepo_integration.py::test_the_origins_pull_request_named_with_pr_repo_uses_the_origins_state[acme/hub] PASSED [ 20%]
tests/test_graph_ghe_multirepo_integration.py::test_the_origins_pull_request_named_with_pr_repo_uses_the_origins_state[ghe.example.com/acme/hub] PASSED [ 25%]
tests/test_graph_ghe_multirepo_integration.py::test_a_declared_repository_is_matched_to_a_loop_the_daemon_started PASSED [ 30%]
tests/test_graph_ghe_multirepo_integration.py::test_every_graph_verb_reaches_the_same_folder_for_both_spellings[acme/api] PASSED [ 35%]
tests/test_graph_ghe_multirepo_integration.py::test_every_graph_verb_reaches_the_same_folder_for_both_spellings[ghe.example.com/acme/api] PASSED [ 40%]
tests/test_graph_ghe_multirepo_integration.py::test_the_work_item_review_names_the_right_repository_for_a_host_folder PASSED [ 45%]
tests/test_graph_ghe_multirepo_integration.py::test_graph_complete_on_a_loop_that_has_not_started_writes_nothing PASSED [ 50%]
tests/test_graph_ghe_multirepo_integration.py::test_a_citation_inside_the_templates_comment_is_not_read PASSED [ 55%]
tests/test_graph_ghe_multirepo_integration.py::test_legacy_state_under_a_host_qualified_folder_is_still_used PASSED [ 60%]
tests/test_graph_ghe_multirepo_integration.py::test_legacy_pr_spec_record_under_the_other_folder_is_found PASSED [ 65%]
tests/test_graph_ghe_multirepo_integration.py::test_legacy_two_folders_for_one_pull_request_hold_the_gate_and_are_named PASSED [ 70%]
tests/test_graph_ghe_multirepo_integration.py::test_legacy_origin_folder_from_pr_repo_is_the_origins_loop PASSED [ 75%]
tests/test_graph_ghe_multirepo_integration.py::test_abuse_a1_a_repository_on_another_host_is_refused_and_nothing_is_written PASSED [ 80%]
tests/test_graph_ghe_multirepo_integration.py::test_abuse_a1_the_gate_does_not_address_a_pull_request_on_another_host PASSED [ 85%]
tests/test_graph_ghe_multirepo_integration.py::test_abuse_a5_an_unfinished_or_corrupt_second_folder_holds_the_gate[implementation] PASSED [ 90%]
tests/test_graph_ghe_multirepo_integration.py::test_abuse_a5_an_unfinished_or_corrupt_second_folder_holds_the_gate[None] PASSED [ 95%]
tests/test_graph_ghe_multirepo_integration.py::test_one_pull_request_in_the_origin_repository_needs_no_pr_spec PASSED [100%]
============================== 20 passed in 3.16s ==============================
```

## T10: `-k "legacy"`

```text
tests/test_graph_ghe_multirepo_integration.py::test_legacy_state_under_a_host_qualified_folder_is_still_used PASSED [ 25%]
tests/test_graph_ghe_multirepo_integration.py::test_legacy_pr_spec_record_under_the_other_folder_is_found PASSED [ 50%]
tests/test_graph_ghe_multirepo_integration.py::test_legacy_two_folders_for_one_pull_request_hold_the_gate_and_are_named PASSED [ 75%]
tests/test_graph_ghe_multirepo_integration.py::test_legacy_origin_folder_from_pr_repo_is_the_origins_loop PASSED [100%]
======================= 4 passed, 16 deselected in 0.97s =======================
```
