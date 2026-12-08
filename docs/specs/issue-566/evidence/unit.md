---
type: evidence
workItem: "issue-566"
---

# T1 — unit: the comment, the git rules and the decisions

Run at commit `4b72d6fa` with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and
`THE_LOOP_CLI_CONFIG` unset.

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG uv run python -m pytest -q tests/test_checkpoint_ownership.py tests/test_checkpoint_git.py tests/test_checkpoint_command.py
```

```text
349 passed in 6.07s
```

Exit code 0. No test failed, was skipped or was deselected.

| File | Tests | What it covers |
|---|---|---|
| `tests/test_checkpoint_ownership.py` | 119 | The ownership comment's grammar: it round-trips through the GitHub and the Jira rendering, a marked comment that does not parse is unreadable, no forbidden field can be rendered. The provider calls and the lease store that finds, creates and edits the comment (R4.2, R4.3, R4.6, R4.8). |
| `tests/test_checkpoint_git.py` | 163 | The git operations of `save` and `resume`, on real git in a temporary directory: the checkpoint commit and its trailer, a commit with the same wording and no trailer is not a checkpoint commit, the ref-name and repository-name rules, the push without force, the bounded waits (R2.4–R2.7, R2.9, R3.1–R3.6, R6.15, R6.16). |
| `tests/test_checkpoint_command.py` | 67 | The decision table of `resume` for each owner and state, with and without `--take-over`; the selection under `--all` for `save` and `resume`; a ref with `--all`, and neither, as usage errors; one failing item does not stop the rest; the closed forms of the resumed message (R1.2–R1.7, R6.1–R6.4, R7.1, R7.2, R8.3). |

The counts per file are from `pytest --collect-only -q` on each file at the same commit;
their sum is the 349 of the run.
