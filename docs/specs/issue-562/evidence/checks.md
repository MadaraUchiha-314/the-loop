---
type: evidence
workItem: "issue-562"
---

# The repository's own checks

## T12: `make check`

Run on the tree that commit `ca5d2928` holds, with `THE_LOOP_INSTANCE`,
`THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset. This session runs under a
the-loop daemon, and those variables would point the tests at the daemon's own
configuration.

```sh
env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG make check
```

```text
All checks passed!
Summary: 0 error(s)
586 files already formatted
0 errors, 0 warnings, 0 informations
uv run python scripts/validate_config.py
8256 passed, 2 skipped, 5 warnings in 308.24s (0:05:08)
```

Exit code 0. The lines are, in order: `ruff check`, `markdownlint` over every markdown
file, `ruff format --check`, `pyright`, the config validation and the whole test suite.

No existing test was changed. The suite had 8215 tests on the base commit and has 41
more here, all in the two new files.

## One CI failure that is not this change's

The `checks` job failed once on `c369508`, a commit that held only spec files, in
`tests/test_hosted_reconcile.py::test_an_unrelated_edit_and_an_unparseable_one_leave_the_set_alone`.
That test waits on a file watcher with fixed sleeps. It passed five times in a row
locally and in every whole-suite run here. It was reported on the pull request and no
code was changed for it.
