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
