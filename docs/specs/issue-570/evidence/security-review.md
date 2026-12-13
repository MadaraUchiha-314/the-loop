---
type: evidence
workItem: "issue-570"
---

# Security review: the trust step also trusts the repository root of the spawn directory

## Security review (gate)

- **Mechanism:** the-loop checklist (`reference/security.md`), applied to the diff of
  `cli/the_loop/trust.py` and `cli/the_loop/harness/codex_agent.py` at `85e588a2`, with
  the critic's four rounds as a second reading.
- **Outcome:** findings fixed.
- **Findings:**

  | Finding | Disposition |
  |---|---|
  | The first draft ran `git` in an untrusted checkout, with inherited `GIT_*` variables and a timeout to guard | Removed. The lookup reads files only (`23c5c257`) |
  | A `.git` file was trusted by its text alone: a stale or crafted entry could add a trust key for a directory that is not the checkout's repository | Fixed in `382538d6`, `9958142d`, `85e588a2`: the named git directory must exist, and a worktree entry must have the exact `<main>/.git/worktrees/<n>` shape |
  | The home-directory guard compared names, so a home reached through a symlink passed | Fixed in `23c5c257`: real paths are compared too |

- **Checklist:**

  | Item | Answer |
  |---|---|
  | Untrusted input reaching a command, a path or a query | The `.git` file's text becomes a path that is compared, checked to exist and written as a JSON key. No command, no shell, no query |
  | Secrets in code, logs or evidence | None. The audit note and the warning hold paths only; evidence paths are shortened |
  | AuthN/AuthZ | Unchanged. The trust step runs only for a spawn that was already authorized |
  | Least privilege | One extra directory at most: the repository root. Never `/`, never the home directory, never another ancestor |
  | Fail closed | Every lookup failure writes nothing extra and lets the spawn go on; 16 negative tests (`security-tests.md`) |
  | New dependency | None |

- **Accepted widening, for the human reviewer:** under `scope: directory`, a worktree
  spawn now also trusts the shared clone, and through it the other worktrees of that
  repository (`bugfix.md` Requirement 2, decision-165). The ticket proposes it, and no
  narrower key removes the dialog.
- **Human sign-off:** n/a (risk tier below 4). The widening above is still called out in
  the reviewer briefing.
