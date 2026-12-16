---
type: testing-plan
phase: test-planning
workItem: "issue-576"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Testing plan: one repository, three names, on GitHub Enterprise

> Derived from [`bugfix.md`](bugfix.md) and [`design.md`](design.md). This file names
> commands an agent will run: review it like code. No credential is needed.

## The short version

Three rows carry the proof. Unit tests (T1) cover the repository resolver and the
folder lookup. Integration scenarios (T2) run the real `graph` verbs and gates against
a temporary spec folder with a GitHub Enterprise host configured, one per row of the
bugfix's Summary table and one per smaller defect. Abuse-case tests (T8) prove that a
foreign host, a bad segment and a too-long name are refused and write nothing.

Each new test is shown failing on the unfixed code first. The existing github.com
multi-repository tests run unchanged (T12) and prove nothing moved there.

No live GitHub Enterprise server is used: the defect is in how names become folders,
and a stub GitHub client is enough. Check the T2 scenario list against the bugfix's
table first.

## Test matrix

| # | Type | Applies? | Scope / what it proves | Where it runs |
|---|------|----------|------------------------|---------------|
| T1 | Unit | yes | The repository resolver (both spellings, case, github.com) and the folder lookup (each candidate row, with state in the first, a later one, several, none) | `cd cli && uv run python -m pytest -v tests/test_repo_names.py` |
| T2 | Integration (scenario) | yes | The `graph` verbs, `pr-spec-current`, `await-inner-loops` and the review scope on an enterprise host, Gherkin-documented | `cd cli && uv run python -m pytest -v tests/test_graph_ghe_multirepo_integration.py` |
| T3 | Contract (OpenAPI / GraphQL SDL) | n/a — no endpoint, field or event changes; `prRepo` keeps its type and only accepts one more spelling | | |
| T4 | End-to-end | n/a — needs a live GitHub Enterprise server, which this project has none of; T2 runs the same verbs with a stub client | | |
| T5 | UI / visual | n/a — no screen | | |
| T6 | Snapshot | n/a — the changed messages are asserted in T2 | | |
| T7 | Performance / load | n/a — a string split and at most three directory checks per call | | |
| T8 | Security / abuse case | yes | Abuse cases A1 to A5 of the bugfix: each is refused or holds the gate, and no folder is created | `cd cli && uv run python -m pytest -v tests/test_repo_names.py tests/test_graph_ghe_multirepo_integration.py -k "abuse"` |
| T9 | Accessibility | n/a — no user-facing surface | | |
| T10 | Migration / upgrade | yes | State laid out as 21.2.1 wrote it (host-qualified folder; origin's qualified folder; a stray second folder) is read in place and not moved | `cd cli && uv run python -m pytest -v tests/test_graph_ghe_multirepo_integration.py -k "legacy"` |
| T11 | Manual exploratory | n/a — every step of the ticket's reproduction is a T2 scenario run through the CLI's own entry point | | |
| T12 | Regression (whole suite) | yes | The existing multi-repository, PR-spec, repos and loops tests pass unchanged (Requirement 1.8, 3.3); lint, format, types and config validation stay green | `make check` |

## Scenarios & requirement trace

| Row | Requirement(s) | Scenario / case |
|-----|----------------|-----------------|
| T1 | 1.1, 1.8 | resolver: `owner/repo` and `host/owner/repo` give the same answer; host case is ignored; github.com names are unchanged |
| T1 | 1.5 | resolver + lookup: the origin named with a host, without one, or not at all gives the unqualified folder |
| T1 | 2.1, 2.4 | lookup: state in a later candidate is returned; with no state the first candidate is returned; nothing is created or moved |
| T2 | 1.2, 1.3 | `Scenario: a PR spec recorded with the host spelling is found by its gate` |
| T2 | 1.4 | `Scenario: a PR spec recorded with the short spelling is found by its gate` |
| T2 | 1.5, 4.3 | `Scenario: the origin's pull request named with --pr-repo uses the origin's state` |
| T2 | 1.6 | `Scenario: a declared repository is matched to a loop the daemon started` |
| T2 | 1.7 | `Scenario: the command a gate message prints succeeds as printed` |
| T2 | 1.2 | `Scenario: every graph verb reaches the same folder for both spellings` (advance, complete, check, skip, force, show) |
| T2 | 1.2 | `Scenario: the work-item review names the right repository for a host-qualified folder` |
| T2 | 4.1 | `Scenario: graph complete on a loop that has not started writes nothing` |
| T2 | 4.4 | `Scenario: graph skip on a pull request posts its audit comment without --ref` |
| T2 | 4.5 | `Scenario: a citation inside the template's comment is not read` |
| T10 | 2.1 | `Scenario: state written by 21.2.1 under a host-qualified folder is still used` (legacy) |
| T10 | 2.2, 2.3 | `Scenario: two folders for one pull request hold the gate and are both named` (legacy) |
| T10 | 2.4 | legacy: after every verb has run, the folder tree holds the same paths as before plus only new files |
| T8 | A1 | abuse: a name with another host is refused by the resolver, by `graph advance`, by `graph repos` and by the gate; `Scenario: a repository on another host is refused and nothing is written` |
| T8 | A2 | abuse: `..`, `.`, an empty part, a part with `%` or a space are each refused |
| T8 | A3 | abuse: a four-part name is refused |
| T8 | A4 | abuse: with no host configured, a name with an enterprise host is refused |
| T8 | A5 | abuse: a finished short folder with an unfinished, and with a corrupt, host-qualified folder for the same pull request holds the gate |
| T12 | 1.8, 3.3 | `tests/test_graph_multirepo_integration.py`, `tests/test_pr_spec*.py`, `tests/test_graph_repos.py`, `tests/test_graph_loops.py` pass with no edit to their assertions |
| docs | 4.2 | `commands/derive-pr-spec.md` names both commands; the capability page states the rule (checked at the `capability-docs` node) |

Requirement 3.1 and 3.2 are met by the T2 and T10 rows: each scenario runs with an
enterprise host, for the origin's pull request and for a contributing repository's.

## Verification environment

- **Repositories:** this repository only.
- **Services / containers:** none. No network.
- **Fixtures & data:** each test builds a temporary git checkout with an `origin`
  remote on a placeholder enterprise host (`ghe.example.com`), a spec folder, and a stub
  GitHub client that answers the pull-request read. Legacy layouts are written as
  files by the test.
- **Credentials:** none.
- **Bring-up:** `uv sync` · **Tear-down:** none (pytest temporary directories).
- **Environment variables:** run every command with `THE_LOOP_INSTANCE`,
  `THE_LOOP_WORK_ITEM`, `THE_LOOP_CLI_CONFIG` and `GH_HOST` unset, so this session's
  own daemon settings do not reach the tests.
- **If bring-up fails:** record it under Verification results, leave the dependent
  activities unticked, and escalate.

## Evidence plan

| Row | Evidence | Path under `evidence/` |
|-----|----------|------------------------|
| T1, T2, T10 | each new test failing on the unfixed code, then passing on the fix | `red-green.md` |
| T1, T2, T10 | test run output | `tests.md` |
| T8 | one line per abuse case, mapped to its test, with the run output | `security-tests.md` |
| T12 | `make check` summary | `static-checks.md` |

Temporary paths are shortened. The only host name in the output is the placeholder.

## Verification activities

- [x] T1 — `cd cli && uv run python -m pytest -v tests/test_repo_names.py`
- [x] T2 — `cd cli && uv run python -m pytest -v tests/test_graph_ghe_multirepo_integration.py`
- [x] T8 — `cd cli && uv run python -m pytest -v tests/test_repo_names.py tests/test_graph_ghe_multirepo_integration.py -k "abuse"`
- [x] T10 — `cd cli && uv run python -m pytest -v tests/test_graph_ghe_multirepo_integration.py -k "legacy"`
- [x] T12 — `make check`
- [x] Red before green — the new tests run against the commit before the fix and fail

## Verification results

Executed on 2026-12-15 on the fix. `uv` on the machine is 0.13.13 and the repository
pins `>=0.12,<0.13`, so `uv run` and `make` refuse to start. The virtual environment
was built with `uvx --from "uv>=0.12,<0.13" uv sync`, and each command was run with
that environment's Python in place of `uv run python`. The tests and their arguments
are the planned ones.

| Activity | Command / procedure | Outcome | Evidence |
|----------|--------------------|---------|----------|
| T1 | `python -m pytest -v tests/test_repo_names.py` | pass: 33 passed | [`evidence/tests.md`](evidence/tests.md) |
| T2 | `python -m pytest -v tests/test_graph_ghe_multirepo_integration.py` | pass: 19 passed | [`evidence/tests.md`](evidence/tests.md) |
| T8 | the two files with `-k "abuse"` | pass: 19 passed | [`evidence/security-tests.md`](evidence/security-tests.md) |
| T10 | the integration file with `-k "legacy"` | pass: 4 passed | [`evidence/tests.md`](evidence/tests.md) |
| T12 | the five targets of `make check`, each recipe run by hand | lint, format, types and config validation pass. Tests: 9291 passed, 8 skipped, 1 failed. The one failure, `test_channels.py::test_casefold_binding_first_wins`, fails the same way on this branch before any code change | [`evidence/static-checks.md`](evidence/static-checks.md) |
| Red before green | both new files run in a clean checkout of `301dbf32` | red as planned: the unit file does not import; 15 of 19 integration tests fail | [`evidence/red-green.md`](evidence/red-green.md) |

**Not executed:** none. One addition to the plan: a unit test for the recorded
pull-request row's `stateDir`, which the design names ("the recorded state path") and
the scenario table did not.

## Review comments
