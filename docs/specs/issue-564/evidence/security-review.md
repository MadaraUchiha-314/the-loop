---
type: evidence
workItem: "issue-564"
---

# Security review: a respawn re-prepares a missing checkout

## Security review (gate)

- **Mechanism:** the harness's built-in `security-review` skill. Its pass ran as an
  independent, read-only sub-agent over `git diff 2ea6aa54..HEAD -- cli/the_loop` and
  the new tests, at commit `0507101`, against `bugfix.md` § Security considerations and
  `design.md` § Security design.
- **Outcome:** pass after one fix. No finding at the pass's confidence bar (8). Three
  low findings below it; one fixed, two not fixed with recorded reasons.
- **Risk tier:** below 4 (a local, fail-closed change to the respawn path; no new
  trigger, credential or network surface), so no human security sign-off is required.
- **Findings:**

  | # | Finding | Disposition |
  |---|---|---|
  | SEC1 | Low, confidence 6. For a pull request from a fork, the head branch name is the fork author's choice. When preparing the checkout on it fails, git's error repeats that name, and it was placed inline in the missing-checkout comment, which carries the-loop's own marker. A branch name can hold an `@mention` or a URL | **will-fix**, fixed in `dfc3abd`: the error is shown in a fenced `text` block, where no mention or link renders, and a triple backtick in it is neutralised so it cannot close the fence. A scenario posts a hostile error and checks that nothing of it lands outside the fence |
  | SEC2 | Low, confidence 5. The comment shows the local checkout path and git's stderr on a possibly public issue | **won't-fix**: the path is what the operator needs to recover ("recreate that directory"), and it lies under the operator's own workspace root. The clone URL is rebuilt from the recorded ref, so it carries no token; with SEC1 the stderr is quoted, not rendered |
  | SEC3 | Low, confidence 4. `git fetch origin <branch>` passes the branch with no `--` before it | **won't-fix here, pre-existing**: every first spawn makes the same call in `workspace.py`, which this diff does not touch. GitHub supplies the ref, and with an https or ssh origin `--upload-pack` runs nothing on this machine. Worth a separate hardening item |

- **Candidates examined and rejected:** the payload steering which repository is cloned
  (the target comes from the session's recorded ref; the payload only decides whether
  its branch is used); path traversal through host, owner, repo or slug (every segment
  is validated by the workspace); tmux injection (the `cwd` is a workspace-returned
  path); a race between the existence check and trust seeding (the check only narrows
  when trust is written; a race needs a local writer under the workspace root);
  comment loops (the comment is self-marked and dropped by the router; no automatic
  retry); fail-open paths (no workspace, no repository, a missing prepared path and a
  failed comment all spawn nothing).

## Checklist cross-check

| # | Item | Result |
|---|---|---|
| 1 | Trust boundaries enforced where `design.md` says | pass — repository from the record; branch only from a same-repository event; no retry; no trust for a missing path |
| 2 | Untrusted input constrained at ingress | pass — the branch is used as a git argument only, as on a first spawn (SEC3 noted) |
| 3 | Untrusted content cannot steer privileged behaviour | pass after SEC1 |
| 4 | No secrets in code, config, logs or fixtures | pass |
| 5 | Fails closed | pass |
| 6 | Least privilege | pass — no new access |
| 7 | Every abuse case has a passing negative test | pass — A1 to A3 (`evidence/security-tests.md`), plus the SEC1 scenario |
| 8 | New dependencies | none |
