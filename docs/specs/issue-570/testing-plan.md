---
type: testing-plan
phase: test-planning
workItem: "issue-570"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Testing plan: the trust step also trusts the repository root of the spawn directory

> Derived from [`bugfix.md`](bugfix.md) and [`design.md`](design.md), before `tasks.md`.
> Written once as a plan and completed at the `verification` node.

## The short version

Unit tests on the trust store carry the proof. They make real git repositories in a
temporary directory (a linked worktree, a subdirectory, a plain clone), use a fake home,
and read the config file the store wrote. One integration scenario drives the dispatcher
into a real worktree. The worktree test is run on the unfixed code first, where it must
fail.

One manual check uses the real `claude` binary in a tmux pane: after the trust step
alone, a worktree of a repository that ships `permissions.allow` must start at the
prompt. It runs with a throwaway `CLAUDE_CONFIG_DIR`, so the operator's own
configuration is not touched.

Check that the red run is recorded, and that the manual check shows the dialog without
the new key and no dialog with it.

## Test matrix

| # | Type | Applies? | Scope / what it proves | Where it runs |
|---|------|----------|------------------------|---------------|
| T1 | Unit | yes | The trust store's key set for a worktree, a subdirectory and a plain clone, under both scopes; the realpath alias; the unchanged-file case; the audit note | `cd cli && uv run python -m pytest -v tests/test_trust_repository_root.py` |
| T2 | Integration (scenario) | yes | A dispatcher spawn into a real worktree writes the shared clone's key, Gherkin-documented | `cd cli && uv run python -m pytest -v tests/test_trust_integration.py -k "shared_clone"` |
| T3 | Contract (OpenAPI / GraphQL SDL) | n/a — no endpoint, schema or event field changes | | |
| T4 | End-to-end | n/a — covered by T11, which uses the real harness binary; a live daemon adds nothing to the trust write | | |
| T5 | UI / visual | n/a — no screen of the-loop's own | | |
| T6 | Snapshot | n/a — the one changed text (the audit note) is asserted in T1 | | |
| T7 | Performance / load | n/a — a few file reads per spawn and no program run; a spawn already runs several git and tmux commands | | |
| T8 | Security / abuse case | yes | The guards: the home directory as repository root is refused; no key beyond the three allowed; broken git metadata, a non-repository and a bare repository each write today's keys and succeed; no subprocess is started | `cd cli && uv run python -m pytest -v tests/test_trust_repository_root.py -k "guard"` |
| T9 | Accessibility | n/a — no user-facing surface of the-loop's own | | |
| T10 | Migration / upgrade | n/a — no stored format of the-loop's changes; entries written by older versions stay valid | | |
| T11 | Manual exploratory | yes | Real Claude Code in a worktree: the dialog shows with today's keys, and does not show after the fixed trust step (criterion 5.5) | procedure below |
| T12 | Regression (whole suite) | yes | The existing trust tests pass unchanged (Requirement 4); lint, format, types and config validation stay green | `make check` |

## Scenarios & requirement trace

| Row | Requirement(s) | Scenario / case |
|-----|----------------|-----------------|
| T1 | 1.1, 5.1 | a linked worktree: the write includes the main clone's key (red before the fix) |
| T1 | 1.2 | a subdirectory of a repository: the write includes the repository root's key |
| T1 | 1.3 | a symlinked path to the repository: both the key and its realpath alias are written |
| T1 | 1.4, 5.2 | a plain clone: no key beyond the spawn directory, and the workspace root under `workspace-root` |
| T1 | 1.6 | a second trust call for the same worktree changes nothing and reports nothing applied |
| T1 | 2.1, 5.3 | the adapter under `scope: directory`: the repository root's key is written, the workspace root's is not |
| T1 | 2.2 | the adapter under `scope: workspace-root`: both keys are written |
| T1 | 4.1 | the spawn directory keeps both flags; the repository root gets the trust flag only |
| T1 | 4.2 | the applied note names the spawn directory and the repository root |
| T2 | 1.1, 1.5 | `Scenario: a worktree spawn trusts the shared clone` |
| T8 | 3.1, 5.4 | guard: the home directory as repository root gets no key |
| T8 | 3.2, 5.4 | guard: a malformed, an undecodable and a stale `.git` entry, a non-repository and a bare repository leave today's keys and an ok result |
| T8 | design §Security | guard: finding the root starts no subprocess |
| T12 | — | the Codex adapter's trust tests pass unchanged (it now shares the lookup) |
| T8 | 3.3 | guard: a worktree write holds exactly the allowed keys, and none for the clone's parent |
| T11 | 5.5 | manual: dialog before, no dialog after |
| T12 | 2.3, 4.1, 1.5 | the existing trust, standing-session and checkpoint suites pass (disabled trust writes nothing; the callers are untouched) |
| docs | — | the capability pages that describe `harnessTrust` state the rule and have the history row (checked at the `capability-docs` node) |

## Verification environment

- **Repositories:** this repository only.
- **Services / containers:** none. T11 needs `tmux`, `git` and the `claude` binary on
  `PATH` (Claude Code 2.1.345 or later; the version is recorded with the evidence).
- **Fixtures & data:** built in each test with `git init` and `git worktree add` in a
  temporary directory. No network.
- **Credentials:** none for T1, T2, T8 and T12. T11 uses a throwaway
  `CLAUDE_CONFIG_DIR`; the trust dialog comes before any sign-in is needed, so no
  credential is read or written. If this Claude Code build asks to sign in before it
  shows the dialog, the check falls back to the operator's own configuration with a
  backup of `~/.claude.json` taken first and restored after.
- **Bring-up:** `uv sync` · **Tear-down:** `tmux kill-session` for the T11 session;
  remove the temporary directories.
- **Environment variables:** run every command with `THE_LOOP_INSTANCE`,
  `THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset, so this session's own daemon
  settings do not reach the tests.
- **If bring-up fails:** record it under Verification results, leave the dependent
  activities unticked, and escalate.

### T11 procedure

1. In a temporary directory: `git init main`, add `.claude/settings.json` with
   `{"permissions":{"allow":["Write","Edit","Bash(npm:*)"]}}`, commit, then
   `git worktree add ../wt -b wt`.
2. Point `CLAUDE_CONFIG_DIR` at an empty temporary directory.
3. **Before:** write today's keys only (the worktree's own key with both flags, and the
   parent directory as a trusted root). Start `claude` in `wt` in a detached tmux
   session. Capture the pane. Expect the trust dialog that names `main`. Kill the
   session.
4. **After:** run the fixed trust step for `wt` (the Claude Code adapter's environment
   preparation, with the same environment). Start `claude` in `wt` again. Capture the
   pane. Expect no trust dialog.
5. Record both captures and `claude --version`.

## Evidence plan

| Row | Evidence | Path under `evidence/` |
|-----|----------|------------------------|
| T1 | the worktree test failing on the unfixed code, then passing on the fix | `red-green.md` |
| T1, T2, T8 | test run output | `tests.md` |
| T8 | one line per guard, mapped to its test | `security-tests.md` |
| T11 | both pane captures as text, the config keys present at each step, the Claude Code version | `manual.md` |
| T12 | `make check` summary | `static-checks.md` |

Temporary paths are shortened. A pane capture is checked for account names before it is
committed.

## Verification activities

- [x] T1-red — run the worktree test against the unfixed code and record the failure
- [x] T1 — `cd cli && uv run python -m pytest -v tests/test_trust_repository_root.py`
- [x] T2 — `cd cli && uv run python -m pytest -v tests/test_trust_integration.py -k "shared_clone"`
- [x] T8 — `cd cli && uv run python -m pytest -v tests/test_trust_repository_root.py -k "guard"`
- [x] T11 — the manual procedure above, both captures recorded
- [x] T12 — `make check`

## Verification results

Executed on 2026-12-13 at commit `85e588a2`, macOS, Python 3.15. Every test command ran
with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and `THE_LOOP_CLI_CONFIG` unset.

| Activity | Command / procedure | Outcome | Evidence |
|----------|--------------------|---------|----------|
| T1-red | the new test file on a checkout of `origin/main` (`cfd2f9e3`) | failed as expected: 13 failed, 13 passed (the "no extra key" cases) | [`evidence/red-green.md`](evidence/red-green.md) |
| T1 | `cd cli && python -m pytest -q tests/test_trust_repository_root.py` | 26 passed | [`evidence/tests.md`](evidence/tests.md) |
| T2 | `cd cli && python -m pytest -q tests/test_trust_integration.py -k shared_clone` | 2 passed | [`evidence/tests.md`](evidence/tests.md) |
| T8 | `cd cli && python -m pytest -v tests/test_trust_repository_root.py -k guard` | 16 passed, each mapped to its guard | [`evidence/security-tests.md`](evidence/security-tests.md) |
| T11 | the manual procedure, Claude Code 2.1.346, throwaway `CLAUDE_CONFIG_DIR` | the dialog shows with today's keys; no dialog after the fixed trust step | [`evidence/manual.md`](evidence/manual.md) |
| T12 | each step of `make check`, with uv 0.12.17 | lint, format, markdown and config validation clean; 1 type error and 3 test failures, none from this change | [`evidence/static-checks.md`](evidence/static-checks.md), [`evidence/tests.md`](evidence/tests.md) |

**Changed from the plan:**

- The lookup reads the checkout's `.git` entry instead of running git (self-review
  finding F1). The "git missing" and "git failing" guards became broken-metadata guards,
  and a test now fails if any subprocess starts.
- T8 grew from 6 planned guards to 16 tests after the critic review.
- `make check` was run step by step, because the installed `uv` is newer than the
  version the repository pins.

**Not clean, and why it does not block:** the whole suite has 3 local failures and
pyright has 1 error. None is in code this change touches, and each is recorded for
issue-568 on the same machine; one fails on an unmodified `origin/main`. CI on the pull
request is the authority.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109).
