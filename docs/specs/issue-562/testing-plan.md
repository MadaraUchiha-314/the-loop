---
type: testing-plan
phase: test-planning
workItem: "issue-562"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Testing plan: a pull request's events are posted in its work item's declared room

> Derived from [`bugfix.md`](bugfix.md) and [`design.md`](design.md), before `tasks.md`.
> Authored at `test-planning` and completed at `verification`.
>
> **This file is executable content.** It names commands an agent will run, so review it
> like code.

## The short version

Three rows carry the proof. Unit tests cover the room-owner lookup as a truth table and
the label. Integration scenarios drive the real Slack channel, the real poller and the
real webhook router against the fake Slack client, with a work item in one repository
and a session-linked pull request in another. Security tests are the negative case for
each abuse case S1 to S5.

The regression scenarios are run twice: on the unfixed code, where they must fail, and
on the fix. Everything runs in this repository with `pytest`. No service, network or
credential is needed.

Check that the red run is recorded before the green one, and that the "no declaration"
scenario asserts the same Slack calls as before the fix.

## Test matrix

| # | Type | Applies? | Scope / what it proves | Where it runs |
|---|------|----------|------------------------|---------------|
| T1 | Unit | yes | The room-owner lookup: each answer and each fail-closed path. The label of a message about a pull request | `cd cli && uv run python -m pytest -q tests/test_channels_room_owner.py` |
| T2 | Integration (scenario) | yes | Both ingresses, the posting path, the move, replies, session notes and the Jira mirror, Gherkin-documented | `cd cli && uv run python -m pytest -q tests/test_channels_pr_room_integration.py` |
| T3 | Contract (OpenAPI / GraphQL SDL) | n/a — no endpoint, event type or schema changes | | |
| T4 | End-to-end | n/a — needs a live Slack workspace and two live GitHub repositories; T2 drives the same code with the fake Slack client the other channel tests use | | |
| T5 | UI / visual | n/a — no screen of the-loop's own; the message text is asserted in T2 | | |
| T6 | Snapshot | n/a — the one changed text (the label) is asserted directly in T1 and T2 | | |
| T7 | Performance / load | yes | An instance with no declared room makes no owner lookup | part of T1 |
| T8 | Security / abuse case | yes | One negative test for each abuse case S1 to S5 in `design.md` §Security design. S6 is a documented property with no test | `cd cli && uv run python -m pytest -q tests/test_channels_pr_room_integration.py tests/test_channels_room_owner.py -k "claim or other_work_item or declared_by or unauthorized or names_another or unreadable or proof or collaborator"` |
| T9 | Accessibility | n/a — no user-facing surface of the-loop's own | | |
| T10 | Migration / upgrade | yes | A pull request with a central thread from before the fix moves once, with a pointer. A state file without the new map loads | part of T2 |
| T11 | Manual exploratory | n/a — the behaviour is fully reachable by automated tests | | |
| T12 | Regression (whole suite) | yes | Nothing changes without a declaration (2.1, 2.2, 2.4); lint, format, types and config validation stay green | `make check` |

## Scenarios & requirement trace

| Row | Requirement(s) | Scenario / case |
|-----|----------------|-----------------|
| T1 | 1.1, 1.4, 2.2, 2.3 | truth table: a ref with its own declaration; a pull request proven to deliver a work item; a session binding with no proof; a ledger entry with no proof; a pull request bound to a work item without a room; an unbound pull request; a plain issue |
| T1, T8 | fail closed | unreadable session records, a proof that raises, a proof that answers anything but `True`, no proof at all and an unparsable ref each answer the ref itself |
| T1, T7 | 2.1 | with no declaration on the instance, the bound-records lookup is not called |
| T1 | 4.1, 4.2 | the label names `<owner>/<repo>#<n>` and links to the pull request; a work item's own message has no label |
| T2 | 1.1–1.4, 1.7 | `Scenario: A human comment on a bound pull request is posted in the work item's room (poller)` (red before the fix) |
| T2 | 1.1–1.4, 1.7 | `Scenario: An agent comment on a bound pull request is posted in the work item's room (poller)` (red before the fix) |
| T2 | 1.1–1.4, 1.7 | `Scenario: A human comment on a bound pull request is posted in the work item's room (webhook)` (red before the fix) |
| T2 | 1.1–1.4, 1.7 | `Scenario: An agent comment on a bound pull request is posted in the work item's room (webhook)` (red before the fix) |
| T2 | 2.1 | `Scenario: Without a declared room a pull request's comment goes to the central channel` |
| T2, T8 | 2.3, S1 | `Scenario: A pull request that only claims a work item does not post in its room` |
| T2, T8 | 1.1, S2 | `Scenario: A pull request posts only in the room of the work item it is bound to` |
| T2 | 4.1, 4.2, 2.4 | `Scenario: A pull request's message in the room names and links the pull request` |
| T2, T8 | 3.1–3.3, S3 | `Scenario: A pull request's post leaves the room declared by its work item only` |
| T2 | 3.4 | `Scenario: The full text of a pull request's comment follows in the same room` |
| T2 | 1.6, 3.5 | `Scenario: A pull request follows its work item when the declaration is cleared` |
| T2, T10 | 6.1–6.3 | `Scenario: A pull request with a central thread says once where its conversation went`, including a pointer that fails to post |
| T2 | 5.1, 5.4 | `Scenario: A reply under a pull request's message reaches the pull request's session` |
| T2 | 5.2 | `Scenario: A reply under a pull request's message reaches the work item's session when the pull request has none` |
| T2, T8 | 5.3, S4 | `Scenario: An unauthorized reply under a pull request's message is refused` |
| T2, T8 | 5.4, S5 | `Scenario: A reply that names another pull request is delivered by its thread alone` |
| T2 | 1.5 | `Scenario: A stall note of a pull request's session is posted and closed in the room` |
| T2 | 1.5 | `Scenario: A question from a pull request's session is posted in the room` |
| T2 | 2.5 | `Scenario: A bound pull request's comment is mirrored to the work item's Jira ticket` |
| T12 | 2.1, 2.2, 2.4 | the existing channel, poller, router and inbound suites pass unchanged |
| docs | 7.1 | `docs/capabilities/channels.md` states the rule and has the history row (checked at the `capability-docs` node) |

## Verification environment

- **Repositories:** this repository only.
- **Services / containers:** none. The tests use temporary directories for the portable
  records, the session records and the channel state, and the existing fake Slack
  client and provider test doubles.
- **Fixtures & data:** built in each test. Logins and repository names are invented.
- **Credentials:** none. The fake client is given the placeholder token the other
  channel tests use.
- **Bring-up:** `uv sync` · **Tear-down:** none.
- **Environment variables:** run every command with `THE_LOOP_INSTANCE`,
  `THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset, so this session's own daemon
  settings do not reach the tests.
- **If bring-up fails:** record it under Verification results, leave the dependent
  activities unticked, and escalate.

## Evidence plan

| Row | Evidence | Path under `evidence/` |
|-----|----------|------------------------|
| T2 | the four regression scenarios failing on the unfixed code, then passing on the fix | `red-green.md` |
| T1, T7 | test summary (counts, duration) | `unit.md` |
| T2, T10 | scenario table (`the-loop scenarios`) and run output | `integration.md` |
| T8 | the abuse-case run, one line per case S1 to S5 | `security-tests.md` |
| T12 | `make check` summary | `checks.md` |

No capture holds a secret.

## Verification activities

- [x] T2-red — run the four regression scenarios against the unfixed code and record the failures
- [x] T1 — `cd cli && uv run python -m pytest -q tests/test_channels_room_owner.py`
- [x] T2 — `cd cli && uv run python -m pytest -v tests/test_channels_pr_room_integration.py`
- [x] T8 — run the abuse-case selection and map each case S1 to S5 to its test
- [x] T12 — `make check`

## Verification results

Executed on 2026-12-04. The results below are from the last run, at commit `2d72ee49`, after
the self-review, the critic round and the security review. Every command ran with
`THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset.

| Activity | Command / procedure | Outcome | Evidence |
|----------|--------------------|---------|----------|
| T2-red | `cd cli && uv run python -m pytest -q tests/test_channels_pr_room_integration.py` on the base commit `f6cca12c` plus the test file | failed as expected: 4 failed, 2 passed. Each comment was posted in the central channel | [`evidence/red-green.md`](evidence/red-green.md) |
| T1 (with T7) | `cd cli && uv run python -m pytest -q tests/test_channels_room_owner.py` | 20 passed | [`evidence/unit.md`](evidence/unit.md) |
| T2 (with T10) | `cd cli && uv run python -m pytest -v tests/test_channels_pr_room_integration.py` | 25 passed | [`evidence/integration.md`](evidence/integration.md) |
| T8 | the abuse-case selection of both files; each case S1 to S5 mapped to its test | 13 passed | [`evidence/security-tests.md`](evidence/security-tests.md) |
| T12 | `make check` | exit 0; 8260 passed, 2 skipped; lint, format, types and config validation clean | [`evidence/checks.md`](evidence/checks.md) |

**Changed from the plan:**

- The first run, at commit `ca5d2928`, had 17 unit cases and 24 integration cases. The
  three reviews then changed the code, and every activity was run again.
- **What "bound" means changed after the security review.** The plan's truth table had
  a pull request "bound by the session records" and one "bound by the ledger only".
  Neither is a proof: a routed event writes both for a pull request that only names a
  work item. The lookup now needs the delivery row in the work item's checked-in state.
  The trace above and the tests were changed to match, and the claim-only scenario now
  starts from a pull request that already has the session binding.
- Four cases were added to T2: a pointer that fails to post (6.3), a remembered message
  whose pull request is no longer bound (fail closed), a state file from before the fix
  (T10), and a collaborator on the work item replying under a pull request's message
  (5.3).
- The T8 selection grew by `proof` and `collaborator`.
- Cases written after the code they cover have mutation runs in place of a red run
  ([`evidence/unit.md`](evidence/unit.md)).
- The reply scenarios stub the delivery seam and ask the real session registry which
  session serves the pull request's ref. They do not type into a tmux pane
  ([`evidence/integration.md`](evidence/integration.md)).
- A button press and a shortcut on a labelled message are attributed by the same
  helper as a reply. The helper is unit-tested; the press and shortcut paths have no
  scenario of their own.

**Not executed:** nothing. T4 (end-to-end with a live Slack workspace) stays `n/a`, as
planned.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109).
