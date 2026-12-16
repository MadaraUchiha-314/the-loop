---
type: evidence
workItem: "issue-569"
---

# Regression: full check and suite (T12)

## `make check`

Lint, markdown lint, format, types and config validation pass:

```
uv run ruff check cli hooks
All checks passed!
npx --yes markdownlint-cli2@0.18.1 "**/*.md"
Summary: 0 error(s)
uv run ruff format --check cli hooks
652 files already formatted
uv run pyright cli
0 errors, 0 warnings, 0 informations
```

## `make test`

Run with the session's `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and
`THE_LOOP_CLI_CONFIG` unset. Inside a the-loop session those variables leak into
the suite and fail 49 tests that pass without them.

```
3 failed, 9249 passed, 8 skipped, 1 warning in 461.09s (0:07:41)
FAILED tests/test_channels.py::test_casefold_binding_first_wins
FAILED tests/test_hosted_ingress_integration.py::test_start_hosts_everything_in_one_process_and_stop_ends_it
FAILED tests/test_hosted_ingress_integration.py::test_a_standalone_daemon_is_not_fought_over
```

The three failures are not this change's. A clean checkout of `origin/main`
(`e0cc4d8f`) on the same machine fails the same three, and no other:

```
cd cli && uv run python -m pytest -q tests/test_channels.py tests/test_hosted_ingress_integration.py
3 failed, 116 passed in 93.40s (0:01:33)
```

None of the three imports or exercises the workspace. The pull request's CI run
is the confirmation on a clean machine.
