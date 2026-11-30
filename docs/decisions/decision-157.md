<!-- Written per the `the-loop:writing` skill. -->

# Decision 157: the explainer page is removed, and the quizzes stay

- **Status:** accepted
- **Date:** 2026-11-30
- **Deciders:** MadaraUchiha-314 (authorized the work item and declared its phases),
  L-u-k-e (the issue), the-loop (the design)
- **Work item:** [issue-557](https://github.com/MadaraUchiha-314/the-loop/issues/557)
  (PR #558)
- **Spec:** [`docs/specs/issue-557/`](../specs/issue-557/)
- **Related:** [decision-143](decision-143.md) (who ticked a quiz box),
  [decision-152](decision-152.md) (the explainer experiments, now removed),
  [decision-158](decision-158.md) (the reviewer's reply)

## The short version

Issue-488 gave every work item an explainer page and a quiz, twice. People took the quiz
and skipped the page. The page is removed and the quiz is kept.

| | Before | After |
|---|---|---|
| What the agent writes | a page with Background, Intuition and Code, plus a quiz | a quiz |
| Where the teaching is | the prose | each question's `why` |
| Where it lives | a tab of the operator's artifact or doc | its own page, committed to the branch |
| Who it is for | the author | the author, and for the code quiz every reviewer |
| The `phase-selection` row | `explainer`, with two experiment rows | `quiz` |

## Context

The explainer cost a node's worth of generation on every work item, at two points. In
use, the quiz was the part that changed what a person understood: a wrong answer shows
the reader the gap at the moment they have it, and the `why` under it closes the gap.
The prose above the quiz was read by few.

Two more things were wrong with where the page lived. It was a tab of the spec-chain
artifact or doc, which belong to the operator's account, so a reviewer could not open
it. And nothing told a reviewer the code quiz existed beyond one line in the briefing.

## Decision

1. **No explainer prose is generated.** The two agent nodes write a quiz and nothing
   else. A question's `why` explains the concept behind the answer and what the tempting
   wrong option misunderstands.
2. **A quiz is always its own page.** It is committed under `docs/specs/<id>/quiz/`
   every time, after the redaction pass, and published as its own artifact when the
   harness can. It is never a tab. The committed copy is the one a reviewer opens.
3. **The names say quiz.** The row is `quiz`, the nodes are `spec-quiz-write` and
   `code-quiz-write`, the command is `/the-loop:quiz`, and the records are
   `evidence/spec-quiz.md` and `evidence/code-quiz.md`. `/the-loop:explain` has no alias.
4. **Old names are read, never rewritten.** The graph file declares what it renamed, and
   state is translated when it is read. A work item in flight keeps walking; a finished
   one keeps its files as they were.
5. **The slides and flashcards experiments are removed** with the page they extended.
6. **A quiz with no questions has no gate.** A `micro` quiz used to ask the author to
   attest to reading the page. With no page, the graph routes around the gate.
7. **The code quiz carries the spec questions as Part 1**, so a reviewer who was not
   there for the spec gets it with the change.

## Consequences

- A work item spends less generation on the two nodes, and what it produces is used.
- A reviewer with repository access can open the quiz. That needs a committed HTML file
  per quiz in the spec folder, which the repository now carries.
- The reader loses the walkthrough of the diff. The reviewer briefing's guided tour is
  what remains for that, and the `why` under each code question.
- The runtime gained a small, general mechanism: a graph can rename a node or a skip set
  without stranding the work items that started before.

## Alternatives considered

- **Keep the page and make it optional.** Rejected: an option nobody ticks is the same
  cost in code and documents for no reader.
- **Keep the old node ids and change only what they write.** Rejected: every state file,
  dashboard and document would go on saying "explainer" about a node that writes none.
- **Migrate the state files of existing work items.** Rejected: it rewrites committed
  files of finished work, which are a record of what happened.
