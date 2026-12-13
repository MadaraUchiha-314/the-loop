---
type: evidence
workItem: "issue-568"
---

# The CI install job (T13, T14)

From `the-loop pr checks` on commit `bde767f2`, 2026-12-13.

The job installs the CLI with `pip install --only-binary ":all:"`, so it fails when one
platform would need a compiler for the parser. It then parses one file per language. On
the POSIX platforms it also runs `pytest -q -k walkthrough`, which includes the test
that the golden model and page have the same bytes on every platform (T14).

| Job | Result |
|---|---|
| `install (ubuntu-latest, 3.10)` | success |
| `install (ubuntu-latest, 3.14)` | success |
| `install (ubuntu-24.04-arm, 3.10)` | success |
| `install (ubuntu-24.04-arm, 3.14)` | success |
| `install (macos-latest, 3.10)` | success |
| `install (macos-latest, 3.14)` | success |
| `install (windows-latest, 3.10)` | success |
| `install (windows-latest, 3.14)` | success |

On Windows the job parses the five languages and does not run the test suite, because
the suite's shared fixtures need POSIX. So the golden-page comparison is proved on
Linux and macOS, not on Windows.
