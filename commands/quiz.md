---
description: Write and publish the quiz for a work item — the spec quiz at `spec-quiz-write`, the two-part code quiz at `code-quiz-write`.
argument-hint: "<ticket-id | spec-dir> (e.g. 42 | issue-42 | docs/specs/issue-42)"
allowed-tools: Read, Write, Edit, Bash, Glob, Grep
---

# the-loop: quiz `$ARGUMENTS`

Write the quiz that checks this work item is understood (issue-488, quiz-only since
issue-557). It is a slice of `/the-loop:work-on`, run at two nodes of the outer loop.

**Read `${CLAUDE_PLUGIN_ROOT}/skills/the-loop/reference/quiz.md` first.** It has the
depth ladder, the quiz rules, the two-part code quiz and publishing. This command is
only the procedure.

## Steps

1. **Locate the work item.** Resolve `$ARGUMENTS` to `docs/specs/<id>/` and read
   `work-item-state.json`'s `currentNode`:
   - `spec-quiz-write`: write the **spec quiz**. The subject is `requirements.md` (or
     `bugfix.md`), `design.md` and `testing-plan.md`. Include no code-level detail
     unless `design.md` itself has it.
   - `code-quiz-write`: write the **code quiz**. Part 2 is about the diff against the
     default branch, grounded in the spec: read the code around each hunk, and the
     tests, config and data models the change relies on. Part 1 is the spec quiz's
     questions.
   - Any other node: stop and say so. This command runs only at those two.

2. **Classify the depth** (`micro` / `standard` / `deep`) by the mental-model delta,
   never by line count, and write the questions: 0, 3 or 5.
   - **Each `why` teaches:** the concept behind the answer, and what the tempting wrong
     option misunderstands.
   - **Before publishing:** check every question against the quiz rules.
   - **No questions at all:** write the record with `Depth` `micro` and `Location`
     `none`, skip steps 3–5, and go to step 6. The graph routes around the quiz gate.

3. **At `code-quiz-write`, settle Part 1:**
   - The spec quiz was skipped, never offered or `micro`: no Part 1.
   - No spec file changed since `evidence/spec-quiz.md` was committed: copy the
     questions from `quiz/spec-quiz.html`, with `"origin": "carried"`.
   - A spec file changed since then: write new spec-level questions from the current
     spec, with `"origin": "regenerated"`.

4. **Fill the template**
   `${CLAUDE_PLUGIN_ROOT}/skills/the-loop/templates/quiz.html`: the header's
   placeholders and the one JSON block. Add no HTML of your own. Write every `<` inside
   the block as `\u003c`.

5. **Publish, in two places:**
   - Run the evidence redaction pass over the page, then commit it as
     `docs/specs/<id>/quiz/spec-quiz.html` or `docs/specs/<id>/quiz/code-quiz.html`, and
     push. Always.
   - With an artifact tool, also publish the same file as its own artifact, titled
     `<id>: spec quiz` or `<id>: code quiz`. Republish a rewritten quiz to the same URL.
   - Never as a tab of the spec-chain artifact or doc.

6. **Write the record** from
   `${CLAUDE_PLUGIN_ROOT}/skills/the-loop/templates/evidence/`:
   - **Which record:** `spec-quiz.md` at `spec-quiz-write`, `code-quiz.md` at
     `code-quiz-write`.
   - **What it holds:** the depth, the question count, the **Location** (the committed
     page's GitHub blob URL), the **Artifact** URL or `none`, and for the code quiz
     whether Part 1 was `carried over`, `regenerated` or `none`.
   - Commit it, after the page.

7. **Hand over:** run `the-loop graph complete <id>`. The next human node posts the
   checkbox comment and waits for the author; for the code quiz, the-loop also puts the
   banner and its table in each pull request description. **Never tick the box, post
   the attestation line or reply `the-loop quiz-taken` yourself.**
