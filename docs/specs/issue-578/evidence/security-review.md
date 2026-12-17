---
type: evidence
workItem: "github:MadaraUchiha-314/the-loop#578"
---

# Security review: a "Spec approved" handoff that skips every approval gate

> The `security-review` node's proof. See `reference/security.md`.

## Security review (gate)

- **Mechanism:** the-loop checklist (`reference/security.md` § Review phase), read
  against `git diff origin/main` and the critic's findings.
- **Outcome:** pass, with one accepted limit carried from the critic round.
- **Human sign-off:** n/a (risk tier 3, below 4). The accepted limit below is raised for
  the reviewer at `human-approval`.

| # | Checklist item | Result |
|---|---|---|
| 1 | Every trust boundary in design.md § Security design is enforced where it says | Yes: `find_record` (unchanged), `parse_with_reason` (stage, `enter`, approve-all), `may_lock` (hook re-check), `demotion` (hash and shape before any lock) |
| 2 | Untrusted inputs validated at ingress | Yes: `stage` and `enter` are closed sets; `spec-quiz-write` is the furthest entry, before `tasks-breakdown` |
| 3 | Untrusted content cannot steer privileged behaviour | Yes: carried bodies are hashed and read for headings only, as before |
| 4 | No secrets | None added |
| 5 | AuthZ fails closed | Yes: every new branch rejects on doubt; an unknown stage in a stored record locks nothing furthest (`stage_entry` raises → `False`) |
| 6 | Least privilege | Unchanged |
| 7 | Every abuse case has a passing negative test | Yes, abuse cases 1–6 (evidence/verification.md); the abuse-case tests were probed and fail on weakened code |
| 8 | New dependencies | None |

## Findings

| Finding | Disposition |
|---|---|
| A consistent rewrite of the agent-writable `work-item-state.json` can turn a stored record into a whole `spec-approved` one and lock the furthest file (critic round 1) | Accepted: the same file holds the replier's `skips`, so its writer can already route around any gate (issue-517's trust model). Recorded in design.md § Security design, *Accepted limit* |
| A stored record with both requirements rungs passed the hook's re-check (critic round 1) | Fixed in the critic round, with a negative test |
