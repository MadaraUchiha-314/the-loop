# Checks: `make check` on the final code

Testing-plan row T12. Run from the repository root at commit `bf546e23`.

```sh
env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG make check
```

Exit code 0. The lines that carry a verdict:

```text
uv run ruff check cli hooks
All checks passed!
npx --yes markdownlint-cli2@0.18.1 "**/*.md"
Summary: 0 error(s)
uv run ruff format --check cli hooks
583 files already formatted
uv run pyright cli
0 errors, 0 warnings, 0 informations
uv run python scripts/validate_config.py
VALID   .the-loop/harness-config.yaml
VALID   skills/the-loop/templates/harness-config.yaml
VALID   .the-loop/collaborators.yaml
VALID   skills/the-loop/templates/collaborators.yaml
VALID   .the-loop/cli-config.yaml
VALID   skills/the-loop/templates/cli-config.yaml
VALID   skills/the-loop/templates/gateway-config.yaml
cd cli && uv run python -m pytest -q
8215 passed, 2 skipped, 3 warnings in 306.22s (0:05:06)
```

## Why three variables are unset

This session runs under the the-loop daemon, which sets `THE_LOOP_INSTANCE`,
`THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG`. With them set, 39 tests in three files
this change does not touch (`test_poll_command.py`, `test_poll_status.py`,
`test_stop_check.py`) read the daemon's own configuration and fail. With them unset,
as in CI, those files pass. That is a property of the tests' isolation, not of this
change, and it is not fixed here.

## Runs that were not green

| Run | Result | Cause |
|---|---|---|
| Whole suite, variables set, before and after the change | 39 failed in the three files above | the daemon's variables, see above |
| `make check`, while the critic and the security review ran on the same machine | 1 failed: `test_session_credentials_integration.py::test_issue_533_rotating_the_source_marks_the_session_stale` | not established. The file passes alone (3 passed) and in the final run. The change does not touch session credentials |
| `make check`, after the critic fix | type check failed: one error in a test helper this change added | fixed in `bf546e2` |

## No existing test had to change

The plan expected tests that asserted the claim-only behaviour. There were none: the
suite passed without any existing assertion being edited. Two test harnesses were
re-pointed from the roster store to the shared check, as the daemon is.
