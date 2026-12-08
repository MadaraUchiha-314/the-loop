---
type: requirements
phase: requirements-definition
workItem: issue-566
status: approved
approvedBy: ["MadaraUchiha-314"]
collaborators: [product-manager, architect]
overrides: {}
---

# Requirements: save a work item on one machine and resume it on another

> Phase 1 of 3 (requirements → design → tasks). Following the Kiro spec approach
> (https://kiro.dev/docs/specs/). This phase MUST be reviewed and approved by the
> required collaborators before moving to design.

## The short version

An operator can move a work item between machines with two commands.
`the-loop checkpoint save <ref>` pauses the item's sessions, commits unfinished work as
a marked WIP commit, pushes every branch and stops this machine from working the item.
`the-loop checkpoint resume <ref>` rebuilds the checkouts, starts every session and
tells each one that it was resumed. One comment on the ticket, edited in place, says
which instance owns the item, and every instance obeys it.

Read Requirement 4 (the ownership comment) and Requirement 7 (the crash case) most
closely: together they are the rule that stops two machines from working one item.
The abuse cases in Security considerations show how a forged comment is refused.

```mermaid
stateDiagram-v2
    [*] --> WorkingA: sessions start on instance A
    WorkingA --> SavedA: checkpoint save on A
    SavedA --> WorkingA: checkpoint resume on A
    SavedA --> WorkingB: checkpoint resume on B
    WorkingA --> WorkingB: checkpoint resume --take-over on B (A crashed)
    WorkingB --> WorkingB: A returns, reads the comment, stands down
```

## Introduction

A machine that runs the-loop gets restarted, crashes, or has to give a work item to
another machine. Today nothing carries the item across. The session registry is local
by design (decision-046), no file records the item's branch, and uncommitted work
exists only in the worktree. A reboot also leaves each session dead until its next
event arrives. Ticket: [#566](https://github.com/MadaraUchiha-314/the-loop/issues/566).

These requirements derive from the approved
[`brainstorm.md`](brainstorm.md). Its direction: git carries the work, and one comment
on the ticket says who owns it. Nothing that git holds is repeated on the ticket, and
no machine-local handle leaves the machine.

Three terms are used throughout.

- **Instance:** one the-loop CLI configuration, with the name it already has
  (`docs/capabilities/instances.md`).
- **Checkout:** a working tree of the item: the work item's own, and one for each pull
  request that has its own session.
- **Ownership comment:** the one marked comment on the work item that names the owning
  instance.

## Requirements

### Requirement 1 — a `checkpoint` command group

**User story:** As an operator, I want one command group for saving and resuming a work
item, so that I do not assemble the move from several lower-level verbs.

#### Acceptance criteria (EARS)

1. The system SHALL provide `the-loop checkpoint save <work-item-ref>`,
   `the-loop checkpoint resume <work-item-ref>` and
   `the-loop checkpoint show <work-item-ref>`.
2. WHEN `save` or `resume` is given `--all` in place of a work-item ref THEN the system
   SHALL apply the verb to every work item it selects under criteria 3 and 4.
3. WHEN `save --all` runs THEN the system SHALL select every work item that this
   instance owns and has a session for.
4. WHEN `resume --all` runs THEN the system SHALL select every work item that this
   instance holds a local session record for and that is saved by this instance or has
   no running session.
5. WHEN a verb is given both a work-item ref and `--all`, or neither, THEN the system
   SHALL refuse with a usage error and change nothing.
6. WHEN a verb fails for one work item under `--all` THEN the system SHALL continue with
   the remaining items, report the result of each item, and exit non-zero.
7. WHEN any `checkpoint` verb finishes THEN the system SHALL exit zero only if every
   step for every selected item succeeded.
8. The system SHALL accept a GitHub work-item ref and a Jira work-item ref in every
   `checkpoint` verb.

### Requirement 2 — `save` leaves the work in git and the machine stopped

**User story:** As an operator about to stop or lose a machine, I want every piece of
the item's work pushed and its sessions quiet, so that another machine can continue
from exactly this point.

#### Acceptance criteria (EARS)

1. WHEN `save` runs for a work item THEN the system SHALL, before it commits anything,
   stop delivering events to the item's sessions and pause every session of the item.
2. WHEN `save` pauses a session THEN the system SHALL leave its tmux session and its
   harness process running.
3. WHEN a session is in the middle of a turn THEN `save` SHALL wait a bounded time for
   the turn to end before it commits, and SHALL proceed when the bound is reached.
4. WHEN a checkout has changes to tracked files, or untracked files that git does not
   ignore, THEN `save` SHALL record them in one checkpoint commit on the checkout's
   branch (Requirement 3).
5. WHEN a checkout has no such changes THEN `save` SHALL create no commit in it.
6. WHEN `save` has committed THEN it SHALL push the branch of every checkout to its
   remote, including commits the agent made and never pushed.
7. `save` SHALL never force-push and SHALL never rewrite a commit.
8. WHEN every branch is pushed THEN `save` SHALL set the ownership comment to "saved by
   this instance" (Requirement 4).
9. IF a checkout is not on a branch, or its push is rejected, THEN `save` SHALL name
   that checkout and the reason, SHALL leave the ownership comment unchanged, and SHALL
   exit non-zero.
10. IF `save` fails after it paused the sessions THEN the system SHALL leave the item
    paused and SHALL say how to continue: run `save` again, or run `resume`.
11. WHEN `save` runs for an item that this instance has already saved THEN the system
    SHALL repeat only the steps that are not yet done and SHALL report the item as
    saved.
12. IF this instance has no session for the work item THEN `save` SHALL refuse and
    change nothing.
13. IF the ownership comment names another instance THEN `save` SHALL refuse and change
    nothing.
14. WHEN `save` finishes THEN it SHALL print, for each checkout, the repository, the
    branch, the pushed head and whether a checkpoint commit was made.

### Requirement 3 — the checkpoint commit is visible, attributed and recognisable

**User story:** As a reviewer, I want unfinished work that the-loop committed to say so
plainly, so that I never mistake it for a change the agent chose to publish.

#### Acceptance criteria (EARS)

1. WHEN `save` creates a checkpoint commit THEN the commit SHALL be an ordinary commit
   on the checkout's branch, visible in the branch history and in its pull request.
2. The checkpoint commit's message SHALL state that it is a the-loop checkpoint of
   unfinished work, SHALL name the work item, and SHALL name the instance that made it.
3. The checkpoint commit SHALL carry a machine-read trailer that identifies it as a
   checkpoint commit.
4. WHEN the system inspects a branch THEN it SHALL recognise a checkpoint commit by that
   trailer alone, never by the wording of the message.
5. The checkpoint commit SHALL contain every tracked change and every untracked file
   that git does not ignore, and SHALL contain no ignored file.
6. WHEN `save` adds untracked files to a checkpoint commit THEN it SHALL list each
   added path in its output.
7. WHEN `resume` starts or continues a session whose branch head is a checkpoint commit
   THEN the system SHALL tell that session which commit holds unfinished work.
8. WHEN `checkpoint show` reports a checkout THEN it SHALL say whether the branch head
   is a checkpoint commit.

### Requirement 4 — one ownership comment is the source of truth

**User story:** As an operator with more than one machine, I want the ticket to say
which instance is working an item, so that I and every instance read the same answer.

#### Acceptance criteria (EARS)

1. WHEN an instance starts the first session for a work item THEN the system SHALL
   create the ownership comment on the work item, naming this instance as the owner in
   the state `working`.
2. The ownership comment SHALL state the owning instance, the state (`working` or
   `saved`), the time of the last change, and the repository and branch of each
   checkout.
3. The ownership comment SHALL be readable by a person without tooling and SHALL carry
   a marker that the system uses to find it.
4. WHEN ownership or state changes THEN the system SHALL edit the existing ownership
   comment in place and SHALL NOT post a second one.
5. WHEN a checkout's branch is created or changes, or a pull request with its own
   session is added, THEN the system SHALL update the checkouts listed in the ownership
   comment.
6. The ownership comment SHALL NOT contain a filesystem path, a harness conversation
   id, a tmux target, a host name, a credential, or any fact that
   `work-item-state.json` or the branch history already holds, other than the
   repository and branch names that point to them.
7. WHEN the system reads ownership THEN it SHALL consider only marked comments written
   by the-loop or by an authorized user, and SHALL use the most recently updated one.
8. WHEN the work item is a Jira ticket THEN the system SHALL keep the ownership comment
   on the Jira ticket, under the same rules.
9. IF the system cannot read or write the ownership comment THEN `save` and `resume`
   SHALL fail, SHALL say so, and SHALL NOT report success.

### Requirement 5 — after `save`, the machine takes no event for the item

**User story:** As an operator, I want a saved item to be plainly stopped on the
machine that saved it, so that nothing there acts on it while another machine has it.

#### Acceptance criteria (EARS)

1. WHILE a work item is saved by this instance the system SHALL NOT deliver an event
   to any of its sessions.
2. WHILE a work item is saved by this instance the system SHALL NOT acknowledge, answer
   or react to an event for it, on the ticket, on a pull request or in a channel.
3. WHILE a work item is saved by this instance the system SHALL NOT start or respawn a
   session for it.
4. WHILE a work item is saved by this instance, `the-loop sessions list` and
   `the-loop checkpoint show` SHALL report it as saved, with the time of the save.
5. WHEN `checkpoint resume` succeeds for the item on this instance THEN the system
   SHALL end the saved state. No other verb and no event SHALL end it.
6. WHEN the daemon restarts THEN a saved work item SHALL still be saved.
7. Events that arrive while the item is saved SHALL NOT be replayed to its sessions
   after a resume; the resumed message (Requirement 6) tells each session to read the
   thread instead.

### Requirement 6 — `resume` restarts every session and says so

**User story:** As an operator, I want one command to bring a saved item back to
work, on this machine or a new one, so that I do not wait for an event per session.

#### Acceptance criteria (EARS)

1. WHEN `resume` runs for a work item THEN the system SHALL read the ownership comment
   first and SHALL act as criteria 2 to 4 direct.
2. IF the ownership comment names another instance in the state `working` THEN `resume`
   SHALL refuse and change nothing, unless `--take-over` is given (Requirement 7).
3. IF the ownership comment names another instance in the state `saved` THEN `resume`
   SHALL proceed.
4. IF no ownership comment exists THEN `resume` SHALL proceed and SHALL create one.
5. WHEN `resume` proceeds THEN the system SHALL prepare a checkout for the work item on
   the branch that the ownership comment names, at the head of that branch on the
   remote.
6. WHEN `resume` proceeds THEN the system SHALL prepare a checkout and a session for
   each open pull request of the item that the item's `sessionPerPr` choice gives a
   session of its own, and for no merged or closed pull request.
7. WHEN `resume` starts a session THEN the system SHALL use the harness, model and
   effort recorded for the work item.
8. WHEN a session of the item is still running on this instance THEN `resume` SHALL
   un-pause it and SHALL NOT start a second session for the same checkout.
9. WHEN this instance holds a local record of a session whose process is gone, and its
   conversation can be resumed, THEN `resume` SHALL start the session with that
   conversation.
10. WHEN this instance holds no local record of a session, or its conversation cannot
    be resumed, THEN `resume` SHALL start the session with a new conversation.
11. WHEN `resume` has started or un-paused a session THEN the system SHALL send that
    session a resumed message. The message SHALL say that the work item was resumed,
    on which instance, at which process node, whether the conversation is new, and
    which commits hold unfinished work, and SHALL tell the session to read the thread
    for what it missed.
12. WHEN every session of the item is running THEN `resume` SHALL set the ownership
    comment to this instance in the state `working`.
13. IF a checkout cannot be prepared or a session cannot be started THEN `resume` SHALL
    name it, SHALL leave the ownership comment unchanged, and SHALL exit non-zero.
14. WHEN `resume` runs for an item whose sessions are all running and which this
    instance owns in the state `working` THEN the system SHALL change nothing and
    report that the item is already working.
15. WHEN `resume` follows a successful `save` on a machine that has never seen the item
    THEN each prepared checkout SHALL hold exactly the tracked and the untracked,
    non-ignored files that the saved checkout held.
16. WHEN a local checkout has commits or changes that the remote branch lacks THEN
    `resume` SHALL NOT discard them, and SHALL name the checkout and refuse it.

### Requirement 7 — the crash case: take over, and the old machine stands down

**User story:** As an operator whose machine died without a save, I want to resume the
item elsewhere and be sure the dead machine does not pick it up again when it returns.

#### Acceptance criteria (EARS)

1. WHEN `resume --take-over` runs and the ownership comment names another instance in
   the state `working` THEN the system SHALL proceed as in Requirement 6 from what is
   pushed.
2. WHEN `resume` proceeds without a preceding `save` THEN the system SHALL report that
   work never pushed by the previous instance cannot be recovered.
3. WHEN an instance is about to deliver an event to, start, or respawn a session of a
   work item THEN it SHALL first confirm that the ownership comment names this
   instance.
4. IF the ownership comment names another instance THEN this instance SHALL stand
   down: it SHALL NOT deliver the event, SHALL NOT acknowledge or answer it, SHALL NOT
   start or respawn a session, and SHALL pause any session of the item that still
   runs.
5. WHEN an instance stands down THEN it SHALL NOT edit the ownership comment and SHALL
   NOT post on the ticket.
6. WHILE an instance has stood down for a work item, `the-loop sessions list` and
   `the-loop checkpoint show` SHALL report the item as owned by the other instance.
7. WHEN an instance has stood down THEN it SHALL keep the item's checkouts and local
   records until the operator removes them with the existing cleanup verb.
8. IF an instance cannot read the ownership comment when it must confirm ownership
   THEN it SHALL NOT deliver the event or start a session, and SHALL retry at the next
   event.

### Requirement 8 — `show` reports without acting

**User story:** As an operator, I want to see who owns an item and whether it is safe
to resume, so that I can decide before I change anything.

#### Acceptance criteria (EARS)

1. WHEN `checkpoint show` runs THEN the system SHALL print the owning instance, the
   state, the time of the last change, and each checkout's repository and branch, as
   the ownership comment holds them.
2. WHEN `checkpoint show` runs THEN the system SHALL print, for this instance, whether
   it holds sessions for the item, whether each is running, and whether each local
   checkout has changes that are not pushed.
3. WHEN `checkpoint show` runs THEN the system SHALL say what `resume` would do here:
   proceed, refuse, or require `--take-over`.
4. `checkpoint show` SHALL change no file, no comment, no session and no branch.
5. WHEN `checkpoint show` is given `--json` THEN the system SHALL print the same facts
   as one JSON document.

### Requirement 9 — the documentation says what the commands do

**User story:** As an operator, I want the docs to describe the move as it now works,
so that the hand-written hand-off recipe does not mislead me.

#### Acceptance criteria (EARS)

1. The system's CLI reference SHALL document each `checkpoint` verb.
2. `docs/cli/state.md` § Carrying state to another machine SHALL describe the
   `checkpoint` verbs as the way to move a work item, and SHALL state what still
   travels only by the manual recipe.
3. The affected capability documents SHALL state the ownership comment, the saved
   state and the stand-down rule as current behaviour.
4. A decision record SHALL state how these requirements relate to decision-046: which
   of its rules stand, and why a checkpoint commit made by an operator's command is
   not the daemon committing on the operator's behalf.

### Requirement 10 — the same verbs over the HTTP API and as MCP tools

> Added at the design gate, at the author's request on
> [pull request #567](https://github.com/MadaraUchiha-314/the-loop/pull/567#discussion_r4836052477).
> The first version of this file put these surfaces out of scope.

**User story:** As an operator who drives the-loop through its service, the SDK or an
agent, I want to save, resume and inspect a work item there too, so that the move does
not need a shell on the machine.

#### Acceptance criteria (EARS)

1. The system's HTTP API SHALL provide one operation for each of `checkpoint save`,
   `checkpoint resume` and `checkpoint show`, with the inputs of the CLI verb,
   including `--all`, `--wait` and `--take-over`.
2. The system's MCP interface SHALL provide one tool for each of `checkpoint save`,
   `checkpoint resume` and `checkpoint show`.
3. The MCP `resume` tool SHALL NOT accept a take-over. WHEN a caller needs to take an
   item from an instance that is marked `working` THEN it SHALL use the CLI or the HTTP
   API.
4. WHEN an operation runs over the HTTP API or as an MCP tool THEN the system SHALL
   apply the same rules and produce the same result as the CLI verb, and SHALL return,
   as structured data, every fact that the CLI verb prints.
5. WHEN an operation fails for a work item THEN the response SHALL name the item, the
   checkout or session, and the reason, and SHALL NOT report success.
6. The authored API contract SHALL describe the three operations, and the served API
   SHALL match it.
7. WHEN a service is running THEN the CLI verbs SHALL run through it, as the other
   service-routed verbs do, and SHALL otherwise run in-process.
8. WHEN the service runs as a manager of several instances THEN each operation SHALL
   accept the instance to act on, as the other keyed operations do.
9. The system's SDK SHALL expose the three operations.

## Non-functional requirements

- **Observability.** Each save, resume, take-over and stand-down SHALL emit an event to
  the event log, naming the work item and the instance and never a credential.
- **Bounded waits.** Every wait in `save` and `resume` SHALL have a limit, and the verb
  SHALL say when a limit was reached.
- **No new transport.** The verbs SHALL use git and the ticket only. They SHALL need no
  gateway, no shared store and no file copied by hand.
- **No daemon commits.** Only an explicit `checkpoint save` request SHALL create a
  checkpoint commit: the CLI verb, the HTTP operation or the MCP tool. No event and no
  background process SHALL create one.
- **Strings and prompts.** The resumed message SHALL be a prompt file, and every text
  the verbs post or print SHALL come from the strings catalogue (issue-540).
- **Existing verbs keep their meaning.** `sessions pause`, `sessions resume` and
  `sessions restart` SHALL behave as they do today for an item that is not saved.

## Security considerations

- **Actors & trust.** The operator who runs a `checkpoint` verb is trusted: they hold
  the machine and its credentials. A caller of the HTTP API is trusted as far as the
  service's existing posture goes: the service has no authentication of its own,
  listens on loopback by default, and relies on the gateway in front of it. An MCP
  caller is an agent, and is trusted less: it may save and resume, and it may not take
  an item over. Everything read from GitHub or Jira is untrusted
  until checked: any comment on the work item, including one that carries the
  ownership marker; the contents of a pushed branch, including `work-item-state.json`;
  and the names of repositories and branches found in either.
- **Trust boundaries & data.** Two boundaries are new. A ticket comment now decides
  whether an instance works an item or stands down. A comment and a pushed file now
  decide which repository and branch a machine checks out and starts an agent in.
  `save` also moves data outward: it publishes files from a worktree that the agent
  had not chosen to publish. No credential, conversation id or filesystem path is
  stored or moved.
- **Abuse cases (EARS).**
  1. WHEN a user who is not authorized posts or edits a comment that carries the
     ownership marker THEN the system SHALL ignore that comment when it reads
     ownership.
  2. WHEN an ownership comment names a repository that is neither the work item's own
     nor the repository of a pull request already linked to the work item THEN
     `resume` SHALL refuse that checkout and SHALL NOT clone or fetch that repository.
  3. WHEN an ownership comment names a branch that does not exist in the named
     repository THEN `resume` SHALL refuse that checkout and SHALL NOT create the
     branch.
  4. WHEN a repository or branch name read from a comment or a pushed file contains
     characters outside those git allows in a ref name, or begins with `-`, THEN the
     system SHALL refuse it and SHALL NOT pass it to any command.
  5. WHEN text read from an ownership comment, a commit message or
     `work-item-state.json` appears in the resumed message THEN the system SHALL
     present it as data and SHALL NOT present it as an instruction to the session.
  6. WHEN a file in a worktree is one that the-loop itself wrote as machine-local
     state or as a session credential THEN `save` SHALL NOT add it to a checkpoint
     commit, whether or not git ignores it.
  7. WHEN `resume` runs for a work item that this instance's scope does not permit it
     to work THEN the system SHALL refuse, with or without `--take-over`.
  8. WHEN a pushed `work-item-state.json` names a harness, model or effort that this
     instance's configuration does not allow THEN `resume` SHALL refuse to start the
     session with it.
  9. WHEN an MCP caller asks `resume` to take an item over THEN the system SHALL
     refuse, whatever the input says.
  10. WHEN a `checkpoint` operation arrives over the HTTP API or as an MCP tool THEN
      the system SHALL record it in the audit trail that the service keeps for its
      other changing operations.
- **Fail closed.**
  - IF ownership cannot be read THEN the instance does not act on the item
    (Requirement 7.8).
  - IF more than one valid ownership comment exists THEN the most recently updated one
    wins, and `checkpoint show` SHALL report the duplicate.
  - IF `--take-over` is absent THEN an item that another instance is working is never
    taken.
  - IF any checkout of an item cannot be saved THEN the item is not reported as saved.

## Out of scope

- Carrying conversation transcripts to another machine. A new machine starts new
  conversations.
- Carrying files that git ignores, such as build output and local environment files.
- Moving the daemon's own configuration, the poll ledgers, standing sessions or
  anything else under `portable/` and `local/`. The manual recipe still covers
  `portable/`.
- Exposing the `checkpoint` verbs as a ticket keyword or in the dashboard. They are
  CLI verbs, HTTP operations and MCP tools in this work item (Requirement 10).
- Making a later gate refuse a branch whose head is a checkpoint commit. This work item
  makes the commit recognisable; acting on that elsewhere is a follow-up.
- Ending the paused sessions and removing the checkouts on the saving machine. The
  existing cleanup verb does that.

## Open questions

None is open. The eight questions of the brainstorm were answered on
[pull request #567](https://github.com/MadaraUchiha-314/the-loop/pull/567) and are
recorded in [`brainstorm.md`](brainstorm.md) § Open questions.

Three choices in this file go beyond those answers. Each is a default that review can
change.

- The ownership comment is created when an item's first session starts, not at the
  first `save` (Requirement 4.1). Without it, the crash case has no owner to compare
  against.
- Taking an item from an instance that is still marked `working` needs an explicit
  `--take-over` (Requirements 6.2 and 7.1).
- The ownership comment is itself the notice a person reads. There is no second,
  plain notice comment (Requirement 4.3).

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.

### 2026-12-07 — approved

**@MadaraUchiha-314** wrote:

approved with a minor comment

**@MadaraUchiha-314** wrote, on Requirement 7
([review comment](https://github.com/MadaraUchiha-314/the-loop/pull/567#discussion_r4830508786)):

When the old machine wakes up and starts the-loop, the-loop must verify again, for
every work item, that it is supposed to be working on it. If another instance has
taken over the work, it does not start the work. Find the right lifecycle for the
check. This is a lease or ownership construct.

Carried into `design.md` as the ownership lifecycle: the check runs at daemon start for
every item the instance holds, and before each event delivery, session start and
respawn (Requirement 7.3).

**@MadaraUchiha-314** wrote, on `design.md` § API and schema
([review comment](https://github.com/MadaraUchiha-314/the-loop/pull/567#discussion_r4836052477)):

What!! I want APIs and MCPs as well pls. Add it to req and update the design

Carried into this file as Requirement 10, abuse cases 9 and 10, and the changed
out-of-scope line.
