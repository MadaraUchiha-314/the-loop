---
type: evidence
workItem: "issue-566"
---

# T12 — the repository gate

Run on the code that commit `4b72d6fa` holds (two documentation-only commits landed
during the run and change no code), with `THE_LOOP_INSTANCE`,
`THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset (this session runs under a
the-loop daemon, and those variables would point the tests at its configuration).

```sh
env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG make check
```

Exit code 0. The final lines of each stage, in the order `make check` runs them:

```text
uv run ruff check cli hooks
All checks passed!
npx --yes markdownlint-cli2@0.18.1 "**/*.md"
Linting: 2114 file(s)
Summary: 0 error(s)
uv run ruff format --check cli hooks
608 files already formatted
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
8778 passed, 2 skipped, 3 warnings in 340.95s (0:05:40)
```

| Stage | Outcome |
|---|---|
| `ruff check` | no finding |
| `markdownlint` | 2114 files, 0 errors |
| `ruff format --check` | 608 files, none to reformat |
| `pyright` | 0 errors, 0 warnings |
| config validation | 7 files valid |
| `pytest` (the whole suite, the parity tests included) | 8778 passed, 2 skipped, 0 failed |

The three warnings are two pydantic `UnsupportedFieldAttributeWarning`s in
`tests/test_manager_integration.py` and one `DeprecationWarning` for `os.fork()` in
`tests/test_runlock.py`. None is in a file of this change.

The evidence files were being rewritten while this run's markdownlint stage ran (it
counted 2114 files, the earlier versions of these among them), so they were linted
again on their own once they were final:

```sh
npx --yes markdownlint-cli2@0.18.1 "docs/specs/issue-566/evidence/*.md"
```

```text
Linting: 9 file(s)
Summary: 0 error(s)
```
