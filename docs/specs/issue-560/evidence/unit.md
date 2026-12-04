# Unit tests: the grant-scope check and the state proof

Testing-plan rows T1 and T10.

Run from `cli/` at commit `bf546e23`, with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and
`THE_LOOP_CLI_CONFIG` unset. This session runs under the daemon, which sets them, and
three unrelated test files read them (see `checks.md`).

## T1: the whole file

```sh
uv run python -m pytest -q tests/test_collaborators.py
```

```text
..............                                                           [100%]
86 passed in 0.78s
```

## T10: only a `linkedBy: session` row is the proof

```sh
uv run python -m pytest -v tests/test_collaborators.py -k "row or state_that or own_row"
```

```text
tests/test_collaborators.py::test_a_row_the_explicit_link_wrote_is_the_proof PASSED
tests/test_collaborators.py::test_a_row_routing_inferred_is_not_the_proof[rows0] PASSED
tests/test_collaborators.py::test_a_row_routing_inferred_is_not_the_proof[rows1] PASSED
tests/test_collaborators.py::test_a_row_routing_inferred_is_not_the_proof[rows2] PASSED
tests/test_collaborators.py::test_a_row_routing_inferred_is_not_the_proof[rows3] PASSED
tests/test_collaborators.py::test_the_work_items_own_row_is_not_a_delivery PASSED
tests/test_collaborators.py::test_a_state_that_cannot_be_read_proves_nothing PASSED
tests/test_collaborators.py::test_the_refs_a_grant_covers_are_the_ones_an_event_is_narrowed_to PASSED
======================= 8 passed, 78 deselected in 0.68s =======================
```

`test_a_row_the_explicit_link_wrote_is_the_proof` reads a state row in the format
written before this change, so a pull request linked earlier needs no re-linking.

## Mutation runs: do these tests fail when the check is weakened?

The unit tests of tasks 2 and 3 were written after the code, so they have no red run
of their own. Two temporary mutations stand in for it. Each was reverted afterwards.

| Mutation | Result |
|---|---|
| (run before the last two fixes) The state proof accepts any row (drops `linkedBy == "session"` and the self-row test) | 4 failed, 92 passed: the three `linkedBy` cases and the self row |
| The scope ignores the state proof and trusts the registry | 5 failed, 91 passed: `test_a_registry_binding_alone_proves_nothing`, three fail-closed cases, and the claim-only integration scenario |
