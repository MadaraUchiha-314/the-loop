<!-- Written per the `the-loop:writing` skill. -->

# Decision 160: git carries a saved work item, and one comment on its ticket names the owner

- **Status:** accepted
- **Date:** 2026-12-07
- **Deciders:** MadaraUchiha-314 (filed the issue, answered the brainstorm's questions
  and approved the requirements and the design on PR #567), the-loop (the design)
- **Work item:** [issue-566](https://github.com/MadaraUchiha-314/the-loop/issues/566)
  (PR #567)
- **Spec:** [`docs/specs/issue-566/`](../specs/issue-566/)
- **Related:** [decision-046](decision-046.md) (state is organised by portability; this
  record states which of its rules stand), [decision-141](decision-141.md) (a work item
  is registered on the instance that accepted it), [decision-110](decision-110.md)
  (instances), [decision-059](decision-059.md) (the deployment owns authentication)

## The short version

`the-loop checkpoint save` stops a work item on one machine and
`the-loop checkpoint resume` continues it on another. Two things carry the item, and
both were already shared: the git remote holds the work, and one comment on the ticket
names the instance that owns it.

```mermaid
flowchart LR
    A["instance laptop"] -- "save: checkpoint commit, push" --> G["git remote"]
    A -- "save: State saved" --> T["ownership comment<br/>on the ticket"]
    G -- "resume: fetch, check out" --> B["instance desktop"]
    T -- "resume: Owner desktop, State working" --> B
    T -- "every check" --> A
```

The main cost is one accepted risk: two instances that resume the same saved item in the
same second can both start. The first writer stands down at its next check.

Check first that the rules of decision-046 still hold as stated under
[How this relates to decision-046](#how-this-relates-to-decision-046).

## Context

Decision-046 made a machine move a hand-written recipe: commit `portable/`, pull it on
the other machine, start the daemon. The recipe moves which items are armed and which
comments were seen. It moves no session, no unfinished work and no statement of which
machine works an item. An operator who closed a laptop and opened a desktop had to push
every branch by hand and stop one daemon before starting the other. When they forgot,
two daemons answered the same ticket.

Issue-566 asks for two verbs that make the move one act on each side, and for the
machine left behind to stay silent without being told.

## Decision

1. **Git carries the work, as a visible commit.** `save` records unfinished work in each
   checkout as one **checkpoint commit** and pushes the branch without force. It is an
   ordinary commit by the operator's git identity, visible in the branch and in its pull
   request. The trailer `The-Loop-Checkpoint: <ref>` is what the-loop recognises it by;
   `The-Loop-Instance: <name>` says where it was made.
2. **One comment on the ticket is the lease.** The comment carries the invisible marker
   `the-loop:ownership` and states, as visible lines, the owner, the state (`working` or
   `saved`), the time of the last change and each checkout's repository and branch. It is
   created when an item's first session starts and is edited in place.
   - **Only the whole form counts.** A comment is the ownership comment only when its
     whole body is the text the-loop writes. A reply that quotes the comment is ignored,
     so a quote can neither change the owner nor block the item.
   - **Metadata decides who wrote it.** The provider must name the-loop's account or an
     authorized user as the author and, when the comment was edited, as the last editor.
     A collaborator can edit any comment, so the author alone proves nothing about the
     text.
   - **A damaged comment blocks every reader.** A comment that has the heading and the
     marker and is not the form is the real comment, damaged. Ownership is then
     unreadable for every instance and every verb. If one reader ignored it, that reader
     would see "no owner" and start the item.
   - **The-loop's own account must be identifiable.** When the provider cannot say which
     account the token belongs to, a comment by an account that is not an authorized user
     cannot be judged. The read is unreadable, and no comment is posted.
3. **Every parsed comment carries a marker that names its purpose.** This is the author's
   rule, set on PR #567: every comment the-loop expects on a work item and parses for
   its logic carries an invisible marker naming what it is for. The ownership comment
   has its own marker and does not reuse another comment's.
4. **The lease has no expiry and no heartbeat.** An instance holds the item until a
   `checkpoint` verb writes another state. A machine that sleeps for a week keeps its
   item unless someone takes it.
5. **The check runs at three moments:** at daemon start, for each event in the work
   item's worker before the acknowledging reaction, and before each start, respawn or
   paste that is not that event.
   - **The intake reads the ticket only when it acts itself:** for a control command, a
     quiz event, a close or a reopen. That read has five seconds. When it is slow or
     fails, the intake finishes on a thread of the work item and the event is not
     dropped. The intake answers the webhook, so a paginated read does not belong on it.
   - **An answer serves one act.** The worker may use the read that the intake made for
     the same delivery. Every other start, respawn or paste reads the ticket itself,
     because another instance may have taken the item since the last answer.
   - **A saved or stood-down item costs no read per event.** The instance refuses it
     from its own record. It reads the ticket of a saved item once at each daemon start,
     and stands down when another instance owns the item by then.
6. **The check fails closed.** When ownership cannot be read, the instance does not act
   for the item. A verb that cannot read or write the comment fails and reports no
   success.
7. **A write is read, write, read again.** Neither provider edits a comment on a
   condition. The read before the write checks the owner and the state that the caller
   decided on, because the same owner in another state is another answer: anyone may
   resume an item its owner saved, and nobody may resume one it works. `save` and
   `resume` check the time of the last change too. When the comment moved, `resume`
   decides again from the comment as it is now. An instance that does not find its own
   name after its write has lost; it undoes what it started and stands down.
8. **One lock per work item is shared by the CLI and the daemon** on a machine, so an
   event the daemon admitted before `save` finishes before the item is marked saved, and
   none is admitted after. `save` holds the lock for its whole run, and `resume` from
   its read of the comment to its last paste. A held lock is not an answer about
   ownership. A worker waits for it for at most 1020 seconds and then drops the event
   with a reason of its own, `item-busy`, not `ownership-unreadable`.
9. **An unnamed instance is called `default` in the lease and cannot `save` or
   `resume`.** Two unnamed machines would read as one owner. `show` works there, and a
   named instance can take an item from `default`.
10. **Hooks are skipped for checkpoint commits and pushes.** A checkpoint records work
    that is unfinished by definition. A commit hook that runs a linter or a test would
    refuse it, and the item could then never be saved.
11. **The MCP tool `checkpoint_resume` cannot take an item over.** A take-over gives up
    what the other machine did not push, so it stays an act of a person at the CLI or
    the HTTP route. The tool has no such input, and a call that carries any input the
   tool does not declare is refused. A dropped argument would turn "take it over" into
   a plain resume without a word.
12. **`resume` is stricter than a normal start about the harness, the model and the
    effort.** The pushed `work-item-state.json` names them, and it is a file anyone with
    push access can write. `resume` refuses to start a session with a choice this
    instance's configuration does not allow. A normal start falls back to the default.
13. **The verbs send the token only to a configured host.** A ref names its own host.
    The three verbs, the lease store and the ownership check refuse a work item whose
    host is not github.com, the instance's own GitHub host or its Jira site. They refuse
    before a client is built, so no request carries the token to a host a caller named.
14. **A checkpoint commit leaves out the instance's own files by where the
    configuration puts them.** A fixed list names the default places under
    `.the-loop/`. `save` adds the state root except `portable/`, the session registry,
    the event log, the env file and the CLI config of the acting instance, each when it
    is in the checkout. Everything else in `.the-loop/` is left out unless it is a
    project file or the branch tracks it. `save` does not scan project files for
    secrets. It lists every untracked file it pushed.
15. **The wait for a running turn is at most 30 minutes.** The item's lock is held for
    the wait, so a caller cannot hold it without limit.
16. **`save` never pushes to the remote's default branch.** A checkout on it that has
    work to publish fails, and the operator creates a branch first. A checkpoint commit
    there would become everybody's history. `save` asks the remote for the default
    branch when the checkout has no record of it, and does not assume a name when the
    remote does not answer.
17. **The pushed state file proposes pull requests and decides nothing.** `resume` uses
    a pull request it lists only on the work item's host and in a repository this
    instance already ties to the item: its own repository, a configured repository, or
    one in this instance's own records. A pull request whose branch lives in a fork gets
    no checkout and no session, and `resume` names it.
18. **`resume` never moves a branch backwards or sideways.** A checkout or a local
    branch with commits the remote lacks is named and left alone. `resume` creates no
    branch from a name read on the ticket.
19. **No harness turn starts before the comment names this instance.** `resume` starts a
    harness with no prompt and sends the first prompt after the write. On any failure
    before that, an error or an interrupt included, it closes the sessions it started.
20. **`resume --all` never selects a stood-down item.** Another instance holds it. After
    a reboot no session runs, so selecting such items would make `--all --take-over`
    take each one back. A stood-down item is resumed by its ref.
21. **The session verbs confirm ownership on the ticket.** `sessions reply`, `restart`,
    `start` and `resume` refuse a saved or stood-down item from the local record. For
    every other item they read the comment first, because the local record still says
    "owner" when another instance took the item and no event came by. `sessions restart
    --dry-run` changes nothing, so it reads nothing.
22. **The HTTP status says what the exit code says.** `200` when every selected item
    succeeded, `409` with the same per-item document when one did not, `400` for a
    request the verb refuses (and for `show` on a host the instance is not configured
    for), `422` for a wait above the limit.

## The accepted risk

Two instances that resume one saved item within the same second can both pass the read
before the write, and both can find their own name for a moment. Both then start work.
The instance whose write came first reads the other's name at its next check: its next
event, its next start, respawn or paste, an operator's session verb, or its next daemon
start. It pauses its sessions and stands down.

Closing the window needs a second lock object: a lock comment, or a lock branch. Either
is a second source of truth beside the ownership comment, which the author ruled out.
The window needs two operators acting on one item in one second, and its outcome is
duplicate work for the time until the next check, not lost work.

Three smaller risks are accepted with it:

- `save` does not look for secrets in project files. It lists every untracked file it
  pushed, so the operator can check.
- A checkpoint commit skips the repository's hooks (decision 10).
- A take-over gives up what the other instance did not push. That is why only a person
  can ask for one (decision 11).

## How this relates to decision-046

Three rules of decision-046 stand unchanged.

- **The session registry stays machine-local.** `resume` builds new session records on
  the machine it runs on. No record is copied. The new local `ownership` section is this
  machine's belief about the lease, so it is local too.
- **There is no `state export` or `state import`.** The verbs move a work item through
  git and the ticket. They read and write no bundle, and `portable/` still travels by
  the recipe in [`docs/cli/state.md`](../cli/state.md).
- **The daemon commits nothing.** No event and no background process creates a commit.

A checkpoint commit does not break the third rule, for three reasons. An explicit
request creates it: `the-loop checkpoint save` at the CLI, `POST /checkpoint/save` or
the `checkpoint_save` tool. The request names the work item, or says `all`. And the
commit goes into the work item's own checkout and branch, where the agent's commits
already go, not into the operator's state repository. It never goes to the default
branch (decision 16), and it leaves out the instance's own files (decision 14), so
`local/` reaches no remote through it. The ownership check, at daemon start and for
events, reads and edits a comment and creates no commit. What decision-046 refused was a
daemon that writes commits into an operator's repository as a side effect of running.
A service that runs `save` for a caller does what the caller asked, once.

Decision-046 called a hand-off "a human moment". It still is one. `save` and `resume`
are the two acts of that moment, with the push and the stop done for the operator.

## How this relates to decision-141

Decision-141 says a work item is registered on the instance that accepted it, and that
a record counts only on the instance that wrote it. The local ownership record follows
the same reading: it states what this instance believes, and it is compared against the
instance's own configured name, never against a name a file supplies.

Ownership is a second, separate question. Registration says whether this instance may
run a lifecycle act for an item. Ownership says whether it acts for the item now. A
saved or stood-down instance keeps its registration and its session records, and stays
silent.

`resume` registers the item where it runs. It records the start under this instance's
name when the item is not started here yet, so the instance that resumed an item is
also registered for it. The scope decision still comes first (decision-110): `resume`
refuses an item outside the instance's scope before it reads the ticket.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Ownership in a file on the branch | An instance would have to fetch every branch before every event. The ticket is the one place every instance already reads |
| Ownership in the gateway or a shared store | The verbs would need a service that many deployments do not run. The requirement is git and the ticket only |
| A timed lease with a heartbeat | A sleeping machine would lose its item by silence, and a heartbeat is a comment edit every few minutes on every ticket |
| A check at daemon start only | It misses the machine that stayed up while another took the item over |
| A hidden ref, a bundle or a stash for the work | The author chose visible and attributed. A hidden ref is work that no reviewer sees |
| A lock comment or a lock branch for the two-writer window | A second source of truth beside the ownership comment |
| Take-over over MCP | An agent could give up another machine's unpushed work |
| `state export` and `state import` | Decision-046 refused them, and nothing here needs them |

## Consequences

- A machine move is `checkpoint save --all` on one side and `checkpoint resume` on the
  other. Nothing is copied by hand.
- A ticket that the-loop works carries one more comment, and a pull request that was
  saved with unfinished work shows a checkpoint commit in its history.
- A machine that comes back after a take-over stays silent for the item without being
  told. Its sessions are paused, not ended, and its checkouts are kept.
- Every event for an item the instance works now costs one read of the known comment
  and of the comments changed since the last check. A provider that cannot list by
  change time is read in full. An event for a saved or stood-down item costs none.
- An event that arrives while a `checkpoint` verb holds the item waits, for at most 1020
  seconds. Past that it is dropped as `item-busy`.
- An instance needs a name to save or resume. A deployment of one unnamed instance works
  as before and gains `show` only.
- `checkpoint resume` is the one way out of the saved and the stood-down state. The
  session verbs that used to restart an item refuse there and name it. For every other
  item they need a readable ticket, so they fail when the ticket system is down.
- A person who edits the ownership comment by hand blocks the item on every instance
  until an authorized user repairs or deletes the comment.
- A token that cannot say which account it belongs to (a GitHub App installation token)
  works only when the comment's author is an authorized user.
- A repository whose hooks must run on every commit gets checkpoint commits that
  skipped them. The commit is marked, so a later hook or a reviewer can find it.
