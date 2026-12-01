# Learning 022: A fix made during review is new code — the round after it must look at it

- **Date:** 2026-11-30
- **Source:** system-feedback
- **Work items:** issue-557

## What happened

Self-review round 1 found that the poller baselined a `the-loop quiz-taken` reply that
was already on a pull request at first sight. The fix added those replies to the set of
"pending" comments. That set also decides whether a first sight may spawn a session, so
the fix let any account keep a labelled work item from starting by commenting the
keyword on it. The fix had a passing test of its own.

Round 2 was told what each fix had changed and to probe it. It found the regression, and
found two more of round 1's eight fixes incomplete.

## Learning

- Give the next review round the list of fixes and ask it to **attack each one**, before
  it looks for anything new. A fix is the least-reviewed code in the pull request.
- Before reusing an existing set, flag or list for a new purpose, read every reader of
  it. "Pending comments" meant "not yet processed" to the fix and "do not spawn yet" to
  its other reader.
- When the round cap is reached and the last round still found new issues, say so in
  the review record and in the reviewer briefing. A capped loop is not a converged one.
