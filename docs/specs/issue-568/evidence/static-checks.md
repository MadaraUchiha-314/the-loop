---
type: evidence
workItem: "issue-568"
---

# Static checks (T12)

Run on 2026-12-13, commit `bde767f2`, macOS.

`make check` could not run as written on this machine: the Makefile calls `uv`, the
repository pins uv to `>=0.12, <0.13`, and the installed `uv` is 0.13. Each command of
`make check` was run with a pinned uv 0.12.17 instead.

| Step of `make check` | Command run | Result |
|---|---|---|
| lint | `uv run ruff check cli hooks` | All checks passed |
| lint | `npx --yes markdownlint-cli2@0.18.1 "**/*.md"` | 2,137 files, 0 errors |
| format-check | `uv run ruff format --check cli hooks` | 649 files already formatted |
| typecheck | `uv run pyright --pythonversion 3.10 cli` | 1 error, not in this diff (below) |
| validate | `uv run python scripts/validate_config.py` | every file VALID |
| test | `cd cli && uv run python -m pytest -q` | see `tests.md`, row T6 |

The one type error: `cli/the_loop/harness/codex_agent.py:33` — `Import "tomli" could not
be resolved`. The local Python is 3.15, and `tomli` is a dependency only below 3.11, so
it is not installed here. CI runs pyright on Python 3.10, where it is.

`--pythonversion 3.10` is given because CI's Python is 3.10 and the local one is 3.15.
Without it, a use of newer syntax passes here and fails in CI. That happened once on
this pull request.
