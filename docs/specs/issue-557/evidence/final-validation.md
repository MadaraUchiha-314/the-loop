---
type: evidence
workItem: issue-557
---

# Final validation: quiz only

> Summarised from `testing-plan.md` § Verification results, mapped onto the acceptance
> criteria of [issue #557](https://github.com/MadaraUchiha-314/the-loop/issues/557).

## Final validation evidence

| Acceptance criterion | How it was proved | Where |
|----------------------|-------------------|-------|
| Phase selection shows a `quiz` row, ticked by default, and no `explainer`, slides or flashcards rows. Unticking it skips the four quiz nodes under the token `quiz`. A frozen `explainer` selection still resolves | Selection tests and the regenerated golden checklists; the rename tests load state frozen with `explainer` and resolve four skips under `quiz` with the original declarer | [`unit.md`](unit.md) § T1, § T6, § T10 |
| No explainer prose is generated at either node. Each quiz is a standalone HTML page, published as its own artifact and committed to the branch | The template holds one JSON block and no prose section; `quiz-published` blocks a node without the committed page; the command and reference say commit always and artifact when possible, never a tab | [`ui/check.md`](ui/check.md), [`unit.md`](unit.md) § T1 |
| The spec quiz blocks `tasks-breakdown` until an authorized user ticks the author's checkbox. A spec change after posting routes back (`stale`) | The `quiz-gates` end-to-end scenario: a refused tick, a stale spec, an authorized pass | [`e2e.md`](e2e.md) |
| The code quiz blocks requesting review until the author's checkbox is ticked | The `happy-path` scenario walks `code-quiz`; the gate tests pass only on an authorized tick | [`e2e.md`](e2e.md), [`integration.md`](integration.md) |
| The PR description shows the quiz banner near the top, before the guided tour, with a who-has-taken-it table. The table updates on the author's tick, on each reviewer's reply, and on reviewer request and removal | Gate tests place the banner after the short version and before the tour and mark the author row on the tick; reply tests add the reviewer; reviewer-change tests on both ingresses | [`integration.md`](integration.md), [`banner.png`](banner.png) |
| A reviewer's `the-loop quiz-taken` reply is recorded and shown, gates nothing, and needs no the-loop authorization | *A reviewer who is not authorized is recorded and gates nothing*, with the graph never consulted; nine abuse cases each with a negative test | [`integration.md`](integration.md), [`security-tests.md`](security-tests.md) |
| The code quiz page has Part 1 and Part 2. Part 1 carries the note telling the author they can skip it, and is left out when there was no spec quiz | The page check in four forms: one list, two parts with the skip note and link, two parts with the spec-changed note and no link | [`ui/check.md`](ui/check.md) |
| `micro` changes still pass without a quiz | Unit walks and the new `quiz-micro` scenario: the pointer leaves on `micro`, no comment is posted, `check` shows *no quiz (micro)* | [`e2e.md`](e2e.md), [`unit.md`](unit.md) § T1 |
| The `quiz-gates` and `happy-path` scenarios, `test_quiz*.py`, `test_selection_*.py` and `test_explainer_experiments*.py` are updated or removed to match | The scenario and test files are rewritten, the two experiment test files are deleted, and the whole suite passes | [`checks.md`](checks.md) |

Two things were not proved by running them against GitHub, as planned: the five new
GitHub operations and the reply path ran against in-memory fakes. The first real banner
will be written the first time a work item with the `quiz` row ticked reaches `code-quiz`
on a deployment running this version.
