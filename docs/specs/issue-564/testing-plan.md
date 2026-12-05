---
type: testing-plan
phase: test-planning
workItem: "issue-564"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Testing plan: a respawn re-prepares a missing checkout instead of stalling at the trust prompt

> Derived from [`bugfix.md`](bugfix.md) and [`design.md`](design.md), before `tasks.md`.
> Authored at `test-planning` and completed at `verification`.
>
> **This file is executable content.** It names commands an agent will run, so review it
> like code.

## The short version

Three rows carry the proof. Unit tests cover the two guards: the tmux runner and the
trust step refuse a directory that does not exist. Integration scenarios drive the real
dispatcher respawn path with a fake tmux, a real `Workspace` over a local bare git
repository, and real temporary directories. They reproduce the reported order and each
failure reason. Security tests cover abuse cases A1 to A3.

The reported scenario is run twice: on the unfixed code, where it must fail, and on the
fix. Everything runs in this repository with `pytest`. No service, network or credential
is needed.

Check that the red run is recorded before the green one, and that the "checkout exists"
scenario asserts the same spawn as before the fix.

## Test matrix

| # | Type | Applies? | Scope / what it proves | Where it runs |
|---|------|----------|------------------------|---------------|
| T1 | Unit | yes | The tmux runner refuses a missing directory for a fresh spawn and a resume, and runs no tmux command. The trust step emits `workspace.trust_failed` and writes nothing for a missing directory | `cd cli && uv run python -m pytest -q tests/test_tmux_runner.py tests/test_respawn_checkout.py -k "missing"` |
| T2 | Integration (scenario) | yes | The respawn path end to end, Gherkin-documented: the reported order, each failure reason, the pull-request endpoint, the unchanged path | `cd cli && uv run python -m pytest -v tests/test_respawn_checkout_integration.py` |
| T3 | Contract (OpenAPI / GraphQL SDL) | n/a — no endpoint or schema changes; the new event type is described in `strings/en.json` and checked by the existing event-type catalogue test | | |
| T4 | End-to-end | n/a — needs a live daemon, tmux and the `claude` CLI with a real trust prompt; T2 drives the same code with a fake tmux and a real git workspace | | |
| T5 | UI / visual | n/a — no screen of the-loop's own; the comment text is asserted in T2 | | |
| T6 | Snapshot | n/a — the one new text (the comment) is asserted directly in T2 | | |
| T7 | Performance / load | n/a — one directory check per respawn; a respawn already runs tmux and git commands | | |
| T8 | Security / abuse case | yes | A1: a failure is not retried and posts one comment per event. A2: a payload naming another repository does not change the cloned repository. A3: trust is not written for a missing directory | `cd cli && uv run python -m pytest -q tests/test_respawn_checkout_integration.py tests/test_respawn_checkout.py -k "abuse or retry or other_repository or trust"` |
| T9 | Accessibility | n/a — no user-facing surface of the-loop's own | | |
| T10 | Migration / upgrade | n/a — no stored format changes; old session records are read as before | | |
| T11 | Manual exploratory | n/a — the behaviour is fully reachable by automated tests | | |
| T12 | Regression (whole suite) | yes | Existing respawn, resume, spawn and trust behaviour is unchanged where the directory exists; lint, format, types and config validation stay green | `make check` |

## Scenarios & requirement trace

| Row | Requirement(s) | Scenario / case |
|-----|----------------|-----------------|
| T1 | 4.1, 4.2 | tmux spawn and resume into a missing directory fail with its name and run nothing |
| T1, T8 | 3.1, 3.2 | the trust step on a missing directory: no adapter call, `workspace.trust_failed`, no `workspace.trusted` |
| T2 | 1.1, 1.4, 5.1 | `Scenario: A respawn after cleanup prepares the checkout again before the harness starts` (red before the fix) |
| T2 | 1.2, 1.3 | `Scenario: A pull request event in the session's own repository checks out its head branch` |
| T2, T8 | 1.2, A2 | `Scenario: A payload naming another repository does not change the checkout` |
| T2 | 1.5 | `Scenario: A prepared directory that differs from the record is used and recorded` |
| T2 | 1.6 | `Scenario: A respawn whose checkout exists runs exactly as before` |
| T2 | 2.1–2.4, 5.2 | `Scenario: Without a workspace root a respawn with no checkout fails visibly` |
| T2 | 2.1–2.4, 5.2 | `Scenario: A workspace failure fails the respawn visibly` |
| T2 | 2.1–2.4, 5.2 | `Scenario: A session whose repository cannot be named fails visibly` |
| T2, T8 | 2.4, A1 | `Scenario: A failed respawn is not retried and each event posts one comment` |
| T2 | 2.5 | `Scenario: A pull request's own session that cannot respawn tells the work item's session` |
| T12 | 1.6 | the existing respawn, resume and trust suites pass |
| docs | — | `docs/capabilities/` pages on sessions/workspace state the rule and have the history row (checked at the `capability-docs` node) |

## Verification environment

- **Repositories:** this repository only.
- **Services / containers:** none. The integration tests create a local bare git
  repository in a temporary directory and point the workspace's clone URL at it, as the
  existing workspace tests do. tmux is the fake runner the dispatcher tests use.
- **Fixtures & data:** built in each test. Repository names and logins are invented.
- **Credentials:** none.
- **Bring-up:** `uv sync` · **Tear-down:** none.
- **Environment variables:** run every command with `THE_LOOP_INSTANCE`,
  `THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset, so this session's own daemon
  settings do not reach the tests.
- **If bring-up fails:** record it under Verification results, leave the dependent
  activities unticked, and escalate.

## Evidence plan

| Row | Evidence | Path under `evidence/` |
|-----|----------|------------------------|
| T2 | the reported scenario failing on the unfixed code, then passing on the fix | `red-green.md` |
| T1 | test summary | `unit.md` |
| T2 | scenario list and run output | `integration.md` |
| T8 | the abuse-case run, one line per case A1 to A3 | `security-tests.md` |
| T12 | `make check` summary | `checks.md` |

No capture holds a secret. Temporary paths are shortened.

## Verification activities

- [ ] T2-red — run the reported scenario against the unfixed code and record the failure
- [ ] T1 — the unit selection
- [ ] T2 — `cd cli && uv run python -m pytest -v tests/test_respawn_checkout_integration.py`
- [ ] T8 — the abuse-case selection, each case A1 to A3 mapped to its test
- [ ] T12 — `make check`

## Verification results

_Filled at the `verification` node._

## Review comments

None yet.
