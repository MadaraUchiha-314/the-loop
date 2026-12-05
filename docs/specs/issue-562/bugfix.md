---
type: bugfix
phase: requirements-definition
workItem: "issue-562"
status: draft                # draft | in-review | approved
approvedBy: []
severity: medium             # low | medium | high | critical
collaborators: [engineer]
overrides: {}
---

# Bugfix spec: a pull request's comments go to the central Slack channel when its work item has a declared room

> Phase 1 of 3 for a bug (bugfix → design → tasks). Ticket:
> [#562](https://github.com/MadaraUchiha-314/the-loop/issues/562).

## The short version

A work item can declare a Slack room of its own. Updates about the work item are posted
there. Comments on a pull request that delivers the work item are not: they go to the
operator's central channel, in a separate thread. The people in the room miss the review
conversation of their own work item.

The fix: the Slack channel resolves a pull request to the work item that the-loop's own
records say it delivers, and posts in that work item's room. A message about a pull
request names the pull request and links to it.

It costs one move: a pull request that already has a thread in the central channel
leaves it, with a pointer to the room.

Check first: Requirement 3 (the pull request must not become a second owner of the room)
and Requirement 5 (where a reply typed in the room is delivered).

```mermaid
flowchart LR
    E["event that carries the ref<br/>of pull request P"] --> H{"which room?"}
    H -->|today| D["a declaration stored on P itself<br/>(there is never one)"]
    H -->|after the fix| O["a declaration stored on W,<br/>the work item P is bound to"]
    D --> C["central channel,<br/>a thread of its own"]
    O -->|W declared a room| R["W's room,<br/>message names and links P"]
    O -->|no declaration, or P bound to nothing| C
```

## Summary

An authorized user gives a work item a room with `the-loop add-channel slack@<room>`
(issue-375). From then on the-loop posts that work item's updates in the room. The
comments the-loop mirrors from a delivering pull request (`comment.human`,
`comment.agent`) are posted in `channels.slack.channel` instead.

The defect is easiest to see when the pull request is in a different repository from the
ticket. On poll ingress it also happens for a pull request in the ticket's own
repository.

## Steps to reproduce

1. Work item `acme/hub#764` is armed and running. An authorized user comments
   `the-loop add-channel slack@C0ROOM` on it. Its updates now appear in `C0ROOM`.
2. Its session opens `acme/service#281` in another repository and records it against the
   work item (`linkedBy: session`).
3. An authorized user comments on `acme/service#281`.
4. The session replies on `acme/service#281`.

## Expected vs actual

- **Expected:** the comments of steps 3 and 4 are posted in `C0ROOM`, each naming
  `acme/service#281` and linking to it.
- **Actual:** both are posted in the central channel, in a new thread for
  `acme/service#281`. `C0ROOM` shows neither.

## Root cause (confirmed by reading the code)

The Slack channel picks a room from the ref that the event carries. Its one resolver asks
for a declaration stored on exactly that ref, or on another casing of it. A declaration
is stored on the work item and never on a pull request. So a pull request's ref has no
declaration, and the resolver answers with the central channel.

Both ingresses publish a pull request's comment under the pull request's own ref:

| Ingress | The ref it publishes under |
|---|---|
| the poller | the polled item, which for a pull request is the pull request |
| the webhook router | the first work item the payload names. That is the linked issue only when the branch name or a closing keyword names one in the same repository. A pull request bound only by the session keeps its own ref |

Nothing between the publisher and the resolver maps a pull request to its owner. The
mapping exists: the dispatcher reads it from the session records and the pull-request
ledger of the portable record. Issue-560 closed the same gap for collaborator grants.

## Requirements

"Bound to W" below has the meaning issue-560 gave it: a record that the-loop itself wrote
says the pull request delivers work item W. The design names the records that count.
The session binding alone does not: a routed event writes one for any pull request
whose branch or body names W.

"W's room" means the Slack channel declared on W. "The central channel" means
`channels.slack.channel`.

### Requirement 1 — a bound pull request's events are posted in its work item's room

#### Acceptance criteria (EARS)

1.1 WHEN work item W has a declared Slack room and an event carries the ref of a pull
request bound to W THEN the system SHALL post that event in W's room.

1.2 Criterion 1.1 SHALL hold for `comment.human` and `comment.agent`, for each kind of
comment the-loop mirrors: a conversation comment, a review body, an inline review
comment and a reply to one.

1.3 Criterion 1.1 SHALL hold on poll ingress and on webhook ingress.

1.4 Criterion 1.1 SHALL hold whether the pull request is in W's repository or in another
repository.

1.5 Criterion 1.1 SHALL hold for every other event that carries a pull request's ref.
The design SHALL list those events. The list SHALL cover at least the session notes of a
pull request's own session (stall, ask, reminder), the gate messages of the inner loop
and the quiz banner. An event that the design excludes SHALL be named with its reason.

1.6 WHEN W's declaration is moved to another room or cleared THEN the next event of a
pull request bound to W SHALL be posted where W's own next event is posted.

1.7 The fix SHALL include a regression test that fails before the fix and passes after.
The test has a work item that declares a room and a session-linked pull request in
another repository. A human comment and an agent comment on the pull request, through
the poller and through the webhook router, are each posted in the room.

### Requirement 2 — nothing else changes

#### Acceptance criteria (EARS)

2.1 WHEN W has no declared room THEN the system SHALL post an event of a pull request
bound to W where it posts it today. The test of criterion 1.7, run without the
declaration, SHALL show this.

2.2 WHEN a pull request is bound to no work item THEN the system SHALL post its events
where it posts them today.

2.3 The system SHALL decide whether a pull request is bound to W only from records
the-loop wrote. A branch name, a title, a body or a closing reference SHALL NOT, through
this fix, send a pull request's events to a room.

2.4 An event that carries W's own ref SHALL be posted, placed and worded as it is today.

2.5 Channels other than Slack SHALL be unchanged, unless the design shows that one of
them resolves a room in the same way and has the same defect.

### Requirement 3 — the room still has one work item and one conversation

#### Acceptance criteria (EARS)

3.1 Posting an event of a pull request in W's room SHALL NOT store a declaration on the
pull request, and SHALL NOT change which work item the room is declared by.

3.2 WHEN a message arrives in W's room after an event of a bound pull request was posted
there, and no thread binding claims it, THEN the system SHALL attribute it to W, as it
does today.

3.3 Posting an event of a pull request in W's room SHALL NOT leave the inbound lookup
with two conversations in the room to choose between for a top-level message.

3.4 Every outbound step for one event SHALL use the same room: the post, the thread root,
the full text in the thread, an edit and an acknowledgement.

3.5 WHEN W ends and its declaration is cleared THEN no record made for a bound pull
request SHALL keep the room held.

### Requirement 4 — a message about a pull request says so

#### Acceptance criteria (EARS)

4.1 WHEN the system posts an event of a pull request in W's room THEN the message SHALL
name the pull request, as repository and number, and SHALL link to the pull request.

4.2 The link SHALL open the pull request or the comment on it, never the ticket.

### Requirement 5 — a reply in the room reaches the right session

#### Acceptance criteria (EARS)

5.1 WHEN a person replies in W's room in the thread of a message about pull request P,
and P has a session of its own, THEN the system SHALL deliver the reply to P's session.

5.2 WHEN P has no session of its own THEN the system SHALL deliver that reply to W's
session, and the delivery SHALL say which pull request the reply was made under.

5.3 Who may speak in the room, and which messages count as addressed to the-loop
(issue-389), SHALL be decided as today. This fix SHALL NOT make any message input that
is not input today.

5.4 The system SHALL choose the session from the-loop's own records of the thread and of
the binding, never from the text of the reply.

### Requirement 6 — a conversation that moves says where it went

#### Acceptance criteria (EARS)

6.1 WHEN a pull request bound to W has a thread in the central channel and its next
event is posted in W's room THEN the system SHALL post one message in the old thread
that says where the conversation went.

6.2 The system SHALL post that message once for each pull request, not once for each
event.

6.3 WHEN that message cannot be posted THEN the system SHALL still post the event in W's
room.

### Requirement 7 — the rule is documented

#### Acceptance criteria (EARS)

7.1 `docs/capabilities/channels.md` SHALL state the rule of Requirements 1 to 6 and
carry a history row for this work item.

## Security considerations

This fix changes where the-loop posts text, and which session hears a reply. It adds no
new input and grants nobody anything.

**Actors and trust.** An authorized user is trusted. Anyone else who can open a pull
request or comment on one is untrusted, and so is the metadata they write: branch name,
title, body, closing references. The members of a declared room are the audience of what
is posted there. They are not all authorized users.

**Trust boundaries.** There are two. Outbound: a comment's text leaves GitHub and enters
a Slack room. The fix changes which room. Inbound: a reply in the room becomes input for
a session. The fix changes which session, for replies under a pull request's message.

**Abuse cases.**

| # | Abuse case | Required response |
|---|---|---|
| S1 | A stranger opens a pull request whose branch or body names W, to have its comments posted in W's room | WHEN the pull request is not bound to W THEN the system SHALL NOT post its events in W's room because of this fix (2.3) |
| S2 | A pull request bound to work item V, to reach the room of W | The system SHALL post in the room of the work item the pull request is bound to, and no other (1.1) |
| S3 | A pull request's events are used to take over a room: after them, messages in the room are attributed to the pull request, or to nothing | The room's work item SHALL stay W (3.1 to 3.3) |
| S4 | A room member who is not authorized replies under a pull request's message to direct that pull request's session | Authorization SHALL be decided as today (5.3). The fix changes the destination of an accepted reply, never whether it is accepted |
| S5 | A reply's text names another pull request or work item to redirect itself | The session SHALL be chosen from the-loop's records only (5.4) |
| S6 | A comment from a pull request in a private repository is posted where people without access to that repository read it | Accepted and documented. The room is declared by an authorized user for W, and the pull request is bound to W by the-loop. Today the same text goes to the central channel, which every work item shares |

**Fail closed.** An owner that cannot be resolved, a record that cannot be read and a ref
that cannot be parsed each leave the event where it goes today: the central channel. An
event SHALL NOT be dropped, and SHALL NOT be posted in a room, because a lookup failed.

**Sensitive data.** None is added. No new text is mirrored; the same text goes to a
different room. No secret or token is involved.

## Out of scope

- **Which session hears a pull request's GitHub events.** Routing from GitHub to a
  session is unchanged. Only the Slack room, and the session a Slack reply reaches, are
  in scope.
- **Changing the ref an ingress publishes under.** The fix resolves the owner at the room
  resolver, as the ticket asks. Whether an ingress should publish under another ref is a
  design question, not a requirement.
- **A room for a pull request.** A pull request cannot declare a room. One room per work
  item stays the rule.
- **Moving old messages.** Messages already in the central thread stay there. Only the
  pointer of Requirement 6 is added.
- **Mirroring more comments.** Which comments are mirrored, and from whom, is unchanged.

## Open questions

None blocks the design. Three points are decided here because each is reversible. A
reviewer who disagrees should say so on the pull request.

1. **Replies go to the pull request's own session when it has one** (Requirement 5).
   The ticket leaves this to the design and names this option. The other option is
   always W's session. It is simpler, but a per-pull-request session would then not hear
   answers to its own questions.
2. **A claim alone does not move a pull request's events** (criterion 2.3). The webhook
   router already publishes a same-repository pull request under the issue that its
   branch names, and that behaviour is not removed here. The owner lookup this fix adds
   uses the-loop's records only, as issue-560 does.
3. **Other events follow the same rule** (criterion 1.5). The ticket asks the design to
   check them. The requirement makes the rule the default and makes each exception
   explicit.
