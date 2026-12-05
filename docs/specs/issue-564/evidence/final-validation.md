---
type: evidence
workItem: "issue-564"
---

# Final validation: a respawn re-prepares a missing checkout

Summarised from the executed verification in
[`testing-plan.md`](../testing-plan.md) § Verification results and the review records.
The first table maps the ticket's expectations; the second maps the criteria of
`bugfix.md`.

## Final validation evidence

| Expected (ticket #564) | How it was proved | Where |
|---|---|---|
| The workspace is re-prepared (`workspace.prepared`) before the harness starts | The reported order — checkout deleted, session dead, a comment arrives — with a real `Workspace` cloning a local repository: the checkout is back at the recorded path, `workspace.prepared` (`respawn: true`) precedes `session.respawned`, and every harness start sees an existing directory. Failed on the unfixed code, passes on the fix | [`red-green.md`](red-green.md), [`integration.md`](integration.md) |
| …or the respawn fails with a clear event and a comment on the work item | Three failure reasons (no workspace root, no repository, a workspace or filesystem error): nothing spawned, one `session.respawn_failed`, one marked comment on the work item | [`integration.md`](integration.md) |
| Do not report `workspace.trusted` for a path that does not exist | Unit test: no adapter call, `workspace.trust_failed` instead | [`unit.md`](unit.md) |
| Pass the cwd to tmux so a missing directory is an error, not a fallback to `$HOME` | Unit tests: a fresh spawn and a resume into a missing directory fail with its name; no tmux command runs | [`unit.md`](unit.md) |

| `bugfix.md` criterion | How it was proved | Where |
|---|---|---|
| 1.1, 1.4, 5.1 | the reported scenario, red then green | [`red-green.md`](red-green.md) |
| 1.2 | the workspace is asked for the session's own repository when the payload names another | [`security-tests.md`](security-tests.md), A2 |
| 1.3 | a same-repository pull-request event checks out its head branch; a pull request's own session requires it (self-review R1-2) | [`integration.md`](integration.md) |
| 1.5 | a different prepared path is used for the spawn and written to the record | [`integration.md`](integration.md) |
| 1.6 | an existing checkout is respawned exactly as before; the whole suite passes | [`integration.md`](integration.md), [`checks.md`](checks.md) |
| 2.1–2.3, 5.2 | the failure scenarios, including a `PermissionError` (critic C1) | [`integration.md`](integration.md) |
| 2.4 | a repeated delivery is handled once; a new event tries again; one comment each | [`security-tests.md`](security-tests.md), A1 |
| 2.5 | a pull request's own session that cannot respawn tells the work item's session `respawn-failed` | [`integration.md`](integration.md) |
| 3.1, 3.2 | the trust-step unit tests | [`unit.md`](unit.md), A3 |
| 4.1, 4.2 | the tmux-runner unit tests | [`unit.md`](unit.md) |

Reviews: self-review converged after 2 rounds (2 findings fixed); the critic round
found 1 (fixed); the security review found no high-confidence issue and 3 low ones (1
fixed, 2 not fixed with reasons) — [`self-review.md`](self-review.md),
[`critic-review.md`](critic-review.md), [`security-review.md`](security-review.md). The
latest `make check` (at `dfc3abd`): exit 0, 8277 passed, 2 skipped.

**Not proved by a live run:** no test used a live daemon, real tmux or the `claude` CLI
with its real trust prompt (testing-plan row T4, `n/a`). The scenarios drive the real
dispatcher with a tmux double that records whether each start directory existed.

**Limits a reviewer should know:**

- A respawn triggered by an event that is not a pull-request event (an issue comment,
  including a comment on the pull request's conversation) prepares the checkout with no
  branch, as a first spawn does. The new checkout is on the default branch; the agent's
  branch is on the remote and the resumed conversation knows its name.
- Work that cleanup deleted and that was never pushed is not restored.
- Refusing `sessions cleanup` while a pull request is open (the ticket's suggestion 4) is
  out of scope: with this fix, the next comment recovers the session.
- On a Jira work item the comment is not posted (the event still records the failure).
