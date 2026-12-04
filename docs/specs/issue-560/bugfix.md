---
type: bugfix
phase: requirements-definition
workItem: "issue-560"
status: draft                # draft | in-review | approved
approvedBy: []
severity: medium             # low | medium | high | critical
collaborators: [engineer]
overrides: {}
---

# Bugfix spec: a collaborator's comment on a cross-repository pull request is silently dropped

> Phase 1 of 3 for a bug (bugfix → design → tasks). Ticket:
> [#560](https://github.com/MadaraUchiha-314/the-loop/issues/560).

## The short version

A work-item collaborator's comment is dropped when it is made on a pull request in a
different repository from the work item. The pull request is bound to the work item, but
the collaborator check never looks at the work item's roster. The drop leaves no event,
so the operator cannot see it.

The fix has two parts. The collaborator check also asks the roster of the work item that
**the-loop's own records** say the pull request delivers. Every comment refused for its
author leaves one event.

It costs one existing behaviour: a pull request that only *claims* a work item, through
its branch name or body, no longer carries the grant.

Check first: Requirement 2 (the claim-only pull request) and abuse case S3 (a
collaborator's comment must never start a session).

```mermaid
flowchart LR
    C["comment by a collaborator<br/>on pull request P"] --> Q{"which rosters<br/>are asked?"}
    Q -->|today| E["refs read from P's own metadata<br/>(branch, body, closing refs)"]
    Q -->|after the fix| O["P itself, and the work item<br/>the-loop recorded P as delivering"]
    E -->|"P in another repository:<br/>owner is not among them"| D["dropped, no event"]
    O --> F["forwarded to the session"]
```

## Summary

An authorized user grants a person collaborator status on a work item with
`the-loop add-collaborator`. The grant is meant to cover the work item and its pull
requests (issue-307, R3.7). It does cover a pull request in the work item's own
repository. It does not cover a pull request in another repository, even one the-loop
opened for the work item and recorded with `sessions link-pr`.

The collaborator's comment there is marked as seen and never delivered. Nothing is
logged. Because the comment is now marked as seen, a later grant does not bring it back.

Seen on 21.0.0 with poll ingress. The two webhook call sites pass the same kind of refs,
so they are expected to behave the same way. That is not yet tested; the design phase
confirms it.

## Steps to reproduce

1. Work item `acme/hub#764` is armed and running. Its session opens `acme/hub#765` in the
   same repository and `acme/service#281` in another repository, with head branch
   `loop/issue-764-service`. Both are recorded against the work item.
2. An authorized user comments `the-loop add-collaborator @dana` on `acme/hub#764`.
3. `dana` comments on `acme/hub#764`. It is forwarded.
4. `dana` comments on `acme/hub#765`. It is forwarded.
5. `dana` posts an inline review comment on `acme/service#281`. It is **not** forwarded.
   The comment id is in that pull request's `seenComments`, and `events.jsonl` has no
   line for it.
6. An authorized user comments on `acme/service#281`. It is forwarded to the session of
   `acme/hub#764`.

## Expected vs actual

- **Expected:** step 5 is forwarded, as steps 3 and 4 are. A refused comment leaves an
  event that names who was refused and why.
- **Actual:** step 5 is dropped with no log line and no event.

## Root cause (confirmed by reading the code)

The collaborator check is given only the refs that the event's own metadata names. For
the pull request in step 5 those are `acme/service#764` (the `issue-764` branch
convention, resolved in the pull request's own repository) and `acme/service#281` (the
pull request itself). Neither holds the roster. The roster is on `acme/hub#764`.

The owner is known at that moment. The poller resolves the pull request to
`acme/hub#764` a few lines earlier, from the session binding and the portable ledger,
to file the pull request's poll state. That result is not passed to the collaborator
check.

The same-repository pull request works by accident: the branch convention happens to
resolve to the right repository there.

Three places ask the roster with event-derived refs only:

| Call site | What it decides |
|---|---|
| the poller, per comment | whether a polled comment is delivered |
| the webhook router | whether a webhook event from this actor is accepted |
| the dispatcher's spawn seam | whether the actor is "a collaborator only", who may not start a session |

The second defect is separate. The poller's refusal branch resolves the comment and
continues. It emits nothing, where the webhook router emits `routing.dropped` for the
same refusal.

## Requirements

"Bound to W" below means: a record that the-loop itself wrote says the pull request
delivers work item W. Today those records are the session binding and the pull-request
ledger in W's portable record. A branch name, a body or a closing reference is not such a
record: anyone who can open a pull request can write them.

### Requirement 1 — a grant reaches every pull request bound to its work item

#### Acceptance criteria (EARS)

1.1 WHEN a collaborator granted on work item W comments on a pull request bound to W
THEN the system SHALL deliver the comment as it delivers the same person's comment on W,
whichever repository the pull request is in.

1.2 Criterion 1.1 SHALL hold for each kind of comment the-loop reads on a pull request:
a conversation comment, a review body and an inline review comment.

1.3 Criterion 1.1 SHALL hold on poll ingress and on webhook ingress.

1.4 WHEN the collaborator's grant on W is revoked THEN the system SHALL refuse that
person's next comment on every pull request bound to W.

1.5 The fix SHALL include a regression test that fails before the fix and passes after:
work item in repository A, bound pull request in repository B with an `issue-<n>` head
branch and no closing reference, and a collaborator's comment on the pull request is
forwarded.

### Requirement 2 — a claim is not a binding

#### Acceptance criteria (EARS)

2.1 WHEN a pull request names W only through its branch name, its body or a closing
reference, and is not bound to W, THEN the system SHALL NOT deliver a comment there on
the strength of a grant on W.

2.2 The system SHALL decide whether a pull request is bound to W only from records
the-loop wrote. No act by a person outside `routing.authorizedUsers` SHALL create or
widen a binding that the collaborator check then relies on.

2.3 A grant on W SHALL NOT reach any work item other than W, nor a pull request bound to
another work item.

2.4 WHEN the binding records cannot be read THEN the system SHALL treat the pull request
as not bound.

### Requirement 3 — what a grant buys does not change

#### Acceptance criteria (EARS)

3.1 WHEN a collaborator's comment on a pull request bound to W arrives and W has no live
session THEN the system SHALL NOT start one for it.

3.2 WHEN a collaborator's comment on a pull request bound to W carries a control command
THEN the system SHALL refuse the command and SHALL NOT forward the comment.

3.3 Every place that asks "is this actor a collaborator here?" SHALL get the same answer
for the same actor and the same pull request.

3.4 Nothing an authorized user can do today SHALL change, and a comment on a work item
itself SHALL be judged as it is today.

### Requirement 4 — a refusal is visible

#### Acceptance criteria (EARS)

4.1 WHEN the poller refuses a comment because of its author THEN the system SHALL emit
exactly one event for that comment, carrying the work item, the comment id, the actor
and the reason.

4.2 The event SHALL NOT carry the comment's body.

4.3 WHEN the poller sets aside one of the-loop's own comments THEN the system SHALL NOT
emit that event, because the comment was not refused for its author.

4.4 Criterion 4.1 SHALL hold for every provider the poller reads, not only GitHub.

## Security considerations

This change moves an authorization boundary, so it is the part to review hardest. It
widens the set of rosters asked about a comment from "the refs the event names" to "those
refs and the recorded owner". It narrows the same set in one place: a claim alone stops
counting (Requirement 2).

**Actors and trust.** An authorized user is trusted. A collaborator is trusted to be
*input* on one work item and nothing more. Anyone else who can comment or open a pull
request is untrusted, and so is every piece of pull-request metadata they can write:
branch name, title, body, closing references.

**Trust boundary.** The boundary is the step from a comment to a session's input. What
crosses it is decided by two lists (`routing.authorizedUsers`, the work item's roster)
and, after this change, by which work item a pull request is bound to. So the binding
records become part of the boundary. They are files the-loop writes; the portable record
is a tracked file, with the same trust as the roster stored beside it (issue-307, A7).

**Abuse cases.**

| # | Abuse case | Required response |
|---|---|---|
| S1 | A stranger opens a pull request whose branch or body names W, to borrow W's roster for comments made there | WHEN the pull request is not bound to W THEN the system SHALL NOT consult W's roster for it (2.1) |
| S2 | A collaborator on W comments on a pull request bound to another work item V, or on V itself | The system SHALL refuse the comment (2.3) |
| S3 | A collaborator comments on a bound pull request while W has no session, to start one | The system SHALL NOT spawn (3.1). The spawn seam must recognise the actor as a collaborator through the same owner lookup, or it would treat them as authorized |
| S4 | A collaborator types `the-loop start`, `cleanup` or `execute` on a bound pull request | The system SHALL refuse it and not forward it (3.2) |
| S5 | A person outside `authorizedUsers` causes a binding to be written, then uses it | The system SHALL NOT let such an act create a binding the check relies on (2.2) |
| S6 | A hostile comment body or login reaches the event log through the new event | The event SHALL carry the actor and ids only, never the body (4.2) |
| S7 | A stranger floods a watched thread to flood the event log | One event per refused comment, never one per poll cycle (4.1). The volume is bounded by the comments GitHub accepted |

**Fail closed.** An owner that cannot be resolved, a record that cannot be read, a ref
that cannot be parsed and an actor with no login each grant nothing (2.4). The event of
Requirement 4 is observability only: a failure to emit it SHALL NOT turn a refusal into a
delivery.

**Sensitive data.** None is added. The roster already stores logins; the new event names
one login, as `routing.dropped` and `control.rejected` already do.

## Out of scope

- **Re-delivering comments refused before a grant** (the ticket's optional item 3). A
  grant vouches for a person from the moment it is made; replaying what they wrote before
  it is a decision the authorized user did not take. With Requirement 4 the operator can
  now see the refusal and ask the person to post again.
- **Resolving a cross-repository reference from a branch name or body.** That would widen
  a grant from metadata anyone can author, which Requirement 2 forbids.
- **Routing changes.** Which session hears a pull request's events is unchanged; only
  the collaborator question changes.
- **Rosters on other trackers.** A roster holds GitHub logins and grants nothing on Jira,
  as today.

## Open questions

None blocks the design. Two points are decided here and stated on the ticket, because
both are reversible:

1. **Requirement 2 removes a behaviour that works today.** A pull request in W's own
   repository that is not bound to W, and names it only by branch or body, carries the
   grant today. After the fix it does not. The ticket's acceptance criteria ask for this.
   A pull request the-loop opens is always bound, so the loop's own deliveries are not
   affected.
2. **Which records count as a binding** is for the design to settle against criterion
   2.2. The session registry has more than one writer, and one of them records a binding
   from the router's linkage when an event is delivered. The design must show that no
   unauthorized act can reach that writer, or exclude its records from the check.
