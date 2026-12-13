---
type: evidence
workItem: "issue-570"
---

# Final validation: the trust step also trusts the repository root of the spawn directory

Summarised from the Verification results in [`testing-plan.md`](../testing-plan.md),
executed at commit `85e588a2`.

## Final validation evidence

| Acceptance criterion | How it was proved | Where |
|----------------------|-------------------|-------|
| 1.1 a linked worktree: the repository root's key is written | Unit test on a real worktree; red on `origin/main`, green on the fix. Dispatcher scenario under both scopes. Real Claude Code shows no dialog | `red-green.md`, `tests.md`, `manual.md` |
| 1.2 a subdirectory | `test_a_subdirectory_spawn_trusts_the_repository_root` | `tests.md` |
| 1.3 normalised, realpath alias included | `test_a_symlinked_path_records_the_root_under_both_names` | `tests.md` |
| 1.4 a plain clone writes no extra key | `test_a_plain_clone_writes_no_extra_key` (with and without a workspace root) | `tests.md` |
| 1.5 every path that runs the trust step | The change is in the store every path calls; the dispatcher scenario; the existing respawn, standing-session and checkpoint suites pass | `tests.md` |
| 1.6 no rewrite when the value holds | `test_a_second_call_for_the_same_worktree_writes_nothing` | `tests.md` |
| 2.1 `scope: directory` writes the repository root, not the workspace root | `test_directory_scope_still_trusts_the_repository_root`; the manual check ran under `scope: directory` | `tests.md`, `manual.md` |
| 2.2 `scope: workspace-root` writes both | `test_workspace_root_scope_trusts_both` | `tests.md` |
| 2.3 disabled writes nothing | existing `test_disabled_trust_writes_nothing_at_all`, unchanged | `tests.md` |
| 3.1 `/` and the home directory are refused, with a warning | two guard tests | `security-tests.md` |
| 3.2 an unresolved repository root changes nothing and the spawn goes on | eleven guard tests | `security-tests.md` |
| 3.3 the repository root only | `test_guard_a_worktree_write_holds_exactly_the_allowed_keys` | `security-tests.md` |
| 4.1 the spawn directory keeps both flags | `test_the_spawn_directory_keeps_both_flags_and_the_root_gets_trust_only`; the existing trust tests pass unedited | `tests.md` |
| 4.2 the audit record names the repository root | `test_the_applied_note_names_the_repository_root`; the dispatcher scenario reads `workspace.trusted` | `tests.md` |
| 5.1 – 5.4 the regression and guard tests exist | 26 tests in `cli/tests/test_trust_repository_root.py`, 2 in `test_trust_integration.py` | `tests.md` |
| 5.5 real Claude Code, after the trust step alone, shows no dialog | Claude Code 2.1.346 in tmux: the dialog with today's keys, the prompt after the fix | `manual.md` |

## What is not proved here

- A spawn through a running daemon into a real work item's worktree. The first such
  spawn after release is that proof.
- A green whole suite on this machine: 3 tests fail locally for reasons outside this
  change (`tests.md`). CI on the pull request decides.
