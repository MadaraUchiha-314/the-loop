---
type: evidence
workItem: "issue-570"
---

# Static checks (T12)

Run on 2026-12-13, commit `85e588a2`, macOS.

`make check` could not run as written on this machine: the Makefile calls `uv`, the
repository pins uv to `>=0.12, <0.13`, and the installed `uv` is 0.13. Each command of
`make check` was run with a pinned uv 0.12.17 (`uvx uv@0.12.17`) instead.

| Step of `make check` | Command run | Result |
|---|---|---|
| lint | `uv run ruff check cli hooks` | All checks passed |
| lint | `npx --yes markdownlint-cli2@0.18.1 "**/*.md"` | 2,160 files, 0 errors |
| format-check | `uv run ruff format --check cli hooks` | 652 files already formatted |
| typecheck | `uv run pyright --pythonversion 3.10 cli` | 1 error, not in this diff (below) |
| validate | `uv run python scripts/validate_config.py` | 7 files, every one VALID |
| test | `cd cli && python -m pytest -q` | see `tests.md` |

The one type error: `cli/the_loop/harness/codex_agent.py:33` — `Import "tomli" could not
be resolved`. The local Python is 3.15, and `tomli` is a dependency only below 3.11.
The same error is recorded for issue-568. This pull request changes that file, but not
that line.
