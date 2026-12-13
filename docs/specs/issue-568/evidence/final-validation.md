---
type: evidence
workItem: "issue-568"
---

# Final validation: the code walkthrough

Summarised from the executed verification in
[`testing-plan.md`](../testing-plan.md) § Verification results. The activities ran on
`bde767f2` and again on `7f59c1e2`, after the review rounds. Every activity that ran
passed. CI passed all 11 checks on `7f59c1e2`.

What the proof does not include: no run against the live service wrote a pull request
description, and nobody viewed the published artifact in a browser from this session.
GitHub is a fake in every automated test. Git, the parser and the browser are real.

## Final validation evidence

| Acceptance criterion | How it was proved | Where |
|----------------------|-------------------|-------|
| R1 — the CLI extracts declarations, settings, users, callees and tests, deterministically | Unit tests per language and data format; the golden model compared byte for byte on Linux and macOS; the review rounds added cases for type-only changes, same-name declarations, code outside a declaration, odd file names and same-package calls in Go | [tests.md](tests.md), [install.md](install.md), [self-review.md](self-review.md), [critic-review.md](critic-review.md) |
| R2 — the agent writes only explanations, tied to a hash | The notes check: a stale, missing or unknown explanation is named; an entry outside the change, or one that stands in for an extracted declaration, refuses the build | [tests.md](tests.md), [security-review.md](security-review.md) |
| R3 — the page shows interfaces first and bodies on demand | Browser check on a hostile two-pull-request fixture: 84 checks in light, dark and phone width, with screenshots of each state and the guided flow as a GIF | [ui/check.md](ui/check.md), [ui/guided-flow.gif](ui/guided-flow.gif) |
| R4 — the walkthrough carries the reviewer briefing | A briefing without its card or its effort score fails the gate; the description block's exact text and limits; this pull request's own page shows its briefing | [tests.md](tests.md), [ui/pr-571-page-briefing.png](ui/pr-571-page-briefing.png) |
| R5 — one page per work item, a tab per pull request | Two pull requests give two tabs and the calls between them; a pull request with no code change gets no tab | [tests.md](tests.md), [ui/check.md](ui/check.md) |
| R6 — the page stays current | The gate walked end to end: no page, an uncommitted page, a push before the briefing and a push during approval each hold the walk; the turn-end check through three harness protocols; on this pull request the page was rebuilt after every push | [tests.md](tests.md), [code-walkthrough.md](code-walkthrough.md) |
| R7 — published as an artifact, standalone HTML always | The committed page opens offline with no request and no error; the artifact is published from that file. **Not proved:** the description block written by the live service, and the artifact seen in a browser | [manual.md](manual.md) |
| R8 — a phase the work item can untick | The phase-selection row, the skip, and a work item frozen before the phase existed | [tests.md](tests.md) |
| R9 — a command anyone can run on its own | `the-loop walkthrough build` and `status` with and without a work item; the docs and parity tests | [tests.md](tests.md), [static-checks.md](static-checks.md) |
| Non-functional — build and gate time | 202,000 lines, 6,370 changed lines: build 2.4 s (limit 60 s), gate check 0.04 s (limit 2 s); one file of 2,000 functions: 0.6 s | [performance.md](performance.md) |
| Non-functional — installs without a compiler | CI installs from wheels only on four platforms and two Python versions | [install.md](install.md) |
| Security considerations — the eight abuse cases | 31 abuse tests and the browser cases pass; two security reads; the human sign-off is requested | [security-tests.md](security-tests.md), [security-review.md](security-review.md) |

## Open at the time of writing

- The named human security sign-off is requested on the pull request and not yet given.
- Follow-up after the release: run `the-loop walkthrough link issue-568` against the
  upgraded service, and view the artifact and the description block.
- Known limits, named in the reviewer briefing: the gate trusts the committed model
  and compares against the default branch only; a setting key that changes only its
  type gives no card; named secrets under 16 characters are not masked.
