---
type: evidence
workItem: "issue-569"
---

# Unit tests: the guarded clone path

## Red, before the fix

`cd cli && uv run python -m pytest -q tests/test_workspace.py -k concurrent`, on
the tests of commit `d12713c9` with the pre-fix `workspace.py`:

```
E       assert [WorkspaceErr... directory.")] == []
E         Left contains 3 more items, first extra item: WorkspaceError("git clone exited 128: fatal: destination path '<tmp>/root/github.com/octo/repo' already exists and is not an empty directory.")
1 failed, 47 deselected in 0.13s
```

Four concurrent callers, three failed clones. The task 1 tests were 5 failed, 43
passed before the fix. The task 2 tests were 2 failed, 50 passed before the
repair existed. The two task 3 tests were added together with their code and
were not observed red.

## Green, after the fix (T1)

`cd cli && uv run python -m pytest -q tests/test_workspace.py`

```
54 passed in 9.41s
```

## The repair test (T10)

`tests/test_workspace.py::test_broken_clone_is_repaired_and_its_worktree_kept`
builds the reported state (HEAD at `refs/heads/.invalid`, no local branch, no
index, one worktree with a commit on `feat` and an uncommitted file) and passes:

```
tests/test_workspace.py::test_broken_clone_is_repaired_and_its_worktree_kept PASSED
tests/test_workspace.py::test_concurrent_ensure_clone_clones_once PASSED
tests/test_workspace.py::test_empty_origin_clone_is_accepted PASSED
```
