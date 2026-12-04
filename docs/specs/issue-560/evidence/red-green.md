# Red, then green: the regression scenario

Requirement: `bugfix.md` 1.5. Test: `cli/tests/test_collaborator_scope_integration.py`.

## Red: on the unfixed code (commit `035b48f7`)

Command, run from `cli/`:

```sh
uv run python -m pytest -q tests/test_collaborator_scope_integration.py
```

```text
E       AssertionError: assert [] == ['comment-IC_dana']
E         
E         Right contains one more item: 'comment-IC_dana'
E         Use -v to get more diff

tests/test_collaborator_scope_integration.py:123: AssertionError
=========================== short test summary info ============================
FAILED tests/test_collaborator_scope_integration.py::test_a_collaborators_comment_on_a_cross_repository_pull_request_is_forwarded
1 failed in 0.23s
```

The collaborator's comment was not handed on: the bug.

## Green: on the fix (commit `26d04249`)

The same test, run from `cli/`:

```sh
uv run python -m pytest -v tests/test_collaborator_scope_integration.py
```

```text
tests/test_collaborator_scope_integration.py::test_a_collaborators_comment_on_a_cross_repository_pull_request_is_forwarded PASSED
============================== 12 passed in 1.18s ==============================
```

## A second red, then green: the critic's finding

`test_a_collaborators_comment_reaches_only_the_work_item_that_granted_it` was added
before its fix. On the code of commit `1922943` it failed: the event a collaborator's
comment produced still carried the refs the pull request's metadata named.

```text
E       AssertionError: assert ['github:acme.../service#281'] == ['github:acme.../service#281']
E         At index 0 diff: 'github:acme/service#764' != 'github:acme/hub#764'
1 failed, 12 passed in 1.21s
```

On the fix (commit `ccbc407`) and on the final commit `bf546e23` it passes: see
[`integration.md`](integration.md), 13 passed.
