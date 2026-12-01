# Verification — issue-525

No testing plan: `test-planning` was skipped at phase selection, so this record stands
in for it.

The fix is on top of issue-551, which already stopped an event from *grading* an agent
node. It still let a *met* gate advance, and an empty exit chain is always met. This
change closes that case only: an inbound event at a non-human node with `exit: []` is
not evaluated and writes nothing.

## Verification results

| Activity | Command | Outcome |
|----------|---------|---------|
| New scenario over the real review loop: an unrelated event at `review` leaves the item on `review`, writes no state and posts nothing; the session's claim then moves it to `follow-up` | `cd cli && uv run python -m pytest -q tests/test_graph_review.py -k unrelated` | pass |
| The new scenario fails without the fix (`runtime.py` swapped back to `HEAD`) | same | 1 failed: `assert 'pass' == 'wait'`, which is the bug |
| issue-551's inbound rules still hold (met gate advances, human gate classifies, unmet gate records nothing) and the review walk is unchanged | `cd cli && uv run python -m pytest -q tests/test_graph_review.py tests/test_inbound_readonly_integration.py` | 71 passed |
| Full suite | `cd cli && uv run python -m pytest -q` | 8129 passed, 46 failed. All 46 pass with this daemon session's `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset (197 passed over the seven affected files). The failures come from the environment, not the change |
| Lint, format, type check, markdownlint | `uv run pre-commit run --files <changed files>` (pytest run separately, above) | pass |
