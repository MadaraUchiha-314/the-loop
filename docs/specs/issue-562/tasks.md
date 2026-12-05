---
type: tasks
phase: tasks-breakdown
workItem: "issue-562"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Tasks: a pull request's events are posted in its work item's declared room

> The last spec artifact. A DAG of implementation tasks derived from
> [`design.md`](design.md) and [`testing-plan.md`](testing-plan.md).

## The short version

Eight tasks in one track. Task 1 writes the failing regression scenarios. Tasks 2 and 3
make them pass: the room-owner lookup, then the posting path that uses it. Tasks 4 to 7
add the label, the move, replies and the Jira mirror, each test first. Task 8 writes the
docs.

The risk sits in task 3. It changes which ref the posting path uses for the conversation
while the delivery memory stays under the event's own ref. Task 6 is the only task that
touches the inbound path.

## Task list

- [x] 1. Write the regression scenarios and record them red
  - New file `cli/tests/test_channels_pr_room_integration.py`: a work item in
    `octo/hub` that declares a room, a session-linked pull request in `octo/service`,
    the real Slack channel with the fake client.
  - Four scenarios: a human and an agent comment, through the poller and through the
    webhook router, each posted in the room. One more: without the declaration the
    comment goes to the central channel.
  - Record the failing run in `evidence/red-green.md`.
  - _Depends on:_ none
  - _Requirements:_ 1.1–1.4, 1.7, 2.1
  - _Test:_ T2-red — `pytest tests/test_channels_pr_room_integration.py` fails on the four room scenarios
- [x] 2. Add the room-owner lookup to the channel stores
  - `ChannelStores` (`cli/the_loop/channels/state.py`) answers which ref's room an
    event belongs in: the ref when it has a declaration, else the work item it is bound
    to when that one has a declaration, else the ref.
  - Bound is proven as `GrantScope` proves it: the session registry names the
    candidate and `GraphLink.delivers` confirms it against the work item's checked-in
    state. The pull-request ledger is not read. Skip the lookup when no declaration
    exists.
  - Any read or parse failure, and a missing proof, answer the ref itself.
  - _Depends on:_ none
  - _Requirements:_ 1.1, 1.4, 2.1–2.3, abuse cases S1, S2
  - _Test:_ T1, T7 — `pytest tests/test_channels_room_owner.py` (red→green), including the negative tests for a claim-only pull request and for unreadable records
- [x] 3. Post a bound pull request's event in the room owner's conversation
  - `SlackBotChannel` (`cli/the_loop/channels/slack.py`): the room check, the choice of
    conversation, the opening of the room and the room's kind read the room owner. The
    delivery memory, the reply thread and the notes stay under the event's own ref.
  - The pull request gets no binding and no declaration in the room.
  - _Depends on:_ 1, 2
  - _Requirements:_ 1.1–1.6, 2.4, 3.1–3.5, abuse case S3
  - _Test:_ T2 — the four regression scenarios go green; `A pull request's post leaves the room declared by its work item only`; `The full text of a pull request's comment follows in the same room`; `A pull request follows its work item when the declaration is cleared`; `A stall note of a pull request's session is posted and closed in the room`; `A question from a pull request's session is posted in the room`
- [x] 4. Label a message about a pull request
  - A short line before the short form, built from the ref: `<owner>/<repo>#<n>`, linked
    to the pull request. The wording is a new key in `cli/the_loop/strings/en.json`.
  - A message whose subject is the room owner is unchanged.
  - _Depends on:_ 3
  - _Requirements:_ 4.1, 4.2, 2.4
  - _Test:_ T1 (the label cases) and T2 — `A pull request's message in the room names and links the pull request`
- [x] 5. Say once where a pull request's conversation went
  - When the subject has a binding outside the room owner's room: post a pointer in the
    old thread (a string of its own), then remove the pull request's binding. A
    failed pointer is logged and does not stop the post.
  - _Depends on:_ 3
  - _Requirements:_ 6.1–6.3
  - _Test:_ T2, T10 — `A pull request with a central thread says once where its conversation went`
- [x] 6. Deliver a reply under a pull request's message to the right session
  - The channel state gains a capped local map from a labelled room message to its
    pull request, written when the message is posted. An entry is used only while the
    pull request is still bound to the room's work item. A state file without the map
    loads.
  - The inbound paths (`cli/the_loop/channels/inbound.py`: a message, a shortcut and a
    button press) ask the thread binding, then this map, then the room's declaration.
    The speaker check reads the room work item's roster for such a reply, in place of
    the pull request's, so the room hears exactly the people it heard before.
  - _Depends on:_ 3, 4
  - _Requirements:_ 5.1–5.4, abuse cases S4, S5
  - _Test:_ T2, T8 — `A reply under a pull request's message reaches the pull request's session`; `… reaches the work item's session when the pull request has none`; negative tests `An unauthorized reply under a pull request's message is refused` and `A reply that names another pull request is delivered by its thread alone`
- [x] 7. Point the Jira mirror at the same lookup
  - `JiraChannel` (`cli/the_loop/channels/jira.py`) picks its ticket from the room
    owner. Nothing else in the mirror changes.
  - _Depends on:_ 2
  - _Requirements:_ 2.5
  - _Test:_ T2 — `A bound pull request's comment is mirrored to the work item's Jira ticket`
- [x] 8. Document the rule
  - `docs/capabilities/channels.md`: the rule of Requirements 1 to 6, the accepted
    property S6, and a history row. Check `docs/guide/slack.md` and the skill's
    references for text the change makes wrong.
  - Record what changed in `evidence/documentation.md`.
  - _Depends on:_ 3, 4, 5, 6, 7
  - _Requirements:_ 7.1
  - _Test:_ T12 — `make check` (markdown lint included)

## Dependency graph (DAG)

```mermaid
flowchart LR
    T1["1 regression scenarios, red"] --> T3
    T2["2 room-owner lookup"] --> T3["3 post in the owner's conversation"]
    T2 --> T7["7 Jira mirror"]
    T3 --> T4["4 label"]
    T3 --> T5["5 move pointer"]
    T3 --> T6["6 replies"]
    T4 --> T6
    T4 --> T8["8 docs"]
    T5 --> T8
    T6 --> T8
    T7 --> T8
```

## Checkpoints

- After task 3: the whole of `tests/test_channels*.py`, the poller and the router suites.
- After task 6: the inbound suites (`tests/test_channels_mentions*.py`,
  `tests/test_channels_declared_integration.py`).
- After task 8: `make check`.

Each task's commit carries its test and names the red→green transition.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109).
