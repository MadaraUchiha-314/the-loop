<!-- the-loop PR briefing (R10). This IS the PR description / top-comment. Produced
     before requesting human review — a required item of the ready-to-ship gate. Keep it
     condensed and prioritized; educating the reviewer is mandatory, not optional. -->

<!-- Written per the `the-loop:writing` skill: front-load each section's
     conclusion, draw it rather than describe it (3+ named parts -> a mermaid
     diagram), and keep the formal registers formal (EARS, abuse cases,
     RFC-2119, API contracts, schema descriptions). No length limit — length
     follows the change; the test is whether a sentence can come out without
     losing information. A gated section stays even when it is empty. -->

<!-- STOP HERE when the work item ran the code walkthrough (issue-568): the page is the
     briefing. Do not write this document. Instead:

     1. Put the briefing in the walkthrough's notes file, `briefing`: the card, the
        review-effort score and its reason, the key decisions, links to the evidence
        records and the open questions. The page shows them on the first stop of the
        pull request's tab. The card and the score are required.
     2. Run `the-loop walkthrough build <id>` until it exits 0, then commit and push.
     3. Run `the-loop walkthrough link <id> [--url <artifact address>]`. It puts one
        block at the top of the description: the link, the committed page's path, the
        card and the score. Write no guided tour and no change map: the page's stops
        and its diagram replace them.

     Keep the rest of the description as it is (the quiz banner block included). Use
     the template below only for a work item that did not run the walkthrough. -->

# <PR title> — reviewer briefing

## The short version

<!-- The card: what this PR does, why, and what to check. About 120 words is the
     guide, not a limit. -->

**This PR's spec:** [`docs/specs/<key>/pr-<n>/`](<link to the folder in this PR's branch>)
— what this pull request delivers of <work item ref>. (Drop this line when the work item
has a single pull request: its `pr-spec.json` records `required: false`.)

What this PR does and why, in a few plain sentences.

<!-- the-loop:quiz-banner -->
> 🎓 The code quiz for this change is announced here, with who has taken it. the-loop
> writes this block when the `code-quiz` gate posts the quiz: leave both markers in place.
<!-- /the-loop:quiz-banner -->

<!-- The block above is the-loop's (issue-557). Keep its two marker lines exactly where
     they are, after the short version and before the guided tour, and write nothing
     between them: the-loop replaces what is there with the quiz's links and the table of
     who has taken it. Drop the whole block, markers included, when the work item
     declared the `quiz` row away or the code quiz is `micro` (no questions).

     If the-loop could not edit this description, it keeps the table in one comment of
     its own. Then open the reviewer briefing with: "🎓 Take the code quiz before you
     review — see the-loop's quiz comment on this pull request for the links and who has
     taken it." -->

## Review effort

**<1–5>** — one line on why. 1 is a few minutes (a doc fix, a one-file change); 5 is
hours (a new subsystem, a migration, a security boundary).

## Guided tour

Stops in the order to read them, so a reviewer of AI-authored work sees the riskiest
change first. Each stop links a file and line in the diff, with one sentence on why it
matters.

1. [`<path>:<line>`](<link to the line in the PR diff>) — what to check here.
2. [`<path>:<line>`](<link>) — …
3. [`<path>:<line>`](<link>) — lower risk; skim.

## What changed (map)

```mermaid
%% A diagram of the change — components touched, or commit-by-commit evolution.
flowchart TD
  A[area] --> B[area]
```

## Key decisions & why (education)

The low-level calls the harness made, so the reviewer learns the design, not just the diff.

- **<decision>** — why; trade-off; link to `docs/decisions/decision-<nnn>.md`.

## Evidence

Tests / checks / screenshots proving the acceptance criteria are met (e.g. CI green,
`pre-commit` output, live smoke test).

## Open questions for the reviewer

Anything the reviewer must decide or is explicitly being asked to confirm.
