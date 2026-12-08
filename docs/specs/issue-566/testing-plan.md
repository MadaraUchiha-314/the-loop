---
type: testing-plan
phase: test-planning
workItem: issue-566
status: approved
approvedBy: ["MadaraUchiha-314"]
overrides: {}
---

# Testing plan: save a work item on one machine and resume it on another

> Derived from the approved [`requirements.md`](requirements.md) and from
> [`design.md`](design.md), before `tasks.md`. Authored at the `test-planning` node and
> completed at the `verification` node.
>
> **This file is executable content.** It names commands an agent will run, so review it
> like code. No credential is needed and none appears here.

## The short version

The move is proved by integration tests that play it between two instance
configurations on one machine. Both share a local bare git repository as the remote and
a fake ticket provider that stores comments with authors and change times. The tests
use real git, so the checkpoint commit, the push and the checkout are the real ones.
tmux and the harness are the fake runner that the dispatcher tests already use.

Three rows carry the weight: T2 (the move, the saved state and the stand-down, on the
CLI, the HTTP API and the MCP tools), T8 (one negative test per abuse case) and T11
(one recorded manual move with the real CLI). T3 holds the API to its authored
contract. No
row needs GitHub, Jira, a real harness or a credential.

**Check first:** the T2 scenario list. Each scenario is one behaviour the author asked
for on the pull request.

## Test matrix

| # | Type | Applies? | Scope / what it proves | Where it runs |
|---|------|----------|------------------------|---------------|
| T1 | Unit | yes | The ownership comment's grammar on both providers. The decision table of `resume`. The checkpoint trailer and the ref-name rules. Selection under `--all` and the usage errors. The closed forms of the resumed message. | `cd cli && uv run python -m pytest -q tests/test_checkpoint_ownership.py tests/test_checkpoint_git.py tests/test_checkpoint_command.py` |
| T2 | Integration (scenario) | yes | `save`, `resume` and `show` end to end between two instances, Gherkin-documented. The guard at daemon start, at event intake and before each paste. The same verbs over the HTTP API and as MCP tools. | `cd cli && uv run python -m pytest -v tests/test_checkpoint_integration.py tests/test_ownership_guard_integration.py tests/test_checkpoint_api_integration.py` |
| T3 | Contract (OpenAPI / GraphQL SDL) | yes | The three `checkpoint` operations are in the authored OpenAPI contract and the served API matches it, as a worker and as a manager. The SDK documents them. | `cd cli && uv run python -m pytest -q tests/test_api_contract_parity.py tests/test_sdk_docs_parity.py` |
| T4 | End-to-end | n/a — an automated run would need two machines, live GitHub and a real harness. T2 drives the same code with real git, and T11 covers the real CLI once by hand. | | |
| T5 | UI / visual | n/a — no screen. The comment's text and the verbs' output are asserted in T1 and T2. | | |
| T6 | Snapshot | n/a — the comment and the resumed message are asserted field by field, which fails more precisely than a snapshot. | | |
| T7 | Performance / load | n/a — the check adds one or two provider reads per event. T2 asserts that number, so a regression to a full read per event fails a test. | | |
| T8 | Security / abuse case | yes | One negative test for each of the ten abuse cases in `design.md` § Security design, and one for each fail-closed rule. | `cd cli && uv run python -m pytest -v tests/test_checkpoint_security.py` |
| T9 | Accessibility | n/a — no user-facing surface of the-loop's own. | | |
| T10 | Migration / upgrade | yes | An item started before this change has no ownership comment: the first check creates it and the item keeps working. An item's local state file without the new section reads as "owner unknown" and is checked, not refused. | `cd cli && uv run python -m pytest -v tests/test_ownership_guard_integration.py -k "no_comment or old_state"` |
| T11 | Manual exploratory | yes | One move with the real `the-loop` CLI between two configurations on this machine, against a scratch git remote: `save`, `show`, `resume`, then the first instance's stand-down. | Procedure under Verification environment |
| T12 | Repository gate | yes | Lint, types, the whole test suite, and the parity tests for the new command page, strings, event types and state portability. | `make check` |

## Scenarios & requirement trace

| Row | Requirement(s) | Scenario / case |
|-----|----------------|-----------------|
| T1 | R4.2, R4.3, R4.6, R4.8 | The comment round-trips through the GitHub and the Jira rendering; a marked comment that does not parse is unreadable; no forbidden field can be rendered |
| T1 | R6.1–R6.4, R7.1, R8.3 | Decision table: each owner and state, with and without `--take-over` |
| T1 | R3.2–R3.4 | The trailer is written and recognised; a commit with the same wording and no trailer is not a checkpoint commit |
| T1 | R1.2–R1.7 | `--all` selection for `save` and `resume`; a ref with `--all`, and neither, are usage errors; one failing item does not stop the rest |
| T2 | R2, R3, R6.5, R6.10, R6.15 | `Scenario: save then resume on a machine that has never seen the item` |
| T2 | R2.9–R2.11 | `Scenario: save is repeated after a rejected push` |
| T2 | R2.3 | `Scenario: the harness writes after the turn wait ran out, and save reports the checkout` |
| T2 | R6.8, R6.9, R6.11, R5.5 | `Scenario: resume on the same machine continues the conversations` |
| T2 | R6.2, R6.14 | `Scenario: resume refuses an item another instance is working` |
| T2 | R6.6, R6.7 | `Scenario: resume starts one session per open pull request that has its own` |
| T2 | R6.13 | `Scenario: resume fails at one checkout and no session receives a prompt` |
| T2 | R6.16 | `Scenario: resume refuses a local checkout with work the remote lacks` |
| T2 | R6.4 | `Scenario: resume with no ownership comment and no local checkout starts from the ticket` |
| T2 | R7.1–R7.7, review comment on R7 | `Scenario: take-over, then the old machine starts its daemon and stands down` |
| T2 | R7.3, R7.4 | `Scenario: the old machine stays up and stands down at its next event` |
| T2 | R5.1–R5.7 | `Scenario: a saved item drops events and survives a daemon restart` |
| T2 | R7.8 | `Scenario: ownership cannot be read, so nothing is delivered` |
| T2 | R4.1, R4.4, R4.5 | `Scenario: the first session start creates the ownership comment and later changes edit it in place` |
| T2 | R4.7 | `Scenario: a second ownership comment by an authorized user is seen at the next event` |
| T2 | R8 | `Scenario: show reports the lease and the local state and changes nothing` |
| T2 | Non-functional | `Scenario: an existing session verb refuses a saved item and is unchanged for any other item` |
| T2 | R10.1, R10.4, R10.5, R10.8 | `Scenario: save and resume over the HTTP API give the result of the CLI verbs` |
| T2 | R10.2, R10.3 | `Scenario: the MCP tools save, show and resume, and refuse a take-over` |
| T2 | R10.7 | `Scenario: the CLI verb runs through a running service and in-process without one` |
| T3 | R10.6, R10.9 | The contract parity test and the SDK parity test |
| T8 | Abuse cases 1–10 | One test per case, named after it |
| T8 | Fail closed | Two valid comments: the newer wins and `show` reports both. A lost lease write undoes the sessions this run started |
| T10 | R4.1 | The two migration cases in the matrix |
| T11 | R1, R2, R6, R8, R9.1 | The manual move |
| T12 | R9, Non-functional | The parity tests and the whole suite |

## Verification environment

- **Repositories:** this repository only.
- **Services / containers:** none. Each integration test creates a local bare git
  repository in a temporary directory and points the workspace's clone URL at it, as the
  existing workspace tests do. tmux and the harness are the fake runner of the
  dispatcher tests. The ticket provider is an in-memory fake that keeps, per comment,
  its id, author, body and change time.
- **Two instances:** each test builds two CLI configurations with different instance
  names and separate state roots. They share the bare repository and the fake provider.
- **Fixtures & data:** built in each test. Repository names and logins are invented.
- **Credentials:** none.
- **Bring-up:** `cd cli && uv sync` · **Tear-down:** none.
- **Environment variables:** run every command with `THE_LOOP_INSTANCE`,
  `THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset, so this session's own daemon
  settings do not reach the tests.
- **T11 procedure.** In a temporary directory, create a bare repository and two
  configuration files with instance names `alpha` and `beta` and separate state roots.
  Use the ticket fake's file-backed mode, so that no comment reaches GitHub. Then run,
  recording each command and its output: start an item on `alpha`; change a tracked
  file and add an untracked one in its checkout; `checkpoint save` on `alpha`;
  `checkpoint show` on both; `checkpoint resume` on `beta`; compare the two checkouts
  with `git status` and `git log -1`; start the daemon's start-up check on `alpha` and
  read `sessions list` there.
- **If bring-up fails:** record it under Verification results, leave the dependent
  activities unticked, and escalate. Do not pass the gate on an environment that never
  came up.

## Evidence plan

| Row | Evidence | Path under `evidence/` |
|-----|----------|------------------------|
| T1 | Test summary: counts and duration | `unit.md` |
| T3 | The run output of the two parity tests | `contract.md` |
| T2, T10 | The scenario table from `the-loop scenarios --format markdown`, and the run output | `integration.md` |
| T8 | A table of abuse case → test → result, and the run output | `security-tests.md` |
| T11 | Each command of the manual move with its output; paths under the temporary directory shortened to `<tmp>` | `manual-move.md` |
| T12 | The final lines of `make check` | `verification.md` |

Nothing captured holds a credential. Before committing, replace the home directory and
any host name in the output with a placeholder.

## Verification activities

- [x] T1 — the unit selection in the matrix
- [x] T2 — the integration selection in the matrix
- [x] T3 — the contract selection in the matrix
- [x] T8 — `cd cli && uv run python -m pytest -v tests/test_checkpoint_security.py`,
      each abuse case 1 to 10 mapped to its test
- [x] T10 — the migration selection in the matrix
- [x] T11 — the manual move, recorded
- [x] T12 — `make check`

## Verification results

Executed at commit `66650a97`. Every command ran with `THE_LOOP_INSTANCE`,
`THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset (`env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG` before `uv run` or `make`).

| Activity | Command / procedure | Outcome | Evidence |
|----------|--------------------|---------|----------|
| T1 | `cd cli && uv run python -m pytest -q tests/test_checkpoint_ownership.py tests/test_checkpoint_git.py tests/test_checkpoint_command.py` | Passed: 349 passed, 0 failed, 0 skipped, in 6.59s | [unit.md](evidence/unit.md) |
| T2 | `cd cli && uv run python -m pytest -v tests/test_checkpoint_integration.py tests/test_ownership_guard_integration.py tests/test_checkpoint_api_integration.py` | Passed: 45 passed, 0 failed (41 scenarios). All 20 planned scenario titles have a test. The scenario table was built from the docstrings, because `the-loop scenarios` gave a wrong Requirement column for two of the files | [integration.md](evidence/integration.md) |
| T3 | `cd cli && uv run python -m pytest -q tests/test_api_contract_parity.py tests/test_sdk_docs_parity.py` | Passed: 12 passed, 0 failed | [contract.md](evidence/contract.md) |
| T8 | `cd cli && uv run python -m pytest -v tests/test_checkpoint_security.py` | Passed: 43 passed, 0 failed. Each abuse case 1 to 10 has at least one test, and each fail-closed rule has one. The five test files added by the review rounds, run as an extra: 163 passed, 0 failed | [security-tests.md](evidence/security-tests.md) |
| T10 | `cd cli && uv run python -m pytest -v tests/test_ownership_guard_integration.py -k "no_comment or old_state"` | Passed: 2 passed, 11 deselected | [integration.md](evidence/integration.md) |
| T11 | The T11 procedure, run by a driver script that calls `the_loop.cli.main` once per command for `alpha` and `beta`: real CLI path and real git, fake ticket (file-backed), fake tmux and harness. A second item with `resume --take-over` was added | Done: the driver exited 0 and every command gave the expected exit code. Both checkouts hold the same checkpoint commit and files. After `save` on `alpha` and `resume` on `beta`, `alpha`'s start-up check stands down and `sessions list` there shows `owned by beta`; the same after the take-over. A first run at `5d48a110` found two defects, fixed in `9d3c6042`; the move was run again at `66650a97`, after the review rounds, with the same result | [manual-move.md](evidence/manual-move.md) |
| T12 | `make check` | Passed: ruff, markdownlint (2117 files), ruff format, pyright and config validation clean; pytest 8941 passed, 2 skipped, 0 failed, in 368.95s | [verification.md](evidence/verification.md) |

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.

### 2026-12-07 — approved

**@MadaraUchiha-314** wrote:

approved with comments
