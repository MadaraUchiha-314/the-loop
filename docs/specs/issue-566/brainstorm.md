---
type: brainstorm
phase: brainstorming
workItem: issue-566
status: approved
approvedBy: ["MadaraUchiha-314"]
collaborators: [product-manager, architect]
overrides: {}
---

# Brainstorm: save a work item on one machine and resume it on another

## The short version

Today a work item cannot move between machines by command. The files that travel
(`portable/`, `work-item-state.json`) name no session, no branch and no uncommitted work.
The file that does name the sessions (`local/`) is designed never to travel.

The direction is two verbs, `the-loop checkpoint save <ref>` and
`the-loop checkpoint resume <ref>`, with git as the only transport. `save` pauses the
item's sessions, commits unfinished work as a visible, marked WIP commit and pushes every
branch. From then on this machine takes no event for the item. `resume` reads the pushed
branches, rebuilds the checkouts, starts every session and tells each one it was resumed.
One comment on the ticket, edited in place, says which instance owns the item.

The cost: on a *different* machine each session starts a fresh conversation, because
transcripts stay behind. The author answered the seven questions on pull request #567;
[Open questions](#open-questions) records all eight answers.

```mermaid
sequenceDiagram
    participant A as Machine A
    participant G as GitHub (branches, ticket)
    participant B as Machine B
    A->>A: checkpoint save: pause the item's sessions
    A->>G: commit unfinished work as a marked WIP commit, push every branch
    A->>G: ownership comment: "saved by A"
    A->>A: hold the item: no event is taken for it any more
    B->>G: checkpoint resume: read the ownership comment
    G->>B: fetch branches and work-item-state.json
    B->>B: rebuild checkouts, start sessions, send "you were resumed"
    B->>G: ownership comment: "owned by B"
    G-->>A: after a crash, A reads the comment and stands down
```

## Problem / opportunity

A machine that runs the-loop gets restarted, crashes, or has to give a work item to
another machine. Each of the three loses something different today.

- **A planned move** has a documented recipe (`docs/cli/state.md` § The hand-off): stop
  the daemon, commit `.the-loop/portable/` by hand, pull on the new machine, start. The
  new machine then waits for the next event before it spawns anything. It knows nothing
  of the old sessions, their branches or their uncommitted work.
- **A reboot of the same machine** kills tmux. Each session comes back only when its
  next event arrives, one at a time, and a session with no pending event stays dead.
- **A crash** is the reboot case with no warning, so nothing was saved first.

The issue asks for one pair of commands that covers these: one saves, one resumes from
the save.

## Context & constraints

The issue assumes `portable/` holds the item's pull requests and sessions. It does not,
and that changes the shape of the work. The table shows where each fact lives today.

| What a resume needs | Where it is today | Travels? |
|---|---|---|
| Control record, poll ledgers, Slack thread, collaborators | `<state.root>/portable/<slug>.json` | Only when the operator tracks the folder in git and commits by hand. This deployment ignores it. |
| Graph position, phase choices, the list of pull requests | `docs/specs/<id>/work-item-state.json` on the item's branch | Only once the agent has committed and pushed it. |
| Sessions: harness, conversation id, `cwd`, tmux target, model, effort | `<state.root>/local/<slug>.json` | Never, by design (decision-046). |
| The work item's own branch name, before a pull request exists | Nowhere. The checkout starts detached and the agent names a branch. | No. |
| Uncommitted and unpushed work | The worktree only. Nothing in the CLI commits or pushes. | No. |
| Conversation transcripts | `~/.claude/projects/<path-of-cwd>/<id>.jsonl`; Codex rollout files | No. A Claude transcript is also keyed by the absolute checkout path. |

Five existing rules constrain any design.

1. **A session record must not be copied** (decision-046). A copied record counts as
   live, so the duplicate guard refuses the spawn the new machine needs. It also puts an
   absolute path and a resume id in a repository.
2. **The daemon never commits on the operator's behalf** (decision-046). That decision
   also rejected a `state export/import` bundle as "a second, weaker transport".
3. **`sessions pause` does not stop anything.** It flips a status so that events are not
   delivered. The harness keeps running, and missed events are not replayed.
4. **Instances never talk to each other** (`docs/capabilities/instances.md`). Two
   machines that poll the same repository both see every event. Nothing today stops both
   from working one item.
5. **A control record counts only on the instance that wrote it** (decision-141). A
   record copied from another instance grants nothing there.

Two existing pieces are reusable. `sessions restart` already relaunches a session in
place with its conversation resumed and a notice to the agent. The respawn path
(issue-564) already re-prepares a missing checkout at the same path.

"Checkpoint" already has a meaning in the-loop: the agent's rule to tick tasks and commit
work before it compacts its context (decision-027). The new verbs widen that word from
one conversation to one work item. I think the two meanings are close enough to share it.

## Ideas & options

### How the state travels

- **Option A: git carries the work, the ticket says who owns it (chosen).** `save`
  commits unfinished work and pushes each branch. One comment on the ticket names the
  owning instance. `resume` needs only the work-item ref and a
  configured CLI.
  - For: no new transport, no file to copy by hand, works on a machine that has never
    seen the item, and nothing in git is repeated on the ticket.
  - Against: conversations do not travel. The comment and the pushed branches are
    input that `resume` must validate before it acts on them.
- **Option A, first draft: a full checkpoint record as a ticket comment.** Rejected by
  the author (Q4): it repeats on the ticket what git already holds. Ownership alone is
  not in git, so it may live there.
- **Option B: a bundle file.** `save` writes one archive with the session records,
  transcripts and a git bundle; the operator copies it; `resume` unpacks it.
  - For: carries conversations.
  - Against: decision-046 rejected it. Transcripts hold whatever the agent read,
    including secrets. A Claude transcript only resumes at the same absolute path. The
    operator must move a file by hand, which a crash makes impossible.
- **Option C: put the session half into `portable/`.** Extend the portable record with
  session, branch and harness fields and keep the manual commit.
  - Against: it needs the operator's state repository to be tracked, and this deployment
    does not track it. It also breaks the directory boundary that decision-046 drew.
- **Option D: a shared store (the gateway).** Hold the checkpoint in the gateway.
  - Against: most deployments run no gateway. It can become a second home for the same
    record later.

### How uncommitted work is saved

- **A visible WIP commit on each branch (chosen, Q3).** For each checkout with
  uncommitted work, `save` makes one ordinary commit of the tracked and the untracked,
  non-ignored files, then pushes the branch. The commit message says it is a the-loop
  checkpoint and names the instance. A trailer marks it machine-readably, so the-loop
  knows the commit is unfinished work: `resume` tells the agent so, and a later gate can
  refuse to treat it as finished. The cost is accepted: the pull request shows the
  commit, and CI runs on it.
- **A hidden checkpoint ref.** My first leaning. Rejected by the author: a visible,
  attributed commit is clearer than work parked where nobody looks.
- **Ask each agent to commit and push.** The agent picks a clean stopping point. It is
  slow, it needs a live and responsive session, and its outcome cannot be checked without
  the first option's logic anyway.

This is an explicit operator command acting on the work item's own branches. It is not
the daemon committing into the operator's repository, so I read it as outside the rule
in decision-046. The design will record that as a new decision.

### What happens to the conversations

- **Same machine (reboot, crash): resume them.** The local records and transcripts are
  still on disk, so `resume` relaunches every session with its conversation, as
  `sessions restart` does today. It does so at once, not when the next event arrives.
- **Different machine: start fresh (chosen, Q2).** Each session gets a
  new conversation and a "you were resumed" prompt. The prompt names the graph node, the
  spec folder, the restored uncommitted work and the thread since the save. The-loop
  already runs on the rule that the spec chain and the evidence are the record, and a
  session survives a context reset the same way.
- **Different machine: carry transcripts.** Rejected for the first version for the
  reasons under Option B. It can be added later as an opt-in flag without changing the
  verbs.

### What the verbs are called

- **`the-loop checkpoint save|resume|show <ref>` (chosen, Q1).** A noun group matches
  `sessions`, `graph`, `pr`, `ticket` and `handoff`. `show` prints the latest record
  without acting. `--all` covers every item the instance manages, for a machine restart.
- **`the-loop save-checkpoint` / `resume-checkpoint`**, as the issue wrote them. Two
  top-level verbs, and nowhere natural for `show`.
- **`the-loop sessions suspend|revive`.** Rejected: `sessions pause|resume` already
  exist with a different meaning, and the confusion would be constant.

### Who owns the item after a move

Two daemons seeing one item is the real hazard. The author's rule (Q7): once `save` has
run, it must be clear that this machine has stopped working the item, and it must not
take or acknowledge any further event for it.

So `save` puts the item in a **held** state on the saving machine. While it is held, no
event is delivered, acknowledged or answered, and no session is respawned. `sessions
list` and `checkpoint show` say that the item is held and since when. Only `checkpoint
resume`, run on that machine, lifts the hold.

`save` leaves the sessions **paused**, not ended (Q5): tmux and the harness keep
running. If the machine does not reboot, `resume` lifts the hold and tells the same
sessions to continue. If it does, `resume` relaunches them.

That covers a planned move. The crash case (Q8) is machine A dying with no `save`, B
resuming, and A coming back believing it owns the item. The author agreed that A stands
down, and then offered a better carrier for the rule than git: the ticket.

So the-loop keeps **one ownership comment** on the work item, marked and edited in
place. It says which instance owns the item, whether the item is being worked or is
saved, and since when. `save` sets it to "saved by A". `resume` sets it to "owned by
B". An instance that finds another owner there stands down: it takes no event for the
item and respawns nothing. The comment is the source of truth when resuming.

The ticket beats a pushed file for this one fact. Every instance already reads the
thread. The comment exists before any branch does. One comment covers an item whose
pull requests span several repositories.

## Sketches & notes

**What `resume` reads, and where it is.** The ticket holds ownership and nothing that
git already holds (Q4, as the author later refined it).

| Fact | Where `resume` finds it |
|---|---|
| Which instance owns the item, whether it is worked or saved, and since when | the ownership comment on the work item |
| The branch of each checkout | the ownership comment, as a pointer (my addition, proposed on the pull request) |
| The pull requests, the harness, model and effort, the graph node | `work-item-state.json` on the item's branch, as today |
| The unfinished work | the WIP commit at the head of each branch |
| Which commits are checkpoint commits | the trailer on each commit |

The ownership comment holds no `cwd`, no conversation id and no tmux target. The
repository is public, and decision-046's second reason applies in full.

**`save`, step by step:** hold the item so that no event is taken; pause its sessions;
wait a bounded time for a running turn to end; commit unfinished work with the
checkpoint trailer; push each branch; set the ownership comment to "saved by this
instance". If a push fails, `save` says which checkout is not saved, leaves the comment
unchanged and exits non-zero. It never reports a partial save as a save.

**`resume`, step by step:** read the ownership comment; refuse when another instance
owns a *working* item, unless told to take it over; find the item's branches; prepare
each checkout; lift the hold or record the item as started on this instance; start each
tmux session and harness, or un-pause the ones still running; send the resumed prompt,
which names the WIP commit; set the ownership comment to "owned by this instance".

**`resume` with no `save`** is the crash case. It rebuilds from the pushed branches
alone. Work that was never pushed is lost, and `resume` says so.

**Why both inputs must be validated.** A ticket comment is untrusted, and anyone who can
push to a branch can write `work-item-state.json`. `resume` should accept the ownership
comment only when the-loop or an authorized user wrote it, and should act only on
branches of the work item's own repository or of a pull request already linked to the
item. Both are data, never a command to run or a path to open.

## Open questions

The author answered all eight on pull request #567. No question is open.

| # | Question | Answer (MadaraUchiha-314, pull request #567) |
|---|---|---|
| 1 | The `checkpoint save\|resume\|show` group, or the flat names from the issue? | The `checkpoint` group. |
| 2 | Is a fresh conversation acceptable on a new machine? | Yes. |
| 3 | A hidden checkpoint ref, or a visible WIP commit? | A visible WIP commit, clearly attributed, that the-loop knows is WIP. |
| 4 | Is the record a ticket comment, or in `portable/`? | Neither. Do not repeat on the ticket what git holds; push it to the branch. |
| 5 | After `save`, are the sessions stopped or paused? | Paused. |
| 6 | Do both verbs take `--all`? | Yes. |
| 7 | Who owns the item after a move? | After `save`, the machine has clearly stopped working the item and takes no further event for it. |

**Q8, the crash case.** Machine A dies with no `save`, B resumes, A comes back. Should A
stand down when the pushed state says another instance holds the item, or is "the
operator runs `sessions cleanup` on A" enough for the first version? **Answer
(MadaraUchiha-314, pull request #567): agreed with the proposal. A stands down.**

**A later refinement of Q4 and Q8 (MadaraUchiha-314, pull request #567).** The author is
also content to keep, on the ticket, the metadata that says which instance owns and is
working the item: one comment with a marker, updated in place, used as the source of
truth when resuming. I took it, for the reasons under "Who owns the item after a move".

## Leaning / working hypothesis

One `checkpoint` command group. Git carries the work; one comment on the ticket says
who owns it.
`requirements.md` will likely assert:

- `save` leaves every branch of the item pushed, with unfinished work in a marked WIP
  commit, or fails loudly and names what is not saved.
- After `save`, the saving machine takes, acknowledges and answers no event for the
  item, and says so wherever it reports the item.
- `save` and `resume` are a pair: a `resume` on a clean machine after a successful
  `save` reproduces each checkout byte for byte for non-ignored files.
- `resume` starts every session the item had and tells each one that it was resumed and
  which commit is unfinished work.
- `resume` on the same machine resumes conversations; on another machine it starts new
  ones.
- `resume` with no `save` rebuilds from what was pushed, and reports what it could not
  recover.
- No machine-local handle is written to git or to the ticket, and the ticket repeats
  nothing that git holds.
- One ownership comment on the work item, edited in place, is the source of truth for
  which instance owns the item.
- At most one instance works an item: an instance stands down when the ownership
  comment names another instance.
- The ownership comment is accepted only from the-loop or an authorized user.
- `resume` acts only on branches already tied to the item.
- Both verbs take `--all`.

## Hand-off → requirements

Carried forward: Option A, the visible WIP commit and its trailer, the ownership
comment on the ticket, the held state, paused sessions, the two conversation paths,
validation of both inputs, `--all`, and the stand-down rule for the crash case.

Left here as the record: the bundle file (B), session fields in `portable/` (C), the
gateway store (D), a full checkpoint record on the ticket, ownership in
`work-item-state.json`, the hidden checkpoint ref, ending the
sessions on `save`, transcript carrying, agent-made WIP commits and the `sessions
suspend|revive` names.

Out of scope unless you say otherwise: standing sessions, moving the daemon's own
configuration, and carrying the poll ledgers (the new machine baselines from the thread,
as it does today).

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.

### 2026-12-07 — approved

**@MadaraUchiha-314** wrote:

approved
