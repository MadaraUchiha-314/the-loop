---
type: evidence
workItem: "issue-569"
---

# Final validation: concurrent spawns for one repository race on the shared clone

Summarised from `testing-plan.md` § Verification results. Tests are in
`cli/tests/test_workspace.py`.

## Final validation evidence

| Acceptance criterion | How it was proved | Where |
|----------------------|-------------------|-------|
| R1.1, R1.2, R1.5 one clone under concurrency | `test_concurrent_ensure_clone_clones_once`: 4 callers, 1 clone, all served. Red before the fix (3 of 4 callers failed) | [`unit.md`](unit.md) |
| R1.2 exclusion across processes | `test_clone_lock_excludes_another_holder_of_the_lock_file`: a `flock` held on the lock file through another descriptor blocks the caller | [`security-tests.md`](security-tests.md) |
| R1.3 no wait across repositories | `test_clone_lock_is_per_repository` | [`security-tests.md`](security-tests.md) |
| R1.4 bounded wait | `test_clone_lock_timeout_raises_and_runs_no_git` | [`security-tests.md`](security-tests.md) |
| R2.1, R2.2 failed clone leaves nothing | `test_failed_clone_leaves_no_destination_and_no_staging` | [`security-tests.md`](security-tests.md) |
| R2.3 recovery after a dead process | `test_stale_staging_does_not_stop_the_next_clone`, `test_each_clone_attempt_stages_in_its_own_directory` | [`unit.md`](unit.md) |
| R2.4 clone strategy | `test_workitem_clone_failure_leaves_no_destination_and_no_staging`, `test_workitem_clone_survives_stale_staging_and_keeps_an_unborn_branch` | [`security-tests.md`](security-tests.md) |
| R3.1, R3.2, R3.3, R3.5 repair keeps worktrees | `test_broken_clone_is_repaired_and_its_worktree_kept` | [`unit.md`](unit.md) |
| R3.4 failed repair changes nothing | `test_repair_that_fails_raises_and_leaves_the_clone_alone` | [`security-tests.md`](security-tests.md) |
| R4.1, R4.2 nothing else changes | Existing workspace tests pass unchanged; full suite shows no regression against `main` | [`regression.md`](regression.md) |
| Abuse case 1, files only inside the root | `test_clone_destination_outside_root_is_refused`, `test_symlinked_staging_parent_outside_root_is_refused` | [`security-tests.md`](security-tests.md) |
| Abuse case 2, delete only our staging | the failed-clone and failed-repair tests above | [`security-tests.md`](security-tests.md) |
| Abuse case 3, bounded wait and no stale lock | the lock timeout test above (it clones after the holder is gone) | [`security-tests.md`](security-tests.md) |

**Not proved by a test:** a real second process holding the lock (the test uses a
second file descriptor in one process, which `flock` treats the same way), and a
`git clone` orphaned by a killed parent. The live reproduction through the
poller (three armed issues, service restart) was not run.

After the critic fixes the workspace test file has 56 tests, all passing
(`cd cli && uv run python -m pytest -q tests/test_workspace.py`: `56 passed`).
