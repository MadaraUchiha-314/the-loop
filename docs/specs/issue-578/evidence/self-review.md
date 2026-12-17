---
type: evidence
phase: needs-review
workItem: "github:MadaraUchiha-314/the-loop#578"
---

# Self-review: a "Spec approved" handoff that skips every approval gate

> The `self-review` node's proof. Policy (`the-loop critic policy`):
> `selfReviewCount: 2`, `stopOnNoNewFindings: true`. Round 2 found nothing new, so the
> review stopped there.

## Review cycles

| Round | Reviewer | Outcome | Findings → disposition | Link |
|-------|----------|---------|------------------------|------|
| 1 | self (Claude, `claude-opus-5-5`) | new findings | 3 found, all fixed: (1) a `stage_entry` docstring line past the line width; (2) an overlong line in the handoff skill's stage section; (3) `evidence/pull-requests.md` missing. Checked and held: every other reader of the furthest rule (`runtime._record_handoff_locks`, `the-loop handoff import` via `locked_by_handoff`) goes through `may_lock` or the record's `approvedInChat`; no state schema enumerates stages; the opt-in `design-critic-review` stays unselected | PR #580 comment |
| 2 | self (Claude, `claude-opus-5-5`) | no new findings | Re-read the diff against R1–R5 and abuse cases 1–6; probed the negative tests by weakening `may_lock` (they fail). Accepted, out of scope by the requirements: while the quiz runs, the phase label reads the label set at filing, because the quiz nodes carry no `phase:` (issue-488) | PR #580 comment |
