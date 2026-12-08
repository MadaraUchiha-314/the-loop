---
type: evidence
workItem: "issue-566"
---

# T2 and T10 — integration: the move, the guard and the service surfaces

Run at commit `66650a97` with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and
`THE_LOOP_CLI_CONFIG` unset. Every scenario builds two instances on one machine that
share a local bare git repository and a fake ticket provider. git is real; tmux and
the harness are the fake runner of the dispatcher tests.

## T2 — the scenarios

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG uv run python -m pytest -v tests/test_checkpoint_integration.py tests/test_ownership_guard_integration.py tests/test_checkpoint_api_integration.py
```

One row per test function, in file order. The scenario is the title in the test's
Gherkin docstring and the requirement is that docstring's `Requirement:` line. A row
with "(n cases)" is a parametrized test, and every case passed.

| Scenario | Requirement | Result |
|---|---|---|
| show reports the lease and the local state and changes nothing | R8.1, R8.2, R8.3, R8.4, R8.5, R3.8, and the fail-closed rule for two valid ownership comments. | PASSED |
| show on another instance says whether resume needs a take-over | R8.2, R8.3, R8.4 | PASSED |
| show reports a lease it cannot read and still reports the local state | R4.9, R8.2, R8.3 | PASSED |
| the item's local checkouts come from this instance's session records | R2.4, R8.2 | PASSED |
| an existing session verb refuses a saved item and is unchanged for any other item | R5.4, R5.5, Non-functional (existing verbs keep their meaning) | PASSED |
| save then resume on a machine that has never seen the item | R2.1, R2.2, R2.4, R2.6, R2.8, R2.14, R3.1-R3.3, R3.5-R3.7, R6.3, R6.5, R6.10, R6.11, R6.12, R6.15. | PASSED |
| save is repeated after a rejected push | R2.7, R2.9, R2.10, R2.11, R4.9 (fail closed: an item with a checkout that could not be saved is not reported as saved). | PASSED |
| save names a checkout that is not on a branch | R2.9. | PASSED |
| save refuses an item it may not save, and changes nothing | R2.12, R2.13, R4.9, and the lead's rule for an unnamed instance. | PASSED (4 cases) |
| the harness writes after the turn wait ran out, and save reports the checkout | R2.3, R2.10, R2.11. | PASSED |
| save reads a running turn from the event log | R2.3 (design § save: nothing queries the harness). | PASSED |
| resume on the same machine continues the conversations | R6.8, R6.9, R6.11, R6.12, R5.5. | PASSED |
| a conversation that cannot be resumed is replaced by a new one | R6.10. | PASSED |
| resume refuses an item another instance is working | R6.2, R6.14. | PASSED |
| a take-over proceeds from what is pushed and says what cannot be recovered | R7.1, R7.2, and the observability rule for a take-over. | PASSED |
| resume starts one session per open pull request that has its own | R6.6, R6.7. | PASSED |
| resume fails at one checkout and no session receives a prompt | R6.13, abuse case 3. | PASSED |
| resume fails at one session and closes the ones it started | R6.13. | PASSED |
| resume refuses a local checkout with work the remote lacks | R6.16. | PASSED (2 cases) |
| resume with no ownership comment and no local checkout starts from the ticket | R6.4. | PASSED |
| resume from the ticket parks at the item's first human gate | R6.4. | PASSED |
| resume with no ownership comment uses this instance's checkouts | R6.4, R6.9. | PASSED |
| resume fails when ownership cannot be read | R4.9. | PASSED |
| the old machine stays up and stands down at its next event | R7.3 R7.4 R7.5 R7.6 R7.7 | PASSED |
| ownership cannot be read, so nothing is delivered | R7.8 | PASSED |
| a second ownership comment by an authorized user is seen at the next event | R4.7 | PASSED |
| a saved item drops events and survives a daemon restart | R5.1 R5.2 R5.3 R5.5 R5.6 R5.7 | PASSED |
| a saved item that another instance resumed reads as stood down after a restart | R5.1 R7.4 R7.5 R7.6 | PASSED |
| the first session start creates the ownership comment and later changes edit it in place | R4.1 R4.4 R4.5 | PASSED |
| a normal event reads the known comment and what changed since | docs/specs/issue-566/testing-plan.md (T7), requirements.md#R5.1 | PASSED |
| a start for an item another instance works starts nothing here | R7.3 R7.4 | PASSED |
| the watcher's nudge is not typed into an item another instance took | R7.3 R7.4 | PASSED |
| take-over, then the old machine starts its daemon and stands down | R7.1 R7.3 R7.4 R7.5 R7.6 R7.7 (and the review comment on Requirement 7) | PASSED |
| the service's start check reads the instance's own registry and never raises | R7.3 | PASSED |
| an item with a session and no ownership comment gets one at its first check | R4.1 (testing-plan T10) | PASSED |
| a local state file without the ownership section reads as unknown and is checked | R4.1 R7.3 (testing-plan T10) | PASSED |
| save and resume over the HTTP API give the result of the CLI verbs | R10.1, R10.4, R10.5, R10.6. | PASSED |
| one failing item under `all` does not stop the rest | R10.1, R10.5; R1.6, R1.7. | PASSED |
| on a manager, each operation takes the instance to act on | R10.8. | PASSED |
| the MCP tools save, show and resume, and refuse a take-over | R10.2, R10.3, R10.4, R10.5; abuse case 9. | PASSED |
| the CLI verb runs through a running service and in-process without one | R10.7. | PASSED |

```text
======================== 45 passed, 1 warning in 15.27s ========================
```

Exit code 0: 41 scenarios, 45 test cases, no failure, no skip. The one warning is a
pydantic `UnsupportedFieldAttributeWarning` raised in
`test_a_manager_sends_the_operation_to_the_instance_it_is_for`. The scenario "a saved
item that another instance resumed reads as stood down after a restart" is new in
`9d3c6042`; it came from the first manual move ([manual-move.md](manual-move.md)).

### Cross-check against the plan

The plan's "Scenarios & requirement trace" table lists 20 scenario titles for T2. Each
was searched for, as an exact string, among the `Scenario:` titles of the docstrings.
**All 20 were found; none is missing.** The other 21 scenarios in the table above are
additions to the plan's list.

| Planned scenario | Found in |
|---|---|
| save then resume on a machine that has never seen the item | `test_checkpoint_integration.py` |
| save is repeated after a rejected push | `test_checkpoint_integration.py` |
| the harness writes after the turn wait ran out, and save reports the checkout | `test_checkpoint_integration.py` |
| resume on the same machine continues the conversations | `test_checkpoint_integration.py` |
| resume refuses an item another instance is working | `test_checkpoint_integration.py` |
| resume starts one session per open pull request that has its own | `test_checkpoint_integration.py` |
| resume fails at one checkout and no session receives a prompt | `test_checkpoint_integration.py` |
| resume refuses a local checkout with work the remote lacks | `test_checkpoint_integration.py` |
| resume with no ownership comment and no local checkout starts from the ticket | `test_checkpoint_integration.py` |
| take-over, then the old machine starts its daemon and stands down | `test_ownership_guard_integration.py` |
| the old machine stays up and stands down at its next event | `test_ownership_guard_integration.py` |
| a saved item drops events and survives a daemon restart | `test_ownership_guard_integration.py` |
| ownership cannot be read, so nothing is delivered | `test_ownership_guard_integration.py` |
| the first session start creates the ownership comment and later changes edit it in place | `test_ownership_guard_integration.py` |
| a second ownership comment by an authorized user is seen at the next event | `test_ownership_guard_integration.py` |
| show reports the lease and the local state and changes nothing | `test_checkpoint_integration.py` |
| an existing session verb refuses a saved item and is unchanged for any other item | `test_checkpoint_integration.py` |
| save and resume over the HTTP API give the result of the CLI verbs | `test_checkpoint_api_integration.py` |
| the MCP tools save, show and resume, and refuse a take-over | `test_checkpoint_api_integration.py` |
| the CLI verb runs through a running service and in-process without one | `test_checkpoint_api_integration.py` |

### Changed from the plan: where the table comes from

The evidence plan names `the-loop scenarios --format markdown` as the source of the
table. The command was tried at commit `5d48a110` and its output was not used, for two
reasons. It was not tried again at `66650a97`.

1. Run as the plan implies, the command goes to the control-plane service that already
   runs on this machine, and that service resolves `--root .` in its own working
   directory. It found no scenario and exited 0:

   ```sh
   cd cli && uv run the-loop scenarios --root . --glob "tests/test_checkpoint_integration.py" --glob "tests/test_ownership_guard_integration.py" --glob "tests/test_checkpoint_api_integration.py" --format markdown
   ```

   ```text
   no scenarios found under <the service's own working directory> for globs ['tests/test_checkpoint_integration.py', 'tests/test_ownership_guard_integration.py', 'tests/test_checkpoint_api_integration.py']
   | # | Feature | Scenario | Requirement | Location |
   |---|---|---|---|---|
   ```

2. Run in-process (`THE_LOOP_SERVICE_LOCAL=1`, the suite's seam) it listed the 40
   scenarios of that commit with the right titles, but its Requirement column is wrong for
   `test_checkpoint_integration.py` and `test_checkpoint_api_integration.py`. In those
   files the `Requirement:` line follows the steps, and the command gives each
   scenario the line of the scenario before it, cut at the first line break. Three
   rows of its output, as an example:

   ```text
   | 1 | ... | show reports the lease and the local state and changes nothing | docs/specs/issue-566/requirements.md | tests/test_checkpoint_integration.py:70 |
   | 6 | ... | save then resume on a machine that has never seen the item | R5.4, R5.5, Non-functional (existing verbs keep their meaning) | tests/test_checkpoint_integration.py:469 |
   | 7 | ... | save is repeated after a rejected push | R2.1, R2.2, R2.4, R2.6, R2.8, R2.14, R3.1-R3.3, R3.5-R3.7, R6.3, | tests/test_checkpoint_integration.py:582 |
   ```

   Row 6 carries the requirement of the scenario before it and row 7 carries row 6's.
   Its rows for `test_ownership_guard_integration.py`, where the `Requirement:` line
   comes before the scenario, are right and agree with the table above.

The table above was therefore built from the docstrings directly, and each result was
taken from the `-v` output of the run.

## T10 — migration: an item started before this change

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG uv run python -m pytest -v tests/test_ownership_guard_integration.py -k "no_comment or old_state"
```

The plan's `-k` expression selected the two migration tests.

| Scenario | Requirement | Result |
|---|---|---|
| an item with a session and no ownership comment gets one at its first check | R4.1 (testing-plan T10) | PASSED |
| a local state file without the ownership section reads as unknown and is checked | R4.1 R7.3 (testing-plan T10) | PASSED |

```text
collecting ... collected 13 items / 11 deselected / 2 selected

tests/test_ownership_guard_integration.py::test_migration_no_comment_an_item_with_a_session_gets_one_at_its_first_check PASSED [ 50%]
tests/test_ownership_guard_integration.py::test_migration_old_state_a_file_without_the_ownership_section_is_checked_not_refused PASSED [100%]

======================= 2 passed, 11 deselected in 0.36s =======================
```

Exit code 0.
