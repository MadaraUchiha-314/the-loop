---
type: design
phase: design
workItem: issue-566
status: approved
approvedBy: ["MadaraUchiha-314"]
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

**HTTP API.** Three operations under the existing `/api/v1`, added to the authored
OpenAPI contract first. Each takes a work-item ref or `all`, and the optional
`instance` that the other keyed operations take on a manager.

| Operation | Method and path | Inputs | Returns |
|---|---|---|---|
| `checkpointSave` | `POST /api/v1/checkpoint/save` | `workItem` or `all`, `waitSeconds` | Per item: the result, and per checkout the repository, branch, pushed head, whether a checkpoint commit was made, and the untracked paths added |
| `checkpointResume` | `POST /api/v1/checkpoint/resume` | `workItem` or `all`, `takeOver` | Per item: the result, and per session the checkout, whether the conversation is new, and whether the head is a checkpoint commit |
| `checkpointShow` | `GET /api/v1/checkpoint` | `workItem` | The document that `checkpoint show --json` prints |

A request that fails for an item returns that item's failure in the same shape, with
the checkout or session and the reason. The HTTP status says whether every item
succeeded, as the CLI's exit code does.

**MCP tools.** Three tools on the existing MCP endpoint: `checkpoint_save`,
`checkpoint_resume` and `checkpoint_show`. They call the same facade as the routes.
`checkpoint_resume` has no take-over input. Taking an item from an instance that is
still marked `working` gives up whatever that instance did not push, so it stays an
act of a person at the CLI or the HTTP API. This follows the policy by which the MCP
interface already leaves out `graph force` and the configuration write.

**SDK.** The SDK gains the three operations, generated from the same contract.

**CLI routing.** When a service is running, the CLI verbs run through it, as the other
service-routed verbs do. Otherwise they run in-process.

**Event log.** Four new event types, each naming the work item and the instance:
`checkpoint.saved`, `checkpoint.resumed`, `checkpoint.taken_over` and
`checkpoint.stood_down`. The existing dropped-event record gains three reasons:
`item-saved`, `not-owner` and `ownership-unreadable`.

**Resumed message.** One new prompt file. Its fixed text says that the work item was
resumed, on which instance and at which process node, whether the conversation is new,
and tells the session to read the thread for what it missed. The commits that hold
unfinished work are listed by commit id only. The message carries no free text from a
comment, a commit message or a pushed file.

### Persisted formats

**The ownership comment.** One comment on the work item, on GitHub or on Jira. It
carries two invisible markers. The first is the existing agent-comment marker, so that
no instance treats the comment as an event. The second is a new ownership marker,
`the-loop:ownership`, which says what the comment is for and by which the system finds
it. This follows a rule the author set on the pull request: every comment that the-loop
expects on a work item and parses for its logic carries an invisible marker that names
its purpose. On GitHub both markers are HTML comments. On Jira, which has no invisible
text, they take the bracketed form that the-loop's other markers already take there. The facts are
visible text, one field per line, in a fixed order:

```text
the-loop ownership (this comment is edited in place)

Owner: laptop
State: working
Changed: 2026-12-07T18:02:11Z
Checkout: work item | MadaraUchiha-314/the-loop | the-loop/issue-566-checkpoint
Checkout: PR #570 | MadaraUchiha-314/the-loop | the-loop/issue-566-impl
```

The system finds the comment by its marker and parses those visible lines. The
marker names the comment and carries no payload, because Jira keeps a marker's name and
drops a payload. A person and the parser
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
to the session registry. It holds this instance's standing for the item, which is `owner`, `saved` or
`stood-down`, and what it last read from the lease. It is local by decision-046:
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
| Service surfaces | The three HTTP operations in the contract and the router, the three MCP tools, the SDK methods, and the CLI's routing through a running service. All call one facade entry per verb | R10 |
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

**What one check costs.** The check at intake reads the known ownership comment and
the comments that changed since this instance's last check. That is enough to see a
take-over, which edits the known comment, and a second ownership comment, which is a
changed comment. A full read of the item's comments runs at daemon start, in every
`checkpoint` verb, whenever the known comment is gone or has lost its marker, and
always on a provider that cannot list comments by change time.

**One operation at a time per item.** Each work item has a lock on this machine that
the daemon and the CLI share. The daemon holds it from the check until the paste,
reaction or session start that the check allowed is done. `save` and `resume` hold it
while they change the local standing and while they pause, start or un-pause sessions.
An operation that the daemon admitted before `save` therefore finishes before `save`
marks the item saved, and none is admitted after.

**A write to the lease is read, write, read again.** GitHub and Jira cannot edit a
comment on a condition, so two instances can write one after the other. Every write
therefore reads the lease immediately before it, refuses if the owner is no longer the
one the decision was made on, and reads the lease again after it. An instance that
does not find its own name in the second read has lost and undoes what it started.
This narrows the window and does not close it. If two operators resume the same saved
item at the same moment, both may pass. The instance whose write came first then
stands down at its next check. The window is stated as a residual risk under
[Open questions](#open-questions).

**What the check may write.** When this instance is the owner and a local checkout's
branch differs from the comment's list, the guard updates the list (Requirement 4.5).
The same update runs when a pull request is linked to the item. A stood-down or saved
instance never writes.

**An item with no comment.** An item that was started before this change has none. The
owner check then creates it for an instance that holds a session, as the first session
start does. If two instances both create one, the most recently updated comment wins
and the other instance stands down at its next check.

### `save`

`save` stops the machine first and publishes second. Pausing stops new input and does
not stop a harness that is in the middle of a turn, so `save` also proves, per
checkout, that what it pushed is what the worktree holds.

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
- When the wait reaches its bound, `save` says so and proceeds, as Requirement 2.3
  requires. The harness may then still be writing. After the push, `save` therefore
  compares the worktree and the local branch head with what it pushed. A checkout that
  changed in between is reported as still being written. It counts as a failed
  checkout: the lease stays `working`, the item stays paused, and a second `save`
  picks up the rest.
- Every provider call, git command and session step in `save` and `resume` has a time
  limit. A step that reaches its limit fails its checkout or session by name and says
  that the limit was reached.
- The commit takes every tracked change and every untracked file that git does not
  ignore, minus a fixed list of files that the-loop itself writes into a worktree as
  machine-local state.
- A second `save` finds the standing already `saved`, commits only what changed, pushes
  only what is not pushed, and edits the comment only if it does not yet say `saved`.

### `resume`

`resume` decides from the lease, builds everything in a held state, writes the lease,
and only then lets the sessions work. A failure before the write leaves the ticket
naming the previous owner and leaves no session of this run working.

The guard's rule, "act only as the owner", applies to the daemon. `resume` is the one
place that acts before this instance is the owner. It is allowed three things there:
to prepare checkouts, to start a harness that has received no prompt, and to keep
sessions paused. Nothing is pasted into a session until the lease names this
instance.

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
    H --> I["Per checkout: keep the running session paused,<br/>or start a harness with no prompt"]
    I --> K["Write the lease: working on this instance<br/>(read, write, read again)"]
    K -- "this instance is named" --> M["Local standing = owner, un-pause"]
    M --> J["Send the start prompt if new,<br/>then the resumed message"]
    K -- "write failed or lost" --> R["Close the sessions this run started,<br/>leave the others paused, exit non-zero"]
    I -- "a checkout or session failed" --> R
```

- **A local checkout is never overwritten.** If it is behind the remote, it is
  fast-forwarded. If it has commits or changes that the remote lacks, `resume` names it
  and refuses the item.
- **The session choice follows what this machine holds.** A running session is
  un-paused. A recorded session whose process is gone is started again with its
  conversation, by the path `sessions restart` already uses. With no record, the
  session is started by the path `sessions start` already uses, and the resumed message
  follows the normal start prompt.
- **No ownership comment.** There is then no branch list. `resume` uses the checkouts
  that this instance already holds for the item. If it holds none, it starts the item
  as a first start does, from the ticket, and reports that it found no saved work.
  In both cases it creates the comment.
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
| Cost of the check | The known comment plus the comments changed since the last check; full read at start, in verbs, and on a miss | A full read every time; the known comment alone; a cached answer with a time limit | A full read pages through long threads on every event. The known comment alone misses a second ownership comment. A cache opens a window in which two instances act. |
| Two writers of the lease | Read, write, read again; the loser undoes its work | A lock comment; a lock branch pushed to git | Neither provider edits a comment on a condition. A second lock object is a second source of truth, which the author ruled out. |
| CLI and daemon on one machine | One lock per work item, shared by both | Rely on the order of checks | A check that passed before `save` could otherwise paste after it. |
| Service surfaces | Routes, MCP tools and SDK over one facade entry per verb; contract authored first | A separate implementation per surface; CLI only | The service already works this way, and one entry keeps the rules identical on every surface. |
| Take-over over MCP | Not offered | Offered like the HTTP route | It gives up another machine's unpushed work. The MCP interface already leaves out acts that are a person's to take. |
| Format of the comment | Invisible marker plus visible `Field: value` lines | Hidden payload in an HTML comment; a JSON block | Jira drops a marker's payload. Visible lines are also what a person reads, so there is one text and not two. |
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
    effort go through the same validation that a normal session start applies. No
    free text from these sources reaches a session. The resumed message is built from
    values that are each checked against a closed form: commit ids must be hexadecimal,
    the process node must be a node of the item's graph, and the instance name must
    match the instance-name grammar. A fence is not relied on, because the text inside
    a fence can close it.
- **Secrets handling.** No new secret. The verbs use the git and provider credentials
  the instance already has. Events and the comment hold no credential, path, host name
  or conversation id. `save` excludes the files that the-loop writes into a worktree as
  machine-local state, by a fixed list kept in one place, whether or not git ignores
  them.
- **Service callers.** The HTTP operations add no authentication of their own. They
  inherit the service's posture: loopback by default, and a gateway that terminates
  authentication when the service is exposed. They are recorded in the audit trail the
  service keeps for its changing operations. The MCP `checkpoint_resume` tool has no
  take-over input, and the facade entry it calls cannot be given one through MCP.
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
  - A checkout or a session fails in `resume`: the lease is not edited, and no session
    receives a prompt.
  - A write to the lease is lost to another instance: this instance undoes what it
    started and stands down.
  - Two valid comments: the most recently updated one wins and `show` reports both.
- **Abuse-case coverage.**

| # | Abuse case | Mechanism | Negative test |
|---|---|---|---|
| 1 | A marked comment by a user who is not authorized | Author check on provider metadata | Such a comment, newer than the real one, does not change the owner |
| 2 | A repository outside the item | Allow-list: the item's repository and its linked pull requests | `resume` refuses and runs no clone or fetch for it |
| 3 | A branch that does not exist | Existence check on the remote | `resume` refuses and no branch is created |
| 4 | A ref name with bad characters or a leading `-` | Ref-name validation before any command | The name never reaches a git command |
| 5 | Instruction text in a comment, commit or state file | The resumed message takes only values of a closed form, never free text | A commit message and a node name that carry instructions do not appear in the rendered message |
| 6 | A machine-local file of the-loop in the worktree | Fixed exclusion list in `save` | The checkpoint commit lacks the file even when git does not ignore it |
| 7 | `resume` for an item outside this instance's scope | Existing scope check, run first | Refused with and without `--take-over` |
| 8 | A harness, model or effort this instance does not allow | Existing start validation | `resume` refuses to start the session |
| 9 | An MCP caller asks for a take-over | The tool has no such input and its binding passes none | A call with an extra take-over argument is refused and the item is not taken |
| 10 | A `checkpoint` operation over HTTP or MCP leaves no trace | The service's audit of changing operations | Each of the two changing operations appears in the audit record |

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
- `Scenario: resume fails at one checkout and no session receives a prompt`
- `Scenario: a second ownership comment by an authorized user is seen at the next event`
- `Scenario: the harness writes after the turn wait ran out, and save reports the checkout`
- `Scenario: resume with no ownership comment and no local checkout starts from the ticket`
- `Scenario: resume starts one session per open pull request that has its own`
- `Scenario: resume refuses a local checkout with work the remote lacks`
- `Scenario: the first session start creates the ownership comment and later changes edit it in place`
- `Scenario: show reports the lease and the local state and changes nothing`
- `Scenario: an existing session verb refuses a saved item and is unchanged for any other item`
- `Scenario: save and resume over the HTTP API give the result of the CLI verbs`
- `Scenario: the MCP tools save, show and resume, and refuse a take-over`

The contract parity test covers the three new operations. Each abuse case in the table
above has one negative test. The existing parity tests
cover the new command's reference page, its strings, its event types and the
portability class of the new local record. Acceptance is shown by the test run and by
one recorded manual move between two instance configurations on one machine.

## Open questions

None is open. One risk is accepted and two choices go beyond what the author asked for.
Review can change all three.

- **Residual risk: two resumes at the same moment.** The lease cannot be written on a
  condition. Two instances that resume one saved item within the same second can both
  start work. The first writer stands down at its next check, which is its next event
  or its next daemon start. Closing the window fully needs a second lock object, which
  this design does not add.
- For a saved or stood-down item, `sessions resume`, `sessions restart`, `sessions
  start` and `sessions reply` refuse and point to `checkpoint resume`. Requirement 5.5
  says no other verb ends the saved state. This design reads that as a refusal and not
  as a silent no-op.

- The MCP `checkpoint_resume` tool cannot take an item over (Requirement 10.3). The
  author asked for MCP tools and did not rule on take-over. The HTTP route and the CLI
  both offer it.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.

### 2026-12-07 — approved

**@MadaraUchiha-314** wrote:

approved with comments

**@MadaraUchiha-314** wrote, on § API and schema
([review comment](https://github.com/MadaraUchiha-314/the-loop/pull/567#discussion_r4836052477)):

What!! I want APIs and MCPs as well pls. Add it to req and update the design

Applied: Requirement 10 in `requirements.md`, and the HTTP API, MCP tools, SDK and CLI
routing under Interfaces above.

**@MadaraUchiha-314** wrote, on § Persisted formats
([review comment](https://github.com/MadaraUchiha-314/the-loop/pull/567#discussion_r4836068794)):

Along with the invisible agent marker comment, it should also have another invisible
comment indicating that this comment is the ownership comment. Principle: any comment
that the-loop expects to see on a work item and parses for its business logic should
have a clear indication, using invisible comments, of what the comment is for.

Applied: § Persisted formats now states the two invisible markers and the rule.
