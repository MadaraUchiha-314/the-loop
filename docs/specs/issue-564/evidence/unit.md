---
type: evidence
workItem: "issue-564"
---

# T1 — unit: the two guards

Run at commit `d49ac7f7` with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and
`THE_LOOP_CLI_CONFIG` unset.

```sh
cd cli && uv run python -m pytest -v tests/test_tmux_runner.py tests/test_respawn_checkout.py -k "missing"
```

```text
tests/test_tmux_runner.py::TestTmuxRunner::test_spawn_into_a_missing_directory_fails_without_running_tmux[False] PASSED
tests/test_tmux_runner.py::TestTmuxRunner::test_spawn_into_a_missing_directory_fails_without_running_tmux[True] PASSED
tests/test_respawn_checkout.py::test_trust_is_not_written_or_reported_for_a_missing_directory PASSED
… 8 older tests whose names contain "missing" (session-missing deliveries) PASSED
11 passed, 157 deselected in 0.31s
```

- `[False]` / `[True]`: a fresh spawn and a resume into a missing directory fail with
  an error naming it, and no tmux command runs (R4.1, R4.2).
- The trust step writes nothing and emits `workspace.trust_failed`, never
  `workspace.trusted`, for a missing directory (R3.1, R3.2).
