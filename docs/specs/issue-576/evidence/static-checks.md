---
type: evidence
workItem: "issue-576"
---

# Static checks and the whole suite: one repository, three names, on GitHub Enterprise

`make check` is five targets. Each was run on the fix on 2026-12-15. `make` itself could not run them: its recipes call `uv run`, and `uv` on this machine is 0.13.13 while the repository pins `>=0.12,<0.13`. Each recipe's command was run with the project's virtual environment, built by `uvx --from "uv>=0.12,<0.13" uv sync`.

| Target | Command run | Outcome |
|---|---|---|
| `lint` | `ruff check cli hooks` | All checks passed! |
| `lint` | `npx --yes markdownlint-cli2@0.18.1 "**/*.md"` | Summary: 0 error(s) |
| `format-check` | `ruff format --check cli hooks` | 654 files already formatted |
| `typecheck` | `uv run pyright cli` (uv 0.12.24) | 0 errors, 0 warnings, 0 informations |
| `validate` | `python scripts/validate_config.py` | 7 files VALID, none invalid |
| `test` | `cd cli && python -m pytest -q` | 1 failed, 9292 passed, 8 skipped |

## The one failing test

`tests/test_channels.py::test_casefold_binding_first_wins` fails with `assert ('C1', '1800.1') == ('C1', '1700.1')`.

It is not from this change. The same suite on `301dbf32` (this branch before any code change) gives `1 failed, 9239 passed, 8 skipped`, with the same test failing the same way. The change touches no file under `channels`. The difference of 53 passed tests is the two new test files.

## Existing multi-repository tests

`tests/test_graph_multirepo_integration.py`, `tests/test_pr_spec.py`, `tests/test_pr_spec_integration.py`, `tests/test_graph_repos.py` and `tests/test_graph_loops.py` pass with no edit: `git diff 301dbf32 --stat -- cli/tests` lists only the two new files.

## After merging `main`

`main` moved four commits (to `1fd001a8`) while this work ran, and was merged into the
branch with no conflict. On the merge: `ruff check`, `ruff format --check` and `pyright`
pass, and the whole suite gives `1 failed, 9320 passed, 8 skipped`. The one failure is
the same `test_casefold_binding_first_wins`.
