---
type: evidence
workItem: "issue-566"
---

# T12 — the repository gate

Run at commit `66650a97` (the same commit before and after the run, no code file
changed in the working tree), with `THE_LOOP_INSTANCE`,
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
Linting: 2117 file(s)
Summary: 0 error(s)
uv run ruff format --check cli hooks
613 files already formatted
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
8941 passed, 2 skipped, 2 warnings in 368.95s (0:06:08)
```

| Stage | Outcome |
|---|---|
| `ruff check` | no finding |
| `markdownlint` | 2117 files, 0 errors |
| `ruff format --check` | 613 files, none to reformat |
| `pyright` | 0 errors, 0 warnings |
| config validation | 7 files valid |
| `pytest` (the whole suite, the parity tests included) | 8941 passed, 2 skipped, 0 failed |

The two warnings are one pydantic `UnsupportedFieldAttributeWarning` in
`tests/test_manager_integration.py` and one `DeprecationWarning` for `os.fork()` in
`tests/test_runlock.py`. None is in a file of this change.

The evidence files were being rewritten while this run's markdownlint stage ran (it
counted 2117 files, the earlier versions of these among them), so they were linted
again on their own once they were final:

```sh
npx --yes markdownlint-cli2@0.18.1 "docs/specs/issue-566/evidence/*.md"
```

```text
Linting: 9 file(s)
Summary: 0 error(s)
```
