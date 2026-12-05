---
type: evidence
workItem: "issue-564"
---

# T12 — the repository's own checks

Run on the tree that commit `d49ac7f7` holds, with `THE_LOOP_INSTANCE`,
`THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset (this session runs under a
the-loop daemon, and those variables would point the tests at its configuration).

```sh
env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG make check
```

```text
All checks passed!
Summary: 0 error(s)
588 files already formatted
0 errors, 0 warnings, 0 informations
uv run python scripts/validate_config.py
8274 passed, 2 skipped, 2 warnings in 309.74s (0:05:09)
```

Exit code 0. The lines are, in order: `ruff check`, `markdownlint` over every markdown
file, `ruff format --check`, `pyright`, the config validation and the whole test suite.

The first full run (before the fix was finished) had 41 failures: 40 tmux-runner unit
tests that spawn into the made-up checkout `/work`, which the new guard (R4) correctly
refuses, and the strings-catalog test, which could not see a key built with an
f-string. The runner tests got a module fixture that makes `/work` exist (no test was
weakened: a genuinely missing directory still fails the guard); the lookup was changed
to `strings.section`. A second run failed on `ruff format` and two `pyright` errors in
the new test file; both were fixed before the run above.
