---
type: evidence
workItem: "issue-570"
---

# Test runs (T1, T2, T12)

Run on 2026-12-13, macOS, Python 3.15, commit `85e588a2`, from `cli/` with
`THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset.

| Row | Command | Result |
|---|---|---|
| T1 | `python -m pytest -q tests/test_trust_repository_root.py` | 26 passed |
| T2 | `python -m pytest -q tests/test_trust_integration.py -k shared_clone` | 2 passed (the scenario under both scopes) |
| T12 | `python -m pytest -q tests/test_trust.py tests/test_trust_integration.py tests/test_codex_support.py -k "not shared_clone"` | 108 passed; no existing test in these files was edited |
| T12 | `python -m pytest -q` (whole suite) | 9,237 passed, 8 skipped, **3 failed**, 456 s |

## The three local failures of the whole suite

None is in a file this pull request changes. They are the same three that
`docs/specs/issue-568/evidence/tests.md` records for this machine.

| Test | Why it fails here | Checked how |
|---|---|---|
| `test_hosted_ingress_integration.py::test_start_hosts_everything_in_one_process_and_stop_ends_it` | A the-loop daemon already runs on this machine, so the test's own service does not come up | Same failure recorded for issue-568 |
| `test_hosted_ingress_integration.py::test_a_standalone_daemon_is_not_fought_over` | The same | The same |
| `test_channels.py::test_casefold_binding_first_wins` | Not known | It fails the same way on an unmodified checkout of `origin/main` (`cfd2f9e3`) on this machine: 1 failed |

CI runs the suite on Linux without a daemon; its result on the pull request is the
authority for these three.
