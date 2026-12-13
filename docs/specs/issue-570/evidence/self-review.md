---
type: evidence
phase: needs-review
workItem: "issue-570"
---

# Self-review: the trust step also trusts the repository root of the spawn directory

Policy (`the-loop critic policy`): `selfReviewCount: 2`, `stopOnNoNewFindings: true`.

## Review cycles

| Round | Reviewer | Outcome | Findings → disposition | Link |
|-------|----------|---------|------------------------|------|
| 1 | the-loop session (`claude` / `claude-fable-5-2`), on `db78b3ea` | new findings | **F1 (major):** the fix ran `git worktree list`, while `codex_agent.py` already had a lookup that reads the `.git` file "so preparing an environment never runs a binary". Two lookups for one fact, and the new one broke that rule. → Fixed in `23c5c257`: one shared `repository_root` in `trust.py`, used by both adapters; no subprocess, no timeout, no `GIT_*` handling. `design.md`, `testing-plan.md`, `tasks.md` and decision-165 were rewritten to match. **F2 (minor):** a stale `.git` entry could name a main worktree that no longer exists, and its path would get a trust key. → Fixed in `23c5c257`, and tightened after the critic review: the git directory a `.git` file names must exist; test `…[main-worktree-gone]`. **F3 (minor):** the home-directory guard compared names, not real paths, so a home directory reached through a symlink could pass it. → Fixed: the guard also compares real paths. | commit `23c5c257` |
| 2 | the same, on `23c5c257` | zero (converged) | Read the whole diff again against `bugfix.md`. Each criterion has a test (trace in `testing-plan.md`). The Codex adapter's tests pass unchanged. The critic then found what this round missed; see `critic-review.md`. One note, not a finding: when the spawn directory is the home directory and is itself a repository root, the guard logs its warning although nothing extra would be written. | — |
