---
type: evidence
workItem: "issue-576"
---

# Security tests: one repository, three names, on GitHub Enterprise

One line per abuse case of `bugfix.md` § Security considerations, then the run.

| Abuse case | Test |
|---|---|
| A1 foreign host, resolver | `test_repo_names.py::test_abuse_a1_a4_a_name_on_another_host_is_refused` |
| A1 foreign host, verbs, `graph pr-spec`, `graph repos`, daemon; nothing written | `test_graph_ghe_multirepo_integration.py::test_abuse_a1_a_repository_on_another_host_is_refused_and_nothing_is_written` |
| A1 foreign host, `pr-spec-current` gate | `test_graph_ghe_multirepo_integration.py::test_abuse_a1_the_gate_does_not_address_a_pull_request_on_another_host` |
| A2 bad segment | `test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused` (10 names) |
| A3 too many parts | `test_repo_names.py::test_abuse_a3_more_than_three_parts_is_refused` |
| A4 no host configured | `test_repo_names.py::test_abuse_a4_an_enterprise_name_is_refused_when_no_host_is_configured`, and the `""` case of the A1 resolver test |
| A5 two folders | `test_graph_ghe_multirepo_integration.py::test_abuse_a5_an_unfinished_or_corrupt_second_folder_holds_the_gate` (unfinished, corrupt) |

## T8: `-k "abuse"`

```text
tests/test_repo_names.py::test_abuse_a1_a4_a_name_on_another_host_is_refused[ghe.example.com] PASSED [  5%]
tests/test_repo_names.py::test_abuse_a1_a4_a_name_on_another_host_is_refused[github.com] PASSED [ 10%]
tests/test_repo_names.py::test_abuse_a1_a4_a_name_on_another_host_is_refused[] PASSED [ 15%]
tests/test_repo_names.py::test_abuse_a4_an_enterprise_name_is_refused_when_no_host_is_configured PASSED [ 21%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme/..] PASSED [ 26%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[../api] PASSED [ 31%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme/.] PASSED [ 36%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme/] PASSED [ 42%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[/api] PASSED [ 47%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme/a%2Fpi] PASSED [ 52%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme/a pi] PASSED [ 57%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[ghe.example.com/acme/..] PASSED [ 63%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[ghe.example.com//api] PASSED [ 68%]
tests/test_repo_names.py::test_abuse_a2_a_bad_segment_is_refused[acme] PASSED [ 73%]
tests/test_repo_names.py::test_abuse_a3_more_than_three_parts_is_refused PASSED [ 78%]
tests/test_graph_ghe_multirepo_integration.py::test_abuse_a1_a_repository_on_another_host_is_refused_and_nothing_is_written PASSED [ 84%]
tests/test_graph_ghe_multirepo_integration.py::test_abuse_a1_the_gate_does_not_address_a_pull_request_on_another_host PASSED [ 89%]
tests/test_graph_ghe_multirepo_integration.py::test_abuse_a5_an_unfinished_or_corrupt_second_folder_holds_the_gate[implementation] PASSED [ 94%]
tests/test_graph_ghe_multirepo_integration.py::test_abuse_a5_an_unfinished_or_corrupt_second_folder_holds_the_gate[None] PASSED [100%]
====================== 19 passed, 33 deselected in 0.59s =======================
```
