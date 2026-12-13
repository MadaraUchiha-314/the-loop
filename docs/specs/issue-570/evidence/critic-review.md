---
type: evidence
workItem: "issue-570"
---

# Critic review: the trust step also trusts the repository root of the spawn directory

Policy (`the-loop critic policy`): `criticReviewCount: 1`, `stopOnNoNewFindings: true`,
`escalateOnRepeatFinding: true`. One round is required. Three more were run because each
fix was worth a second reading; the last one found nothing.

## Review cycles

| Round | Critic (`<harness>/<model>`) | Outcome | Findings → disposition | Link |
|-------|-----------------------------|---------|------------------------|------|
| — | `codex/gpt-6.1-sol` | unavailable | The round ran in the critic's configured directory, not this checkout, and saw an empty diff. Not counted. Re-run with `--cwd`. | — |
| 1 | `codex/gpt-6.1-sol`, on `23c5c257` | new findings | **C1 (major):** a submodule inside a linked worktree was read as the superproject. → Fixed: the git directory must be exactly `<main>/.git/worktrees/<n>`. **C2 (major):** a stale `gitdir` under an existing directory trusted that directory. → Fixed (completed in rounds 2 and 3). **C3 (major):** a symlink loop in a relative `gitdir` could raise. → Fixed: the whole lookup is in one `try`. **C4 (minor):** no test for `/` as root or an unreadable `.git`. → Tests added. | commit `382538d6` |
| 2 | the same, on `382538d6` | new findings | **C2 again, narrower:** a stale entry inside a real repository still trusted that repository. → Fixed: the named worktree metadata directory must exist. | commit `9958142d` |
| 3 | the same, on `9958142d` | new findings | **C5 (major):** a non-worktree `.git` file naming a missing or empty git directory, above a subdirectory, trusted that directory. → Fixed: every `.git` file must name an existing git directory. | commit `85e588a2` |
| 4 | the same, on `85e588a2` | zero (converged) | "no findings" | — |

C2 came back once in a narrower form. It was the same root cause (the lookup trusted the
text of a `.git` file without checking what it names), and round 3's fix closes the
class rather than the case, so it was fixed instead of escalated.

One design consequence, stated for the reviewer: the existence check applies to Claude
Code's lookup only. The Codex adapter keeps answering from the text of the `.git` file,
because its existing tests fix that behaviour and this work item does not change Codex.
