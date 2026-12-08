---
type: evidence
workItem: issue-566
---

# Self-review: save a work item on one machine and resume it on another

The operator's policy asks for two self-review rounds (`selfReviewCount: 2`). Both ran.
Each round was read by fresh reviewers that had not written the code, against
`requirements.md` and `design.md`, with the standing checks. Round 2 still raised
findings, so the loop did not converge on zero; the cap of two rounds was reached and
the critic round follows.

## Review cycles

| Round | Reviewer | Outcome | Findings → disposition | Link |
|-------|----------|---------|------------------------|------|
| 1 | self (`claude/claude-fable-5-2`), two readers, one per half of the diff | 25 new findings | All fixed in `38d1123c`, each with a test that failed before (88 tests). Guard and lease: fail-open on an own-account lookup failure; trust ignored the last editor; a quoted comment counted; operator verbs checked only the local record; lost updates in the local state file; provider calls on the ingress thread; five smaller ones. Save and resume: pull requests taken from the untrusted pushed state file; commit on the default branch; a Codex prompt before the lease write; no cleanup on an exception; fork pull requests; a local branch reset; `--all` selecting stood-down items; six smaller ones. | [findings](https://github.com/MadaraUchiha-314/the-loop/pull/567#issuecomment-7510565531), [fixes](https://github.com/MadaraUchiha-314/the-loop/pull/567#issuecomment-7514296731) |
| 2 | self (`claude/claude-fable-5-2`), one reader, on the fixes of round 1 | 6 new findings | All fixed in `ca1d1567`, each with a test that failed before (32 tests): a damaged ownership comment read as "no owner" by another machine; an event dropped after a long wait for the item lock; a command dropped when its intake check passed 5 seconds; a paste from the intake refused while the worker was busy; a GitHub time comparison that could leave a comment unreadable; the default branch assumed to be `main`. | [findings](https://github.com/MadaraUchiha-314/the-loop/pull/567#issuecomment-7514446221) |
