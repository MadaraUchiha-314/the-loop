---
type: brainstorm
phase: brainstorming
workItem: issue-566
status: draft
approvedBy: []
collaborators: [product-manager, architect]
overrides: {}
---

# Brainstorm: save a work item on one machine and resume it on another

## The short version

Today a work item cannot move between machines by command. The files that travel
(`portable/`, `work-item-state.json`) name no session, no branch and no uncommitted work.
The file that does name the sessions (`local/`) is designed never to travel.

I lean towards two verbs, `the-loop checkpoint save <ref>` and
`the-loop checkpoint resume <ref>`, with git as the only transport. `save` stops the
item's sessions, pushes every branch, parks uncommitted work on a hidden git ref and
posts a small machine-read record on the ticket. `resume` reads that record, rebuilds the
checkouts, starts every session and tells each one it was resumed.

The cost: on a *different* machine each session starts a fresh conversation, because
transcripts stay behind. Seven questions for you are in
[Open questions](#open-questions); Q1 to Q3 shape the requirements most.

```mermaid
sequenceDiagram
    participant A as Machine A
    participant G as GitHub (branches, ticket)
    participant B as Machine B
    A->>A: checkpoint save: stop the item's sessions
    A->>G: push branches, park uncommitted work on a checkpoint ref
    A->>G: post the checkpoint record on the ticket
    B->>G: checkpoint resume: read the record
    G->>B: fetch branches and the checkpoint ref
    B->>B: rebuild checkouts, start sessions, send "you were resumed"
    B->>G: post "resumed on machine B"
    G-->>A: machine A sees the claim and stands down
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

- **Option A: git and the ticket carry everything (leaning).** `save` pushes each
  branch, parks uncommitted work on a hidden ref and posts one record on the ticket.
  `resume` needs only the work-item ref and a configured CLI.
  - For: no new transport, no file to copy by hand, works on a machine that has never
    seen the item, leaves a paper trail on the ticket.
  - Against: conversations do not travel. The record is a comment, which is untrusted
    input that `resume` must validate.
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

- **The CLI commits it to a hidden ref (leaning).** For each checkout, `save` pushes the
  branch as it is. If the tree is dirty, it also builds one commit of the tracked and
  untracked, non-ignored files and pushes it to `refs/the-loop/checkpoints/<slug>/…`.
  `resume` restores those files as uncommitted changes. The pull request shows no WIP
  commit and CI does not run on half-done work. It also works when the agent is hung or
  dead.
- **A WIP commit on the pull-request branch.** Simpler, and visible. It triggers CI and
  review notifications on work the agent did not choose to publish.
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
- **Different machine: start fresh (leaning for the first version).** Each session gets a
  new conversation and a "you were resumed" prompt. The prompt names the graph node, the
  spec folder, the restored uncommitted work and the thread since the save. The-loop
  already runs on the rule that the spec chain and the evidence are the record, and a
  session survives a context reset the same way.
- **Different machine: carry transcripts.** Rejected for the first version for the
  reasons under Option B. It can be added later as an opt-in flag without changing the
  verbs.

### What the verbs are called

- **`the-loop checkpoint save|resume|show <ref>` (leaning).** A noun group matches
  `sessions`, `graph`, `pr`, `ticket` and `handoff`. `show` prints the latest record
  without acting. `--all` covers every item the instance manages, for a machine restart.
- **`the-loop save-checkpoint` / `resume-checkpoint`**, as the issue wrote them. Two
  top-level verbs, and nowhere natural for `show`.
- **`the-loop sessions suspend|revive`.** Rejected: `sessions pause|resume` already
  exist with a different meaning, and the confusion would be constant.

### Who owns the item after a move

Two daemons seeing one item is the real hazard. I lean towards a rule carried by the
ticket itself: `resume` posts a marked "resumed on instance B" comment. When instance A
next reads the thread and finds a claim that is newer than its own sessions, it stands
down: it stops those sessions and stops routing the item. A machine that crashed and
came back later is covered by the same rule. The alternative, a lock in a shared store,
needs the gateway.

## Sketches & notes

**The checkpoint record**, as a marked comment on the ticket. It holds only what the new
machine cannot derive, and nothing machine-local:

- the instance that saved, and when
- the graph node the item was at
- one entry per session (the work item, and each pull request that had its own): the
  repository, the branch, the pushed head, the checkpoint ref when work was parked, and
  the harness, model and effort

It holds no `cwd`, no conversation id and no tmux target. The repository is public, and
decision-046's second reason applies in full.

**`save`, step by step:** stop event delivery for the item; wait a bounded time for a
running turn to end, then stop each harness process; push each branch; park dirty work
on the checkpoint ref; post the record; leave the checkouts in place for
`sessions cleanup`. If a push fails, `save` says which checkout is not saved and exits
non-zero. It never reports a partial save as a save.

**`resume`, step by step:** find the newest valid record; refuse when the item already
has live sessions here; prepare each checkout on its branch; restore parked work; record
the item as started on this instance; start each tmux session and harness; send the
resumed prompt; post the claim comment.

**`resume` with no record** is the crash case. It rebuilds from the ticket and the
linked pull requests alone. Work that was never pushed is lost, and `resume` says so.

**Why the record must be validated.** A ticket comment is untrusted. `resume` should
accept a record only from an authorized user or the-loop's own marked comment, and only
when every branch it names belongs to the work item's repository or to a pull request
already linked to the item. A record must never make `resume` check out an arbitrary
repository.

## Open questions

These are for the author. Each has the answer I would take if you have no preference.

1. **Names.** `the-loop checkpoint save|resume|show`, or the flat `save-checkpoint` and
   `resume-checkpoint` from the issue? *Leaning: the `checkpoint` group.*
2. **Conversations on a new machine.** Is a fresh conversation with a resumed prompt
   acceptable for the first version, with the conversation itself resumed only on the
   same machine? *Leaning: yes.*
3. **Uncommitted work.** Park it on a hidden checkpoint ref, or make a visible WIP
   commit on the pull-request branch? *Leaning: the hidden ref.*
4. **Where the record lives.** A marked comment on the ticket, or `portable/` (which
   needs the state repository tracked)? *Leaning: the ticket comment.*
5. **After `save`.** Should the sessions be stopped (tmux and harness ended, checkouts
   kept), or left running but paused? *Leaning: stopped. A paused harness on a machine
   about to reboot saves nothing.*
6. **`--all`.** Should both verbs take `--all` for a whole-machine restart in this work
   item? *Leaning: yes, it is the reboot case from the issue.*
7. **Stand-down.** Is "the newest resume claim on the ticket wins, and the older
   instance stops its sessions" the ownership rule you want? *Leaning: yes.*

## Leaning / working hypothesis

One `checkpoint` command group, git as the transport, the ticket as the index.
`requirements.md` will likely assert:

- `save` leaves every branch of the item pushed and every dirty tree parked, or fails
  loudly and names what is not saved.
- `save` and `resume` are a pair: a `resume` on a clean machine after a successful
  `save` reproduces each checkout byte for byte for non-ignored files.
- `resume` starts every session the item had and tells each one that it was resumed.
- `resume` on the same machine resumes conversations; on another machine it starts new
  ones.
- `resume` with no record rebuilds from what was pushed, and reports what it could not
  recover.
- No machine-local handle is ever written to the ticket or to git.
- At most one instance works an item: a newer claim makes the older instance stand down.
- A record is accepted only from a trusted author and only for repositories already tied
  to the item.

## Hand-off → requirements

Carried forward: Option A, the hidden checkpoint ref, the two conversation paths, the
record's contents and its validation, the stand-down rule, and the answers to Q1 to Q7.

Left here as the record: the bundle file (B), session fields in `portable/` (C), the
gateway store (D), transcript carrying, agent-made WIP commits and the `sessions
suspend|revive` names.

Out of scope unless you say otherwise: standing sessions, moving the daemon's own
configuration, and carrying the poll ledgers (the new machine baselines from the thread,
as it does today).

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.
