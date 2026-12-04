---
type: testing-plan
phase: test-planning
workItem: "issue-560"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Testing plan: a collaborator grant reaches every pull request bound to its work item

> Derived from [`bugfix.md`](bugfix.md) and [`design.md`](design.md), before `tasks.md`.
> Authored at `test-planning` and completed at `verification`.
>
> **This file is executable content.** It names commands an agent will run, so review it
> like code.

## The short version

Three rows carry the proof. Unit tests cover the grant-scope check as a truth table.
Integration scenarios drive a real roster, session registry and work-item state through
the poller, the webhook router and the spawn seam. Security tests are the negative case
for each abuse case S1 to S7.

The regression scenario is run twice: once on the unfixed code, where it must fail, and
once on the fix. Everything runs in this repository with `pytest`; no service, network
or credential is needed.

Check that every abuse case in `design.md` has a row in the trace below, and that the
red run is recorded before the green one.

## Test matrix

| # | Type | Applies? | Scope / what it proves | Where it runs |
|---|------|----------|------------------------|---------------|
| T1 | Unit | yes | The grant-scope check: each accept path and each fail-closed path. The event catalogue lists `poll.comment_dropped` | `cd cli && uv run python -m pytest -q tests/test_collaborators.py` |
| T2 | Integration (scenario) | yes | Poll and webhook ingress with a real roster, registry and state file, Gherkin-documented | `cd cli && uv run python -m pytest -q tests/test_collaborator_scope_integration.py` |
| T3 | Contract (OpenAPI / GraphQL SDL) | n/a — the control-plane contract does not change; the new event type is covered by T1 | | |
| T4 | End-to-end | n/a — needs two live GitHub repositories and a second account; T2 drives the same code paths with the providers' test doubles | | |
| T5 | UI / visual | n/a — no user-facing surface | | |
| T6 | Snapshot | n/a — no serialized output changes except one event, asserted field by field in T8 | | |
| T7 | Performance / load | n/a — the new lookup reads one local file, and only after the allow-list and the event's own rosters said no | | |
| T8 | Security / abuse case | yes | One negative test for each abuse case S1 to S7 in `design.md` §Security design | `cd cli && uv run python -m pytest -q tests/test_collaborator_scope_integration.py tests/test_collaborators.py -k "abuse or refus or claim or spawn or dropped"` |
| T9 | Accessibility | n/a — no user-facing surface | | |
| T10 | Migration / upgrade | yes | A state row with `linkedBy: event` grants nothing; a row written before this change with `linkedBy: session` grants without re-linking | part of T1 |
| T11 | Manual exploratory | n/a — the behaviour is fully reachable by automated tests | | |
| T12 | Regression (whole suite) | yes | Nothing an authorized user can do changes (3.4); lint, format, types and config validation stay green | `make check` |

## Scenarios & requirement trace

| Row | Requirement(s) | Scenario / case |
|-----|----------------|-----------------|
| T1 | 1.1, 2.3, 2.4, 3.4 | truth table: allow-listed; on the pull request's own roster; on the proven work item's roster; no login; unparsable ref; no live work item; unreadable registry; unreadable state; issue event unchanged |
| T1, T10 | 2.1, 2.2 | a `linkedBy: event` row, a self row and a missing row each grant nothing; a `linkedBy: session` row grants |
| T1 | 4.1 | the event-type catalogue and its description include `poll.comment_dropped` |
| T2 | 1.1, 1.5 | `Scenario: a collaborator's comment on a cross-repository pull request is forwarded` (red before the fix) |
| T2 | 1.2 | `Scenario: a collaborator's review and inline review comment on a bound pull request are forwarded` |
| T2 | 1.3 | `Scenario: a collaborator's webhook comment on a bound cross-repository pull request is routed` |
| T2 | 1.4 | `Scenario: a revoked collaborator is refused on a bound pull request` |
| T2, T8 | 2.1, 2.2, S1, S5 | `Scenario: a pull request that only claims a work item does not carry its grant`, with a registry binding already written by a routed CI event |
| T2, T8 | 2.3, S2 | `Scenario: a grant does not reach another work item's pull request`; `Scenario: a collaborator's comment reaches only the work item that granted it` |
| T2, T8 | 3.1, 3.3, S3 | `Scenario: a collaborator's comment on a bound pull request never starts a session` |
| T8 | 3.2, S4 | a collaborator's `the-loop start` on a bound pull request is rejected and not forwarded |
| T2, T8 | 4.1–4.4, S6, S7 | `Scenario: a refused comment leaves exactly one event`: fixed field set, no body, one event over two poll cycles, none for the-loop's own comment, also on a Jira item |
| T12 | 3.4 | the existing collaborator, poller, router and dispatcher suites pass unchanged, except tests that asserted the claim-only behaviour, which are updated and listed in the results |

## Verification environment

- **Repositories:** this repository only.
- **Services / containers:** none. The tests use temporary directories for the roster,
  the session registry and the work-item state, and the existing test doubles for
  GitHub and tmux.
- **Fixtures & data:** built in each test.
- **Credentials:** none.
- **Bring-up:** `uv sync` · **Tear-down:** none.
- **If bring-up fails:** record it under Verification results, leave the dependent
  activities unticked, and escalate.

## Evidence plan

| Row | Evidence | Path under `evidence/` |
|-----|----------|------------------------|
| T2 | the regression scenario failing on the unfixed code, then passing on the fix | `red-green.md` |
| T1, T10 | test summary (counts, duration) | `unit.md` |
| T2 | scenario table (`the-loop scenarios`) and run output | `integration.md` |
| T8 | the abuse-case run, one line per case S1 to S7 | `security-tests.md` |
| T12 | `make check` summary | `checks.md` |

No capture holds a secret. The fixtures use invented logins and repository names.

## Verification activities

- [x] T2-red — run the regression scenario against the unfixed code and record the failure
- [x] T1 — `cd cli && uv run python -m pytest -q tests/test_collaborators.py`
- [x] T2 — `cd cli && uv run python -m pytest -q tests/test_collaborator_scope_integration.py`
- [x] T8 — run the abuse-case selection and map each case S1 to S7 to its test
- [x] T10 — run the `linkedBy` cases of T1
- [x] T12 — `make check`

## Verification results

Executed on 2026-12-04 at commit `bf546e2`. Every command ran with `THE_LOOP_INSTANCE`,
`THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset; [`evidence/checks.md`](evidence/checks.md)
says why.

| Activity | Command / procedure | Outcome | Evidence |
|----------|--------------------|---------|----------|
| T2-red | `cd cli && uv run python -m pytest -q tests/test_collaborator_scope_integration.py` on commit `035b48f` plus the test | failed as expected: the comment was not handed on | [`evidence/red-green.md`](evidence/red-green.md) |
| T1 | `cd cli && uv run python -m pytest -q tests/test_collaborators.py` | 86 passed | [`evidence/unit.md`](evidence/unit.md) |
| T2 | `cd cli && uv run python -m pytest -v tests/test_collaborator_scope_integration.py` | 13 passed (11 scenarios) | [`evidence/integration.md`](evidence/integration.md) |
| T8 | the abuse-case selection of both files; each case S1 to S7 mapped to its test | 22 passed | [`evidence/security-tests.md`](evidence/security-tests.md) |
| T10 | the `linkedBy` cases of `tests/test_collaborators.py` | passed | [`evidence/unit.md`](evidence/unit.md) |
| T12 | `make check` | exit 0; 8215 passed, 2 skipped; lint, format, types and config validation clean | [`evidence/checks.md`](evidence/checks.md) |

**Changed from the plan:**

- One scenario was added after the critic round: `a collaborator's comment reaches only
  the work item that granted it`. It had its own red run.
- The unit tests of T1 were written after the code they cover. Two mutation runs stand
  in for their red run ([`evidence/unit.md`](evidence/unit.md)).
- T12 expected existing tests that asserted the claim-only behaviour. There were none,
  so none was changed.

**Not executed:** nothing. T4 (end-to-end with two live repositories) stays `n/a`, as
planned.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109).
