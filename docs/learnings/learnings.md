# Learnings

Index of learnings captured while building and running the-loop, from user feedback
and system feedback. Each entry links a detailed record (`learning-<nnn>.md`). These
are checked in so the user can review and give feedback.

| # | Title | Source | Date |
|---|-------|--------|------|
| [023](learning-023.md) | Run a critic in the checkout under review; a mid-loop `gate` failure is progress, not a defect | system-feedback | 2026-12-04 |
| [022](learning-022.md) | A fix made during review is new code — the round after it must look at it | system-feedback | 2026-11-30 |
| [021](learning-021.md) | An escape sequence written through a tool call may arrive decoded — check the bytes | system-feedback | 2026-11-30 |
| [020](learning-020.md) | Run a critic with absolute `--root`/`--cwd`, and scope its prompt to fit its timeout | system-feedback | 2026-11-18 |
| [019](learning-019.md) | A CLI config schema change goes in both copies (authored `.the-loop/` + packaged) | system-feedback | 2026-11-17 |
| [018](learning-018.md) | Anchor a command grammar instead of teaching it markdown | user-feedback | 2026-10-23 |
| [017](learning-017.md) | A the-loop session's own environment skews the-loop's test suite — unset `THE_LOOP_CLI_CONFIG` / `THE_LOOP_WORK_ITEM` | system-feedback | 2026-10-20 |
| [016](learning-016.md) | A graceful stop must release its own long-polls | system-feedback | 2026-10-19 |
| [015](learning-015.md) | A hook stored on a class is a bound method when read through the instance | system-feedback | 2026-10-19 |
| [014](learning-014.md) | An option a procedure writes after the verb must live on every verb's parser | system-feedback | 2026-10-19 |
| [013](learning-013.md) | Node 22+ ships an experimental `localStorage` that shadows jsdom's in vitest | system-feedback | 2026-10-19 |
| [012](learning-012.md) | A process that must clean up after uvicorn has to own SIGTERM itself | system-feedback | 2026-10-19 |
| [011](learning-011.md) | A keyword mentioned in prose is not a command | user-feedback | 2026-10-19 |
| [010](learning-010.md) | An approval gate's vocabulary must cover the ways people say yes | user-feedback | 2026-10-18 |
| [009](learning-009.md) | "Nothing to approve" must not be something an agent can arrange | system-feedback | 2026-10-16 |
| [008](learning-008.md) | A marker in a comment body is a claim, not an identity | system-feedback | 2026-10-15 |
| [007](learning-007.md) | A mandatory behavior needs a trigger point, not just a rule | user-feedback | 2026-07-01 |
| [006](learning-006.md) | Separate the published artifact from internal project meta | user-feedback | 2026-07-01 |
| [005](learning-005.md) | Practice what you preach — use your own prescribed tooling | user-feedback | 2026-07-01 |
| [004](learning-004.md) | Prefer popular, well-maintained libraries over custom code | user-feedback | 2026-07-01 |
| [003](learning-003.md) | Cross-check every top-level section of the source, by name | system-feedback | 2026-07-01 |
| [002](learning-002.md) | Translate the full detail into the artifacts, not just config defaults | user-feedback | 2026-06-30 |
| [001](learning-001.md) | A broad vision issue must be decomposed before execution | system-feedback | 2026-06-27 |
