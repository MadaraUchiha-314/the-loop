---
type: evidence
workItem: "issue-569"
---

# Security review: concurrent spawns for one repository race on the shared clone

## Security review (gate)

- **Mechanism:** security-review skill, run on the branch diff against `main` by a separate reviewing agent `[claude/claude-fable-5-2]`.
- **Outcome:** pass. No finding at or above the skill's reporting bar.
- **Findings:** none. Checked: path traversal through the new lock and staging paths (every component passes the existing path-component validation, and the resolved paths must stay under the root); `rmtree` and `rename` targets (the staging folder only; `rmtree` follows no symlink); the lock file (created without truncation, owner-only, no payload data written); command injection (every git call is an argument list, the new calls carry no payload value); secrets, deserialization and authorization (untouched).
- **Not covered by the review:** the dispatcher call sites were not read line by line for where the slug and the branch come from; the diff does not change them. The clone URL reaches `git clone` without a `--` separator, as it did before this change.
- **Earlier rounds:** the critic's symlink finding (critic round 1, finding 2) was a security finding and is fixed in `e789f483`.
- **Human sign-off:** n/a (risk tier below 4).
