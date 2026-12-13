<!-- Written per the `the-loop:writing` skill. -->

# Decision 162: A digest of the changed code decides whether a walkthrough is current

- **Status:** accepted
- **Date:** 2026-12-12
- **Deciders:** MadaraUchiha-314 (filed the issue, answered the brainstorm's questions
  and approved the requirements and the design on PR #571), the-loop (the design)
- **Work item:** [issue-568](https://github.com/MadaraUchiha-314/the-loop/issues/568)
  (PR #571)
- **Spec:** [`docs/specs/issue-568/`](../specs/issue-568/)
- **Related:** [decision-161](decision-161.md), [decision-163](decision-163.md)

## The short version

A walkthrough page is current when the digest of the pull request's changed code files
equals the digest stored in the page's model. No commit id is compared, and the
repository is not parsed again.

This is the first gate in the-loop that compares an artifact with the code itself. The
check costs one `git diff` and one render in memory.

## Context

The page is committed in the pull request it describes. A check that compared commit
ids would call the page stale the moment it was committed, because the commit that
carries the page is a new commit. A check that rebuilt the model would parse the
repository at every gate, which is too slow for a hook.

## Decision

- The digest is a SHA-256 over the sorted list of changed code files with the blob id
  of each at the head. The work item's spec folder is left out, so the page, its model
  and its notes do not change it.
- `the-loop walkthrough status` and the `walkthrough-current` hook compute the digest
  of the checkout and compare it with the model's.
- They also check that the template version matches, that no explanation is missing or
  stale, and that the committed page equals a fresh render of its model and notes. A
  hand-edited page fails.
- Every input that cannot be read is a reason, and a reason blocks. A page that is
  built and not committed blocks too, because the reviewer would see the old one.
- The hook runs on the `code-walkthrough` node, on `reviewer-briefing` and on the human
  approval gate. It is skipped for a work item that did not run the walkthrough, and
  when the reviewer asked for changes.

## Alternatives considered

- **Compare commit ids.** Rejected: the page's own commit would always make it stale.
- **Rebuild the model at every gate.** Rejected: seconds to minutes on a large
  repository, for an answer one digest gives.
- **Trust the build's exit code, recorded in the evidence file.** Rejected: a push
  after the build would not change the record.

## Consequences

- A change to a file outside the digest (a spec file, the page itself) never makes the
  page stale.
- A pull request in another repository is checked by its own loop, in its own checkout.
  Here its files are checked against each other only.
