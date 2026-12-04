<!-- Written per the `the-loop:writing` skill. -->

# Decision 159: a collaborator grant follows the explicit link, not the claim

- **Status:** accepted
- **Date:** 2026-12-04
- **Deciders:** MadaraUchiha-314 (filed the issue, authorized the work item and declared
  its phases), the-loop (the design)
- **Work item:** [issue-560](https://github.com/MadaraUchiha-314/the-loop/issues/560)
  (PR #561)
- **Spec:** [`docs/specs/issue-560/`](../specs/issue-560/), § Security considerations
  and § Security design
- **Related:** [decision-102](decision-102.md) (work-item collaborators; this refines its
  point 5), [decision-023](decision-023.md) (the authorized-actor guard), issue-370 (one
  writer for a work item's pull-request list)

## The short version

A work-item collaborator's grant covers the work item and the pull requests it
**delivers**. "Delivers" now means one thing: the work item's checked-in state lists the
pull request with `linkedBy: session`, the row `the-loop sessions link-pr` writes.

Before, the grant covered whatever refs an event's own metadata named. That failed in
both directions. A pull request in another repository never named its work item, so the
grant did not reach it. A pull request anyone opened with an `issue-<n>` branch did name
it, so the grant reached a pull request nobody had linked.

## Context

Decision-102 confined a grant with one rule: membership is asked only about the refs the
event itself named. The rule was chosen so that scope needed no second notion to keep in
sync with the router's linkage.

Issue-560 showed the cost. The router's linkage answers "whose conversation hears this
event?". It reads the branch name, the body and the closing references. For a pull
request in another repository those name nothing useful: the `issue-<n>` convention
supplies a number only, which resolves in the pull request's own repository. The
collaborator's comment was marked seen and dropped, with no event.

The ticket proposed adding the owner the poller already resolves. That owner comes from
the session registry, and the registry has two writers. One is the explicit link. The
other records a binding whenever an event on a pull request routes to a live session.
A CI event carries no person, so it passes the actor check. A stranger's pull request
with the right branch name is therefore bound in the registry as soon as CI runs on it.

## Decision

1. **One check, three callers.** The router, the poller and the dispatcher's spawn seam
   ask one grant-scope check. An ingress that admitted a collaborator the spawn seam did
   not recognise would have the spawn seam treat that person as authorized.
2. **For a pull request, two rosters are asked and no others:** the pull request's own,
   and that of the work item proven to deliver it. Refs that only the branch, the body
   or a closing reference supplied are not asked.
3. **The proof is the work item's checked-in state.** A `pullRequests` row with
   `linkedBy: session` that is not the work item itself. Issue-370 gave that list one
   writer, the explicit link.
4. **The session registry is an index, not proof.** It names the candidate work item in
   one read. The state must confirm it.
5. **An event accepted on a grant is narrowed to the refs the grant covers.** An event
   is delivered to every session one of its refs resolves to, so without this a grant
   on one work item would reach any other the pull request's description names. (Found
   by the critic round.)
6. **Every failure answers "not a collaborator":** no login, no live work item, an
   unreadable registry or state, a foreign checkout, a disabled graph.
7. **An event that is not on a pull request is judged as before.**
8. **A refusal by the poller is an event.** `poll.comment_dropped` carries the work
   item, the comment id, the author, the reason and the provider, and never the body.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Pass the poller's resolved owner to the roster check (the ticket's proposal) | The owner comes from the registry binding and from the poll ledger filed under it. Both inherit the routing writer, so a claim would still carry a grant |
| A provenance flag on the registry binding | Sound, but it adds a persisted field, and every pull request linked before the upgrade would lose its grant until it was linked again. The state row already exists for pull requests in flight |
| Resolve a cross-repository reference from the branch or body | It widens a grant from text anyone who can open a pull request can write |
| Keep asking the event's refs as well | That keeps the claim-only reach, which the issue's acceptance criteria rule out |

## Consequences

- A collaborator's comment, review or inline review comment on a linked pull request is
  delivered in any repository, on both ingress paths.
- A pull request that is in the work item's own repository, names it by branch or body
  and was never linked **no longer** carries the grant. An authorized person links it
  with `the-loop sessions link-pr` to extend the grant.
- A deployment that disables the graph writes no work-item state, so a grant there
  covers the work item only.
- A comment refused before a grant is not replayed after it. The new event makes the
  refusal visible, and the person posts again.
- Under per-pull-request sessions, a collaborator's comment can be the first event
  delivered to a linked pull request's own conversation. That was already true for a
  pull request in the work item's repository; starting the **work item** stays refused.
