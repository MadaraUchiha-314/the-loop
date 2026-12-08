---
type: evidence
workItem: "issue-566"
---

# T8 — abuse cases and the fail-closed rules

Run at commit `66650a97` with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and
`THE_LOOP_CLI_CONFIG` unset.

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG uv run python -m pytest -v tests/test_checkpoint_security.py
```

## The ten abuse cases

The wording of each case is that of `design.md` § Security design. Every test is in
`tests/test_checkpoint_security.py`. **Each of the ten cases has at least one test;
none is without.**

| # | Abuse case | Test(s) | Result |
|---|---|---|---|
| 1 | A marked comment by a user who is not authorized | `test_abuse_case_1_a_marked_comment_by_an_unauthorized_user_does_not_change_the_owner` (GitHub and Jira), `test_abuse_case_1_a_comment_that_claims_the_loop_wrote_it_is_judged_by_its_author`, `test_abuse_case_1_only_the_author_of_a_comment_counts_not_who_it_names` | PASSED (4 cases) |
| 2 | A repository outside the item | `test_abuse_case_2_a_repository_outside_the_item_is_never_cloned_or_fetched` (the work item's checkout and a pull request's) | PASSED (2 cases) |
| 3 | A branch that does not exist | `test_abuse_case_3_a_branch_that_does_not_exist_is_refused_and_never_created` | PASSED |
| 4 | A ref name with bad characters or a leading `-` | `test_abuse_case_4_a_bad_ref_name_never_reaches_a_git_command` (11 names), `test_abuse_case_4_a_bad_repository_name_is_refused` (6 names) | PASSED (17 cases) |
| 5 | Instruction text in a comment, commit or state file | `test_abuse_case_5_instruction_text_never_reaches_the_resumed_message` | PASSED |
| 6 | A machine-local file of the-loop in the worktree | `test_abuse_case_6_a_machine_local_file_is_not_in_the_checkpoint_commit` | PASSED |
| 7 | `resume` for an item outside this instance's scope | `test_abuse_case_7_an_item_outside_the_scope_is_refused_with_or_without_take_over` (saved and working, each with and without `--take-over`) | PASSED (4 cases) |
| 8 | A harness, model or effort this instance does not allow | `test_abuse_case_8_a_choice_this_instance_does_not_allow_starts_no_session` (harness, model, effort) | PASSED (3 cases) |
| 9 | An MCP caller asks for a take-over | `test_abuse_case_9_an_mcp_caller_cannot_take_an_item_over` (`take_over`, `takeOver`, `take-over`) | PASSED (3 cases) |
| 10 | A `checkpoint` operation over HTTP or MCP leaves no trace | `test_abuse_case_10_every_checkpoint_operation_leaves_an_audit_record` | PASSED |

## The fail-closed rules

| Rule | Test(s) | Result |
|---|---|---|
| Two valid comments: the most recently updated one wins | `test_fail_closed_of_two_valid_comments_the_newer_wins_and_the_other_is_reported`, `test_fail_closed_a_write_edits_the_winning_comment_and_keeps_reporting_the_other` (this file). They assert the duplicate on the lease read. | PASSED |
| Two valid comments: `show` reports both | `test_show_reports_the_lease_and_the_local_state_and_changes_nothing` in `tests/test_checkpoint_integration.py` ("it reports the duplicate ownership comment"), run under T2 | PASSED |
| A write to the lease is lost to another instance: undo what this run started | `test_fail_closed_a_lost_lease_write_undoes_the_sessions_this_run_started`, `test_fail_closed_a_lost_lease_write_leaves_the_running_sessions_paused` | PASSED |
| Ownership unreadable at a check: nothing is delivered | `test_ownership_cannot_be_read_so_nothing_is_delivered` in `tests/test_ownership_guard_integration.py`, run under T2 | PASSED |
| Ownership unreadable in a verb: the verb reports no success | `test_resume_fails_when_the_ownership_comment_cannot_be_read` and `test_save_refuses_and_changes_nothing[unreadable]` in `tests/test_checkpoint_integration.py`, run under T2 | PASSED |
| An instance with no configured name saves and resumes nothing | `test_fail_closed_a_verb_refuses_an_instance_with_no_name` (save, resume) | PASSED (2 cases) |

The rows marked "run under T2" are in [integration.md](integration.md).

```text
collecting ... collected 43 items

tests/test_checkpoint_security.py::test_abuse_case_1_a_marked_comment_by_an_unauthorized_user_does_not_change_the_owner[github-github:octo/repo#15] PASSED [  2%]
[... 41 more lines, each PASSED; the tables above list every test ...]
tests/test_checkpoint_security.py::test_abuse_case_10_every_checkpoint_operation_leaves_an_audit_record PASSED [100%]

============================== 43 passed in 7.44s ==============================
```

Exit code 0: 43 test cases (37 for the ten abuse cases, 6 for the fail-closed rules in this file),
no failure, no skip.

## Tests added by the review rounds

The code review, the critic review and the security review each added a test file.
They hold further negative tests, so they were run as well. They are not part of the
plan's T8 command.

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG uv run python -m pytest -v tests/test_ownership_review_fixes.py tests/test_checkpoint_review_fixes.py tests/test_checkpoint_review_round2.py tests/test_checkpoint_critic_fixes.py tests/test_checkpoint_security_review.py
```

| File | What it holds | Result |
|---|---|---|
| `tests/test_ownership_review_fixes.py` | The ownership lease under pressure, from the first code review: the comment's exact form, who may write it | 53 passed |
| `tests/test_checkpoint_review_fixes.py` | Regression tests for the first code review's findings on `save` and `resume` | 35 passed |
| `tests/test_checkpoint_review_round2.py` | The second code review's findings: a damaged ownership comment is unreadable for every reader, and others | 32 passed |
| `tests/test_checkpoint_critic_fixes.py` | The critic review's findings: an instance acts only while the comment names it | 16 passed |
| `tests/test_checkpoint_security_review.py` | The security review's findings, one group of tests per finding | 27 passed |

```text
============================= 163 passed in 34.14s =============================
```

Exit code 0: 163 test cases, no failure, no skip.
