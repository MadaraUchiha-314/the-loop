---
type: evidence
workItem: "issue-569"
---

# Abuse-case tests (T8)

`cd cli && uv run python -m pytest tests/test_workspace.py -k "lock or staging or repair or outside" -v`

```
tests/test_workspace.py::test_clone_lock_timeout_raises_and_runs_no_git PASSED
tests/test_workspace.py::test_clone_lock_is_per_repository PASSED
tests/test_workspace.py::test_failed_clone_leaves_no_destination_and_no_staging PASSED
tests/test_workspace.py::test_stale_staging_does_not_stop_the_next_clone PASSED
tests/test_workspace.py::test_clone_destination_outside_root_is_refused PASSED
tests/test_workspace.py::test_clone_lock_excludes_another_holder_of_the_lock_file PASSED
tests/test_workspace.py::test_broken_clone_is_repaired_and_its_worktree_kept PASSED
tests/test_workspace.py::test_repair_that_fails_raises_and_leaves_the_clone_alone PASSED
tests/test_workspace.py::test_workitem_clone_failure_leaves_no_destination_and_no_staging PASSED
tests/test_workspace.py::test_workitem_clone_survives_stale_staging_and_keeps_an_unborn_branch PASSED
====================== 10 passed, 44 deselected in 1.63s =======================
```

| Abuse case | Test |
|---|---|
| 1. Files only inside the root | `test_clone_destination_outside_root_is_refused` |
| 2. Delete only our own staging | `test_failed_clone_leaves_no_destination_and_no_staging`, `test_repair_that_fails_raises_and_leaves_the_clone_alone` |
| 3. Bounded wait, no stale lock | `test_clone_lock_timeout_raises_and_runs_no_git`, `test_clone_lock_excludes_another_holder_of_the_lock_file` |
