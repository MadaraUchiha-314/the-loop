---
type: design
phase: design
workItem: issue-566
status: draft
approvedBy: []
overrides: {}
---

# Design: save a work item on one machine and resume it on another

> Phase 2 of 3 (requirements → design → tasks). Derives from the approved
> [`requirements.md`](requirements.md), and is reviewed with `testing-plan.md` at the
> `design-approval` gate.

## The short version

A new command group, `the-loop checkpoint save|resume|show`, moves a work item between
machines. Three parts carry it:

- **Git carries the work.** `save` commits unfinished work as a marked checkpoint commit
  and pushes every branch.
- **One comment on the ticket is the lease.** It names the instance that owns the item
  and the branch of each checkout.
- **Every instance checks the lease before it acts.** It checks when its daemon starts,
  and before it delivers an event, starts a session or respawns one. An instance that
  is not the owner stands down.

The lease has no expiry and no heartbeat. Only a `checkpoint` verb changes the owner.

Start the review at [Interfaces](#interfaces), then
[the ownership check](#the-ownership-check-and-its-lifecycle), which answers the review
comment on Requirement 7.

```mermaid
flowchart LR
    subgraph A["Instance A"]
        SA["checkpoint save"]
        GA["Ownership guard"]
    end
    subgraph T["Ticket and git remote"]
        OC["Ownership comment<br/>owner, state, branches"]
        BR["Branches<br/>with checkpoint commits"]
    end
    subgraph B["Instance B"]
        RB["checkpoint resume"]
        GB["Ownership guard"]
    end
    SA -- "push" --> BR
    SA -- "saved by A" --> OC
    BR -- "fetch" --> RB
    OC -- "read" --> RB
    RB -- "working on B" --> OC
    OC -. "read before acting" .-> GA
    OC -. "read before acting" .-> GB
```

## Interfaces

### CLI

One new command group. Every verb takes one work-item ref (GitHub or Jira) or `--all`,
never both and never neither.

| Verb | Flags | What it does |
|---|---|---|
| `checkpoint save <ref>` | `--all`, `--wait <duration>` | Pauses the item's sessions, commits and pushes each checkout, sets the lease to `saved`. `--wait` bounds the wait for a running turn (default 2 minutes). |
| `checkpoint resume <ref>` | `--all`, `--take-over` | Reads the lease, prepares the checkouts, starts or un-pauses the sessions, sends the resumed message, sets the lease to `working`. |
| `checkpoint show <ref>` | `--json` | Prints the lease, this instance's sessions and checkouts, and what `resume` would do here. Changes nothing. |

**Output.** `save` prints one row per checkout: repository, branch, pushed head, whether
a checkpoint commit was made, and each untracked path it added. `resume` prints one row
per session: checkout, whether the conversation is new, and whether the branch head is a
checkpoint commit. With `--all`, each item gets its own block and its own result line.

**Exit codes.** Zero only when every step for every selected item succeeded. A usage
error uses the code the CLI already uses for usage errors. Any other failure exits 1.

**Existing verbs.** `sessions list` gains an ownership column for an item that is saved
or stood down: `saved <time>` or `owned by <instance>`. For such an item, `sessions
resume`, `sessions restart`, `sessions start` and `sessions reply` refuse and name
`checkpoint resume`. For every other item they are unchanged.

### Configuration

No change. The verbs use the instance name, the authorized users, the scope rules and
the harness settings that the CLI configuration already holds.

### API and schema

**No HTTP or MCP surface** (out of scope in the requirements).

**Event log.** Four new event types, each naming the work item and the instance:
`checkpoint.saved`, `checkpoint.resumed`, `checkpoint.taken_over` and
`checkpoint.stood_down`. The existing dropped-event record gains three reasons:
`item-saved`, `not-owner` and `ownership-unreadable`.

**Resumed message.** One new prompt file. Its fixed text says that the work item was
resumed, on which instance and at which process node, whether the conversation is new,
and tells the session to read the thread for what it missed. The commits that hold
unfinished work are listed in a fenced block that the prompt labels as data.

### Persisted formats

**The ownership comment.** One comment on the work item, on GitHub or on Jira. It
carries two bare markers: the existing agent-comment marker, so that no instance treats
it as an event, and a new ownership marker, by which the system finds it. The facts are
visible text, one field per line, in a fixed order:

```text
the-loop ownership (this comment is edited in place)

Owner: laptop
State: working
Changed: 2026-12-07T18:02:11Z
Checkout: work item | MadaraUchiha-314/the-loop | the-loop/issue-566-checkpoint
Checkout: PR #570 | MadaraUchiha-314/the-loop | the-loop/issue-566-impl
```

The system parses those visible lines. It puts nothing in a hidden payload, because
Jira keeps a bare marker and drops a marker with a payload. A person and the parser
therefore read the same text. A marked comment that does not parse counts as
unreadable.

**The checkpoint commit.** An ordinary commit by the operator's git identity. The
subject says it is a the-loop checkpoint of unfinished work and names the work item.
Two trailers make it machine-readable:

```text
The-Loop-Checkpoint: github:MadaraUchiha-314/the-loop#566
The-Loop-Instance: laptop
```

The system recognises a checkpoint commit by the first trailer alone.

**Local ownership record.** A new section in the item's machine-local state file, next
to the session registry. It holds what this instance last learned: the lease's owner
and state, the id of the ownership comment, the time of the last check, and one of
three local standings: `owner`, `saved` or `stood-down`. It is local by decision-046:
it is this machine's belief, and the ticket is the truth. Nothing is added to
`portable/` or to `work-item-state.json`.

### User-visible behaviour

- A ticket that the-loop works gets one ownership comment when its first session
  starts. That comment changes in place and is never repeated.
- A pull request that was saved with unfinished work shows a checkpoint commit in its
  history.
- A saved or stood-down instance is silent for the item: no reaction, no reply, no
  session start.
- A failed `save` or `resume` names the checkout and the reason, leaves the lease as it
  was, and says which verb to run next.

## Architecture

Four new components sit beside the existing dispatcher, session registry and workspace.
The verbs are thin: each one orders calls to the other three.

```mermaid
flowchart TB
    V["checkpoint verbs<br/>save, resume, show"]
    L["Ownership lease<br/>find, parse, create, edit the comment"]
    G["Ownership guard<br/>decides: act, or stand down"]
    C["Checkpoint git<br/>commit, push, fetch, inspect"]
    D["Dispatcher and watchdog<br/>(existing)"]
    S["Session registry and runner<br/>(existing)"]
    W["Workspace<br/>(existing)"]
    P["Ticket providers<br/>GitHub, Jira (existing)"]
    DS["Daemon start<br/>(existing)"]

    V --> L
    V --> C
    V --> S
    V --> W
    D --> G
    DS --> G
    G --> L
    G --> S
    L --> P
    C --> W
```

| Component | Responsibility | Requirements |
|---|---|---|
| Checkpoint verbs | Selection under `--all`, ordering of steps, output, exit codes | R1, R2, R6, R8 |
| Ownership lease | The comment's format, finding it, author checks, create and edit in place, on both providers | R4, R8.1 |
| Ownership guard | The check before each act, the local ownership record, stand-down, the saved state | R5, R7 |
| Checkpoint git | The checkpoint commit and its trailer, push without force, fetch and fast-forward, ref-name validation | R2.4–R2.9, R3, R6.5, R6.15, R6.16 |
| Session registry and runner | Pause, un-pause, start, respawn with a conversation, paste the resumed message | R2.1, R2.2, R6.7–R6.11 |
| Ticket providers | Read comments with their ids, authors and update times; edit a comment. Jira gains comment editing, GitHub gains stable ids in its listing | R4.4, R4.8 |
| Documentation | CLI reference, `docs/cli/state.md`, capability docs, decision-160 | R9 |

### The ownership check and its lifecycle

Ownership is a lease without a clock. An instance holds the item from the moment it
writes its name in the comment until a `checkpoint` verb writes another state. Because
nothing expires, a machine that sleeps for a week keeps the item unless someone takes
it, and no machine has to send a heartbeat.

The guard runs the check at three moments.

1. **At daemon start.** Before the daemon accepts any event, the guard checks every
   work item that this instance holds a live session record for. It does a full read
   of the item's comments. An item owned by another instance is marked `stood-down`
   and its sessions are paused. This is the machine that wakes up after a take-over.
   The check also runs once per item before a session is started for any reason, so a
   start that does not come from the daemon is covered too.
2. **Before each event is handled.** The check runs at the dispatcher's intake, before
   the acknowledging reaction. An event for an item that is saved here, or owned
   elsewhere, is dropped with its reason in the event log and gets no reaction and no
   reply. This covers a machine that stayed up while another one took over.
3. **Before each paste that is not an event.** A graph assignment, an owner
   notification, a watchdog nudge and a respawn all pass the same guard.

```mermaid
stateDiagram-v2
    [*] --> Owner: first session start,<br/>or checkpoint resume
    Owner --> Saved: checkpoint save
    Saved --> Owner: checkpoint resume here
    Owner --> StoodDown: check finds another owner
    Saved --> StoodDown: check finds another owner
    StoodDown --> Owner: checkpoint resume here<br/>(other is saved, or --take-over)
    Owner --> Owner: check confirms this instance
```

**What one check costs.** The check at intake reads one comment by the id in the local
ownership record. A full read of the item's comments runs at daemon start, in every
`checkpoint` verb, and whenever the read by id fails or returns a comment without the
marker. The cheap read is enough for the normal case because a take-over edits the same
comment in place.

**What the check may write.** When this instance is the owner and a local checkout's
branch differs from the comment's list, the guard updates the list (Requirement 4.5).
The same update runs when a pull request is linked to the item. A stood-down or saved
instance never writes.

**An item with no comment.** An item that was started before this change has none. The
owner check then creates it for an instance that holds a session, as the first session
start does. If two instances both create one, the most recently updated comment wins
and the other instance stands down at its next check.

### `save`

`save` stops the machine first and publishes second, so no agent writes while git reads
the worktree.

```mermaid
sequenceDiagram
    participant O as Operator
    participant V as checkpoint save
    participant G as Guard and registry
    participant C as Checkpoint git
    participant T as Ticket

    O->>V: save <ref>
    V->>T: full read of the lease
    Note over V: refuse if another instance owns it,<br/>or no session here
    V->>G: local standing = saved, pause sessions
    V->>G: wait for running turns to end (bounded)
    loop each checkout
        V->>C: commit changes if any, with trailers
        V->>C: push the branch, never forced
    end
    V->>T: edit comment: saved by this instance
    V->>O: one row per checkout
```

- The local standing is set to `saved` before anything else. From that moment the
  guard drops every event for the item, so a failure later leaves the item paused, as
  Requirement 2.10 requires.
- Whether a turn is running is read from the turn events that the harness hooks
  already write to the event log. Nothing queries the harness.
- The commit takes every tracked change and every untracked file that git does not
  ignore, minus a fixed list of files that the-loop itself writes into a worktree as
  machine-local state.
- A second `save` finds the standing already `saved`, commits only what changed, pushes
  only what is not pushed, and edits the comment only if it does not yet say `saved`.

### `resume`

`resume` decides from the lease, builds everything, and writes the lease last. A
failure before the last step leaves the ticket naming the previous owner.

```mermaid
flowchart TD
    A["Full read of the lease"] --> B{"Who owns it?"}
    B -- "this instance, or nobody, or another instance: saved" --> D["Scope check"]
    B -- "another instance: working" --> C{"--take-over?"}
    C -- "no" --> X["Refuse, change nothing"]
    C -- "yes" --> D
    D --> E["Validate repository and branch of the work item's checkout"]
    E --> F["Prepare that checkout at the remote head"]
    F --> G["Read work-item-state.json from it:<br/>pull requests, harness, model, effort"]
    G --> H["Prepare a checkout for each open PR<br/>that sessionPerPr gives its own session"]
    H --> I["Per checkout: un-pause, respawn with<br/>the conversation, or start new"]
    I --> J["Send the resumed message"]
    J --> K["Edit comment: working on this instance"]
    K --> M["Local standing = owner"]
```

- **A local checkout is never overwritten.** If it is behind the remote, it is
  fast-forwarded. If it has commits or changes that the remote lacks, `resume` names it
  and refuses the item.
- **The session choice follows what this machine holds.** A running session is
  un-paused. A recorded session whose process is gone is started again with its
  conversation, by the path `sessions restart` already uses. With no record, the
  session is started by the path `sessions start` already uses, and the resumed message
  follows the normal start prompt.
- **Take-over.** When the previous owner was `working`, `resume` reports that work it
  never pushed cannot be recovered, and logs `checkpoint.taken_over`.
- **Pull requests.** The list comes from the pushed `work-item-state.json`. Whether a
  pull request is open, and the name of its head branch, come from the provider and not
  from the comment.

### `show`

`show` runs the same full read and the same decision as `resume`, then stops. It also
reports a second valid ownership comment if one exists. It reads the local record and
the local checkouts and makes no network write.

## Technology choices

| Choice | Chosen | Alternatives | Why |
|---|---|---|---|
| Where ownership lives | One comment on the ticket, edited in place | A file on the branch; a shared store; the gateway | The ticket is the one place every instance already reads and may write. Chosen by the author on PR #567. |
| Lease lifetime | No expiry; only a `checkpoint` verb changes the owner | A timed lease with a heartbeat | A sleeping machine must not lose its item by silence, and a heartbeat would be a comment edit every few minutes on every ticket. |
| When to check | Daemon start, each event intake, each non-event paste | Only at daemon start; on a timer | Start alone misses a machine that never went down. A timer adds API calls with no event to protect. |
| Cost of the check | One comment read by id; full read at start, in verbs, and on a miss | A full read every time; a cached answer with a time limit | A full read pages through long threads on every event. A cache opens a window in which two instances act. |
| Format of the comment | Bare marker plus visible `Field: value` lines | Hidden payload in an HTML comment; a JSON block | Jira drops a marker's payload. Visible lines are also what a person reads, so there is one text and not two. |
| How the work travels | An ordinary commit with trailers, pushed without force | A hidden ref; a bundle file; a stash | Chosen by the author: visible and attributed. Trailers are the form git itself parses. |
| Local standing | A section in the item's machine-local state file | A field in the portable control record | It states what this machine believes. Decision-141 already says such records count only on the instance that wrote them, and decision-046 keeps local facts off `portable/`. |
| Knowing a turn ended | The turn events already in the event log | Asking the harness; a fixed sleep | The events exist for every supported harness. A sleep is either too short or wasted. |

The durable choices go into **decision-160**, which also states how this work relates
to decision-046 (Requirement 9.4). In short: the local registry stays local, no state
export is added, and the daemon still commits nothing. A checkpoint commit is made only
by a verb that an operator runs.

## UI/UX design

N/A. The work item is a CLI command group with no visual surface.

## Security design

- **AuthN/AuthZ.** The operator is authenticated by holding the machine and its
  credentials, as for every CLI verb. A marked comment counts as an ownership comment
  only when the provider's own metadata says its author is the-loop's account or an
  authorized user. The text of the comment is never used to decide who wrote it.
  `resume` runs the instance's existing scope check before it prepares anything, and
  `--take-over` does not pass that check by itself.
- **Input validation & injection surfaces.** Three inputs are untrusted.
  - *The ownership comment.* It is parsed by a strict line grammar. The instance name
    must match the existing instance-name grammar, and the state must be one of the two
    known words.
  - *Repository and branch names.* Each must pass git's own ref-name rules and must not
    begin with `-`. Every name is passed to git as an argument after an
    end-of-options marker, never through a shell. A repository must be the work item's
    own (for Jira, the repository its project maps to) or the repository of a pull
    request already linked to the item. A branch must already exist on the remote.
    `resume` never creates a branch.
  - *The pushed `work-item-state.json` and commit messages.* The harness, model and
    effort go through the same validation that a normal session start applies. Text
    from these sources reaches a session only inside the resumed message's fenced data
    block.
- **Secrets handling.** No new secret. The verbs use the git and provider credentials
  the instance already has. Events and the comment hold no credential, path, host name
  or conversation id. `save` excludes the files that the-loop writes into a worktree as
  machine-local state, by a fixed list kept in one place, whether or not git ignores
  them.
- **Least privilege.** The verbs need what the instance already has: push to the item's
  branches, and comment on the ticket. Jira's client gains one call, comment edit. The
  guard writes only as the owner. A stood-down instance has no write path to the
  ticket.
- **Fail-closed behaviour.**
  - Ownership unreadable at a check: the event is dropped with reason
    `ownership-unreadable`, nothing starts, and the next event checks again.
  - Ownership unreadable or unwritable in a verb: the verb fails and reports no
    success.
  - A checkout fails in `save`: the lease stays `working`, the item stays paused here.
  - A checkout or a session fails in `resume`: the lease is not edited.
  - Two valid comments: the most recently updated one wins and `show` reports both.
- **Abuse-case coverage.**

| # | Abuse case | Mechanism | Negative test |
|---|---|---|---|
| 1 | A marked comment by a user who is not authorized | Author check on provider metadata | Such a comment, newer than the real one, does not change the owner |
| 2 | A repository outside the item | Allow-list: the item's repository and its linked pull requests | `resume` refuses and runs no clone or fetch for it |
| 3 | A branch that does not exist | Existence check on the remote | `resume` refuses and no branch is created |
| 4 | A ref name with bad characters or a leading `-` | Ref-name validation before any command | The name never reaches a git command |
| 5 | Instruction text in a comment, commit or state file | Fenced data block in the resumed message | The rendered message keeps the text inside the block |
| 6 | A machine-local file of the-loop in the worktree | Fixed exclusion list in `save` | The checkpoint commit lacks the file even when git does not ignore it |
| 7 | `resume` for an item outside this instance's scope | Existing scope check, run first | Refused with and without `--take-over` |
| 8 | A harness, model or effort this instance does not allow | Existing start validation | `resume` refuses to start the session |

## Testing strategy

Unit tests cover the three pure parts: the comment's grammar (round trip, strict
refusal, both providers' rendering), the decision table of `resume` (owner and state
against `--take-over`), and the trailer and ref-name rules. Integration tests run the
verbs against real git repositories on disk, with a local bare repository as the
remote, and a fake ticket provider that stores comments with authors and update times.
Two instance configurations share that remote and that provider, which is enough to
play a move end to end. The scenarios are:

- `Scenario: save then resume on a machine that has never seen the item`
- `Scenario: save is repeated after a rejected push`
- `Scenario: resume on the same machine continues the conversations`
- `Scenario: resume refuses an item another instance is working`
- `Scenario: take-over, then the old machine starts its daemon and stands down`
- `Scenario: the old machine stays up and stands down at its next event`
- `Scenario: a saved item drops events and survives a daemon restart`
- `Scenario: ownership cannot be read, so nothing is delivered`

Each abuse case in the table above has one negative test. The existing parity tests
cover the new command's reference page, its strings, its event types and the
portability class of the new local record. Acceptance is shown by the test run and by
one recorded manual move between two instance configurations on one machine.

## Open questions

None is open. Two choices here go beyond the requirements, and review can change them.

- The check at event intake reads the ownership comment by id and not the whole
  thread. A second ownership comment posted by an authorized user is therefore seen
  only at daemon start, in a `checkpoint` verb, or when the read by id fails.
- For a saved or stood-down item, `sessions resume`, `sessions restart`, `sessions
  start` and `sessions reply` refuse and point to `checkpoint resume`. Requirement 5.5
  says no other verb ends the saved state. This design reads that as a refusal and not
  as a silent no-op.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.
