---
type: evidence
workItem: issue-557
---

# Documentation: quiz only

> The `capability-docs` node's proof, for both sections.

## Capability docs

| Capability doc | What changed | History row |
|----------------|--------------|-------------|
| [`process-graph.md`](../../../capabilities/process-graph.md) | The `explainer` row and experiments bullets are replaced by the `quiz` row. New bullets: the quiz-writing nodes and their exit checks, the `micro` bypass, the quiz banner, and renamed names read from old state. The quiz-gate bullet no longer describes an explainer or a read-only box | issue-557 |
| [`spec-workflow.md`](../../../capabilities/spec-workflow.md) | The explainer bullets are replaced: a quiz is its own page, committed and published as its own artifact, never a tab. New bullets for the two-part code quiz and for the banner | issue-557 |
| [`webhook-triggers.md`](../../../capabilities/webhook-triggers.md) | New section *The open keyword and the quiz banner*: `quiz-taken` on both ingresses, what the dispatcher records and refuses, the reviewer-change bell, and the drop of the-loop's own banner edit | issue-557 |

## Documentation

| Document | What changed |
|----------|--------------|
| `README.md` | "Understanding is checked" now describes two quizzes, the committed page, and the reviewer's `the-loop quiz-taken` |
| `skills/the-loop/SKILL.md` | The explainer principle is replaced by "Quiz the author, and the reviewers". The reference list and the command list name `quiz`. The Claude-doc principle says a quiz is never a tab |
| `skills/the-loop/reference/quiz.md` | New, replacing `reference/explainer.md`: the two nodes, the depth ladder, the quiz rules with the richer `why`, the two-part code quiz, filling the template, publishing, and the banner |
| `skills/the-loop/reference/workflow.md` | § The quizzes replaces § The explainer and the quizzes. § Diagrams in a rich view moved here from the removed reference. The Claude-doc rule 2 says a quiz is never a tab |
| `commands/quiz.md` | New, replacing `commands/explain.md` |
| `skills/the-loop/templates/quiz.html` | New, replacing `templates/explainer.html` |
| `skills/the-loop/templates/evidence/spec-quiz.md`, `code-quiz.md` | New, replacing `spec-explainer.md` and `explainer.md` |
| `skills/the-loop/templates/pr-briefing.md` | The banner's two markers replace the "Start here: the explainer" line |
| `skills/the-loop/templates/cli-config.yaml` | The `quiz-taken` keyword, with what it can and cannot do |
| `docs/reference/commands.md` | `/the-loop:quiz` replaces `/the-loop:explain` |
| `docs/cli/commands/graph.md` | The `quiz` row, the `micro` note in `check`, and the old names still read |
| `docs/cli/state.md` | New `quizTaken` section of the portable record; `explainerExperiments` removed |
| `docs/config/cli/routing-options.md` | New `control.keywords.quiz-taken` |
| `docs/.vitepress/config.mts` | The site's reference link is "Quizzes" |
| `docs/decisions/decision-157.md`, `decision-158.md`, `decisions.md` | Why the explainer page was removed; why a reviewer's reply needs no authorization and what it can never do |

Not changed, on purpose: the spec and evidence files of earlier work items, and
`docs/learnings/learning-008.md`, which describe the explainer as it was.
