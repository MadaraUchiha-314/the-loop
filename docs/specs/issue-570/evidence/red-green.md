---
type: evidence
workItem: "issue-570"
---

# Red, then green (T1-red)

Run on 2026-12-13, macOS, Python 3.15, from `cli/` with `THE_LOOP_INSTANCE`,
`THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset.

## Red: the new test file on the unfixed code

A checkout of `origin/main` (`cfd2f9e3`) with only
`cli/tests/test_trust_repository_root.py` added.

```
$ python -m pytest -q tests/test_trust_repository_root.py
13 failed, 13 passed in 1.07s
```

The regression test of criterion 5.1 is among the failures:

```
FAILED tests/test_trust_repository_root.py::test_a_worktree_spawn_trusts_the_main_clone
E       KeyError: '<tmp>/workspace/github.com/octo/repo'
```

The trust write for the worktree held no key for the main clone.

The 13 that pass on the unfixed code are the cases the fix must not change. Each
asserts "no extra key": the plain clone (2), the second call for the same worktree, the
broken-metadata cases (6), the stale `.git` file above a subdirectory (2), the
unreadable `.git` file and the bare-repository worktree.

## Green: the same file on the fix

Commit `85e588a2`.

```
$ python -m pytest -q tests/test_trust_repository_root.py
26 passed in 1.04s
```
