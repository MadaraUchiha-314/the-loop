---
type: evidence
workItem: "github:MadaraUchiha-314/the-loop#578"
---

# Critic review: a "Spec approved" handoff that skips every approval gate

> The `critic-review` node's proof. Policy: `criticReviewCount: 1`. One round by
> `codex/gpt-6.1-sol`, read-only, over `git diff origin/main` and the spec chain. A
> first launch ran in the wrong directory (the critic's default cwd) and reviewed
> nothing; it is not counted.

## Review cycles

| Round | Critic (`<harness>/<model>`) | Outcome | Findings → disposition | Link |
|-------|-----------------------------|---------|------------------------|------|
| 1 | `codex/gpt-6.1-sol` | 2 findings | (1) **Major, accepted**: a *consistent* edit of the agent-writable state file (a `design-settled` record rewritten as a whole `spec-approved` one) passes `may_lock`. The same file holds `skips`, so whoever can rewrite it can already route around any gate; this is issue-517's trust model, recorded under design.md § Security design "Accepted limit". (2) **Major, fixed**: `stage_fits("spec-approved", …)` accepted `requirements.md` and `bugfix.md` together, which the hook's re-check alone did not refuse; now exactly one rung is required, with `test_abuse_a_stored_record_with_both_requirements_rungs_locks_nothing_furthest` (fails without the fix) | PR #580 comment |
