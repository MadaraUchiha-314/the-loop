---
type: evidence
workItem: "issue-568"
---

# Test runs (T1, T2, T4, T6, T10, T14)

Run on 2026-12-13 on macOS with Python 3.15, on commit `bde767f2`. Each command was run
from `cli/` with this session's own `THE_LOOP_*` variables unset, because some tests
read them.

| Row | Command | Result | Duration |
|---|---|---|---|
| T1 | `python -m pytest -q -k walkthrough` | 217 passed, 1 skipped (the slow measurement, T7) | 24 s |
| T2 | `python -m pytest -q tests/test_walkthrough_integration.py` | 12 passed | 3 s |
| T4 | `python -m pytest -q tests/test_pdlc_e2e_integration.py` | 18 passed | 2 s |
| T6 | `python -m pytest -q` (whole suite) | 9,150 passed, 7 skipped, **3 failed** | 448 s |
| T10 | `python -m pytest -q -k "walkthrough and (legacy or pre_change)"` | 2 passed | 1 s |
| T14 | the golden-page test inside the CI job `install` | passed on Linux x86-64, Linux arm64 and macOS; see `install.md` | — |

## The three local failures of T6

None of them is in a file this pull request changes.

| Test | Why it fails here | Checked how |
|---|---|---|
| `test_hosted_ingress_integration.py::test_start_hosts_everything_in_one_process_and_stop_ends_it` | A the-loop daemon already runs on this machine, so the test's own service does not come up. | The failure text: "did not become healthy". |
| `test_hosted_ingress_integration.py::test_a_standalone_daemon_is_not_fought_over` | The same. | The same. |
| `test_channels.py::test_casefold_binding_first_wins` | Not known. It fails the same way on an unmodified copy of `main` on this machine. | `git archive origin/main cli`, then the same test: 1 failed. |

The CI job `checks` runs the same whole suite on Linux with Python 3.10. Its result on
the head is recorded in the testing plan's results.

## Scenarios of the walkthrough tests

From `the-loop scenarios --root cli --format markdown --glob 'tests/test_walkthrough*.py'`:

| # | Feature | Scenario | Requirement | Location |
|---|---|---|---|---|
| 1 | a code walkthrough that describes the pull request's current code | A pull request's own loop walks code-walkthrough | R6.1, #R6.6 | tests/test_walkthrough_graph.py:137 |
| 2 | a code walkthrough for every pull request of a work item | A changed enum, class and function each get a card | R1.1 (widened to every declaration), R1.8 | tests/test_walkthrough_integration.py:89 |
| 3 | a code walkthrough for every pull request of a work item | A changed YAML key gets a setting card with old and new values | design § How a change becomes a model, step 8 | tests/test_walkthrough_integration.py:116 |
| 4 | a code walkthrough for every pull request of a work item | The same code builds the same bytes | R1.8, NFR determinism | tests/test_walkthrough_integration.py:136 |
| 5 | a code walkthrough for every pull request of a work item | A body change marks its explanation stale | R2.2, R2.3 | tests/test_walkthrough_integration.py:157 |
| 6 | a code walkthrough for every pull request of a work item | Status reports a stale page and changes nothing | R6.3, R6.7, R6.8 | tests/test_walkthrough_integration.py:185 |
| 7 | a code walkthrough for every pull request of a work item | A pull request with no code change gets no tab and passes | R5.4 as replaced by design § Changes since the requirements | tests/test_walkthrough_integration.py:212 |
| 8 | a code walkthrough for every pull request of a work item | Two pull requests give two tabs and an overview with the calls between them | R5.1, R5.2, R5.3, R5.5 | tests/test_walkthrough_integration.py:239 |
| 9 | a code walkthrough for every pull request of a work item | The standalone command builds a page with no work item | R9.1, R9.2, R9.5 | tests/test_walkthrough_integration.py:279 |
| 10 | a code walkthrough for every pull request of a work item | A note for something outside the change refuses the build | R1.10, R2.4; abuse cases 3 and 4 | tests/test_walkthrough_integration.py:307 |
| 11 | the code walkthrough is linked from the pull request description | The link verb puts the card, the score and the link at the top of the description | R7.5, #R4.3 | tests/test_walkthrough_link.py:106 |
| 12 | a code walkthrough that describes the pull request's current code | A turn cannot end while the page is stale | R6.4, #R6.5 | tests/test_walkthrough_turnend.py:91 |
