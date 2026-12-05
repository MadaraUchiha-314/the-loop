---
type: design
phase: design
workItem: "issue-562"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Design: a pull request's events are posted in its work item's declared room

> Phase 2 of 3 (bugfix → design → tasks). Derives from
> [`bugfix.md`](bugfix.md), and is reviewed with `testing-plan.md`.

## The short version

An event keeps the ref it was published under. The channel now reads two things from
that ref. The **subject** is the ref itself: the pull request. The **room owner** is the
work item whose declared room the event belongs in. For a bound pull request the room
owner is its work item; for everything else the two are the same.

The room and the conversation come from the room owner. The label, the link, the
delivery memory and the session a reply reaches come from the subject. So the pull
request never gets a declaration or a conversation of its own in the room.

It costs one new local map (which room message is about which pull request) and one
lookup per post, made only on an instance that has at least one declared room.

Start at *Architecture*, then the abuse-case table in *Security design*.

```mermaid
flowchart LR
    E["event<br/>ref = pull request P"] --> R["room-owner lookup<br/>(one place)"]
    R -->|"P bound to W,<br/>W declared a room"| W["room owner = W"]
    R -->|otherwise| S["room owner = P<br/>(today's behaviour)"]
    W --> C["W's conversation:<br/>the room"]
    C --> M["top-level message,<br/>labelled with P"]
    M --> T["message → P<br/>remembered locally"]
    T -.->|"reply in that<br/>message's thread"| PS["P's session,<br/>else W's"]
```

## Interfaces

- **CLI:** No change.
- **Configuration:** No change. No key is added.
- **API and schema:** No change to the event catalogue. Events keep the ref they carry
  today, on the bus, in the ledger and in the event log.
- **Persisted formats:** two changes.
  - The Slack channel's local state file gains one map: a room message that is about a
    pull request, to that pull request's ref. It is local and bounded, like the delivery
    memory beside it. A lost entry sends a reply to the work item's session, which is
    today's behaviour.
  - When a pull request's conversation leaves the central channel, its Slack binding is
    removed from the portable record. No new section is written.
- **User-visible behaviour:**
  - In a declared room, a message about a bound pull request is a top-level message, as
    the work item's own messages are. It opens with a label that names the pull request
    as `<owner>/<repo>#<n>` and links to it. *Open on GitHub* opens the comment or the
    pull request, as today.
  - The first time a pull request with a central thread posts in the room, the old
    thread gets one message saying where the conversation went: the room of the work
    item the pull request delivers.
  - A reply in the thread of a labelled message reaches the pull request's own session
    when it has one, else the work item's session. The delivery names the pull request
    in both cases. The reply is recorded on the pull request, as a reply in the pull
    request's central thread is today.
  - Without a declared room, and for a pull request bound to nothing, nothing changes.

## Architecture

### One lookup answers "whose room?"

The channel stores already answer "which room did this ref declare?". They gain the
question one step earlier: "which ref's room does this event belong in?". The answer is
the ref itself when it has a declaration. Otherwise it is the work item the ref is bound
to, when that work item has a declaration. Otherwise it is the ref itself.

"Bound" is proven as issue-560 proves it for a collaborator grant, with two records.
This machine's session records name the candidate: the live work item whose session
hears the pull request's events. That is an index only, because a routed event writes a
binding there for any pull request whose branch or body names a work item. The work
item's checked-in state then confirms it: a pull request is listed there as a delivery
only when the-loop linked it (`the-loop pr create`, `the-loop sessions link-pr`).

The pull-request ledger of the portable records is not read. The poller fills it from
the same unconfirmed session binding, so it proves nothing more.

The proof needs the work item's live session and its checkout. A pull request whose
work item has no live session on this machine is not proven, and its events go where
they go today.

The lookup is skipped when the instance has no declaration at all. An instance without
rooms pays nothing and cannot change behaviour.

Every outbound step asks this one lookup: the check that a room exists, the choice of
conversation, the opening of the room and the room's kind. That is how criterion 3.4
holds. The Jira mirror asks the same lookup, because it has the same defect (see below).

### Two refs through the posting path

```mermaid
sequenceDiagram
    participant B as bus
    participant S as Slack channel
    participant L as room-owner lookup
    participant St as channel state
    participant Sl as Slack
    B->>S: event (ref = P)
    S->>L: room owner of P?
    L-->>S: W (W declared a room)
    S->>St: W's conversation? (open the room if none)
    St-->>S: the room
    opt P has a thread in the central channel
        S->>Sl: pointer in the old thread, once
        S->>St: remove P's binding
    end
    S->>Sl: top-level message, labelled with P
    S->>St: delivery memory under P, and message → P
```

| What | Read from | Why |
|---|---|---|
| The room, and the conversation the message joins | the room owner (W) | A room has one work item and one conversation (Requirement 3) |
| The label and the link | the subject (P) | The reader must tell it from a message about the ticket (Requirement 4) |
| Delivery memory: de-duplication, idempotent delivery, the reply thread, an open note or question | the subject (P) | P's stall note must close P's note, not W's. P's repeated comment must not suppress W's |
| The session a reply reaches | the subject (P) | Requirement 5 |

Because the conversation is always W's, the pull request never holds a binding in the
room. A top-level message there is still attributed to W by the declaration, and no
lookup has two candidates (criteria 3.1 to 3.3). When W ends, its declaration and
binding are cleared as today, and nothing of the pull request holds the room (3.5).

### The label

A message is labelled when its subject is not the room owner. The label is one short
line before the short form: the pull request's `<owner>/<repo>#<n>`, linked to the pull
request. It is built from the ref, never from the event's text. The wording lives in the
strings file.

The work item's own messages are not labelled and do not change (criterion 2.4).

### The move

A pull request that posted before the fix, or before the room was declared, has a thread
in the central channel. On its next event the channel sees a binding for the subject
outside the room owner's room. It posts a pointer in the old thread and removes the pull
request's binding. The pointer has its own wording, because the room is the work item's
declared channel and not the pull request's. The next event finds no binding, so the message
is posted once (criterion 6.2).

The pointer is best effort, as it is for a work item today. A failure is logged and the
event is still posted in the room (criterion 6.3).

When W's declaration is later cleared, the lookup answers P again. P's next event opens
a central thread, as it does today (criterion 1.6).

### Replies

In a room, a reply sits in the thread of a top-level message. Today the room's
declaration attributes every such reply to W. The channel now remembers, for each
labelled message it posts, which pull request it is about. A thread binding still wins
over that memory, and the room's declaration still answers when neither names the
thread.

A hit attributes the reply to the pull request's ref. From there the existing path does
the rest: it finds the pull request's own session when one is live, and falls back to the
work item's session when none is. That is the path a reply in a pull request's central
thread takes today, so no new delivery rule is written.

The memory is bounded. What it says is used only while the-loop's records still bind
that pull request to the room's work item. So a forgotten message, a room that changed
hands and a pull request that was bound again elsewhere each attribute the reply to the
room's work item, which is today's behaviour.

A button pressed on a labelled message, and a message shortcut used on one, are
attributed in the same way.

Poll mode reads no thread replies in a room today. That is unchanged: Requirement 5
applies where a room reply is heard at all, which is socket mode.

### Which events carry a pull request's ref (criterion 1.5)

| Event | Ref it carries | Under this design |
|---|---|---|
| `comment.human`, `comment.agent` from the poller and the webhook router | the pull request, when it is bound only by the-loop's records | follows the rule |
| `the-loop comment` and `the-loop ask` from a pull request's own session | the pull request | follows the rule |
| Session notes of a pull request's own session: stalled, stall ended, ask reminded, default taken | the pull request | follows the rule. A note is edited where it was posted, so the edit stays in the room |
| The session-started notice on a pull request, and the quiz banner's fallback comment | re-read from GitHub as `comment.agent` on the pull request | follows the rule |
| Inner-loop gate messages (`pr-review-pending`, `conflict-escalated`), `phase.*`, `gate.answered` | the work item already | no change needed. They are in the room today |
| The quiz banner itself | none. It edits the pull request's description and is not a channel event | excluded: nothing is posted |
| `work-item.closed` | never published for a bound pull request | excluded: nothing is posted |

### The Jira mirror has the same defect

A `jira@<KEY>` room is an output-only mirror of a work item. It picks its ticket from a
declaration on the event's own ref, so a bound pull request's comments are not mirrored.
Criterion 2.5 allows fixing a channel that is shown to have the defect. The mirror asks
the same lookup, and nothing else in it changes. A mirrored comment already carries its
own link, so no label is added there.

## Technology choices

| Choice | Chosen | Alternatives | Why |
|---|---|---|---|
| Where the pull request is mapped to its work item | In the channel stores, at the one room lookup | Each publisher publishes under the work item's ref | Five publishers carry a pull request's ref. Rewriting the ref there loses the subject: the label, the ledger entry on the pull request and the per-pull-request memory. The ticket asks for one place |
| The pull request's conversation in the room | None. It joins the work item's conversation | A thread of its own in the room, bound to the pull request | A second binding in the room is a second conversation, which Requirement 3 forbids. It would also hide the review under one message |
| How a reply finds the pull request | A local map from a posted message to its subject | Bind each labelled message as a thread of the pull request; or always deliver to the work item's session | A binding per message makes every one a conversation and a polled thread. Always using the work item's session leaves a pull request's own session deaf to answers to its questions |
| Which records count as bound | The session record as candidate, confirmed by the delivery row in the work item's checked-in state | The session record alone; the pull-request ledger; branch name, body, closing reference | The session record and the ledger are both written from a pull request's own claims when an event is routed. Only the confirmed row is written by the-loop's own link. This is the proof issue-560 uses, so a grant and a room reach the same pull requests |
| Cost of the lookup | Skip it when nothing is declared, and ask once for each event | Always resolve; ask at each step | The proof reads the work item's checkout. An instance without rooms should not pay for it, and one event should pay once |

No new dependency. No decision record is needed: the design applies issue-375 (one room,
one work item) and issue-560 (what "bound" means) and decides nothing new about either.

## UI/UX design

N/A. the-loop has no screen of its own here. The one visible change is the text of a
Slack message, described under *Interfaces*.

## Security design

- **AuthN/AuthZ:** The same people are heard as today. What counts as addressed to
  the-loop is decided before a reply is attributed. The speaker check runs on the ref
  the reply is attributed to, so one case needs care: a collaborator on W who replies
  under a labelled message. Today that reply is W's and the collaborator is heard. So
  for a reply attributed to a pull request through W's room, the check reads W's roster
  in place of the pull request's. The room then hears exactly the people it heard
  before: a collaborator on W is heard, and a person granted on the pull request alone
  is refused there, as today. What a collaborator may do does not change.
- **Input validation & injection surfaces:** The label is built from a parsed ref, not
  from text a person wrote. The map is written only by the channel, when it posts. A
  reply's text is never read to choose a session.
- **Secrets handling:** None involved.
- **Least privilege:** No new Slack scope and no new GitHub permission.
- **Fail-closed behaviour:** A session record or a checkout that cannot be read, a ref
  that cannot be parsed, a proof that raises and a proof that answers anything but
  "yes" each make the lookup answer the ref itself. So does a channel built without the
  configuration the proof is made from. The event
  then goes where it goes today. A failed pointer does not block the post. A missing map
  entry attributes the reply to the room's work item.
- **Abuse-case coverage:**

| # | Abuse case | Mechanism | Negative test |
|---|---|---|---|
| S1 | A pull request names W by branch or body only | The lookup needs the delivery row in W's checked-in state. The session binding that a routed event writes for such a pull request is not enough | A claim-only pull request that already has that session binding is not posted in W's room, through the poller and through the channel; the same for the Jira mirror |
| S2 | A pull request bound to V, to reach W's room | The lookup returns the one work item the records name | With rooms on V and W, a comment on V's pull request is posted in V's room only |
| S3 | A pull request's events take over the room | The pull request gets no declaration and no binding in the room | After a pull request's post, the room's declaring work item is W and a top-level message is attributed to W |
| S4 | An unauthorized member replies under a labelled message | The existing authorization runs first, unchanged | The reply is refused exactly as the same reply under one of W's messages is |
| S5 | A reply's text names another pull request | The session comes from the map and the records | A reply whose text names another ref is delivered by its thread alone |
| S6 | A private repository's comment is read in the room | Accepted in `bugfix.md`; documented in the capability doc | None: a documented property, not a control |

## Testing strategy

The fix is proved at two levels. Unit tests cover the lookup (a declared ref, a proven
pull request, a session binding with no proof, a ledger entry with no proof, unreadable
records, no declarations at all) and the label. Integration tests drive both ingresses against a
fake Slack client, with a work item in one repository and a session-linked pull request
in another. They are written first and fail before the fix.

Integration scenarios, by their `Scenario:` titles:

- A human comment on a bound pull request is posted in the work item's room (poller)
- An agent comment on a bound pull request is posted in the work item's room (poller)
- A human comment on a bound pull request is posted in the work item's room (webhook)
- An agent comment on a bound pull request is posted in the work item's room (webhook)
- Without a declared room a pull request's comment goes to the central channel
- A pull request that only claims a work item does not post in its room
- A pull request's message in the room names and links the pull request
- A pull request's post leaves the room declared by its work item only
- A pull request with a central thread says once where its conversation went
- A reply under a pull request's message reaches the pull request's session
- A reply under a pull request's message reaches the work item's session when the pull
  request has none
- A stall note of a pull request's session is posted and closed in the room
- A bound pull request's comment is mirrored to the work item's Jira ticket

The executable detail is in `testing-plan.md`.

## Open questions

None blocks the work. Two choices are taken here and can be reversed on the pull
request:

1. **The Jira mirror is fixed in the same change.** It is one more caller of the same
   lookup. Leaving it out would keep the defect in the one other channel that has rooms.
2. **A reply under a pull request's message is recorded on the pull request**, not on
   the ticket. This follows what a reply in a pull request's central thread does today.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109).
