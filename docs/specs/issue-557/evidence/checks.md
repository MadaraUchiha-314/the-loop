# The repository's full check

Work item issue-557, testing-plan activity T12. Run on 2026-11-30 in the work item's checkout.

Every command below was run with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset. This session runs inside a the-loop daemon, and those variables make about 46 unrelated tests fail on an untouched checkout of `main` too (poller status, stop-check). They are not set in CI.

## Command

```sh
make check
```

`make check` runs `ruff check`, the markdown lint over every markdown file, `ruff format --check`, `pyright`, the config validation and the CLI test suite: the same commands as the pre-commit hooks and CI.

## Output (the result line of each step)

```text
uv run ruff check cli hooks
All checks passed!
npx --yes markdownlint-cli2@0.18.1 "**/*.md"
Summary: 0 error(s)
uv run ruff format --check cli hooks
582 files already formatted
uv run pyright cli
0 errors, 0 warnings, 0 informations
uv run python scripts/validate_config.py
cd cli && uv run python -m pytest -q
8170 passed, 2 skipped, 5 warnings in 296.54s (0:04:56)
exit=0
```

This run was made after both self-review rounds and the critic round. One more commit followed it, the hardening from the security review; the whole test suite was run again after that commit and is in [`unit.md`](unit.md).
