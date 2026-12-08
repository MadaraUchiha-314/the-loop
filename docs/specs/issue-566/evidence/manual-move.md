---
type: evidence
workItem: "issue-566"
---

# T11 — one manual move between two instances, with the real CLI

Run at commit `66650a97` with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and
`THE_LOOP_CLI_CONFIG` unset. Exit code of the driver: 0.

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG uv run python <scratch>/manual-move/driver.py
```

## The procedure

A driver script (copied at the end of this file) builds, in a fresh temporary
directory, one bare git repository as the remote and two instances, `alpha` and `beta`.
Each has its own CLI config file, state root and workspace root. The driver then calls
the CLI entry point, `the_loop.cli.main(["--config", <the acting instance's file>, ...])`,
once per command, in one process, and prints each command with its output and exit
code. The temporary directory is printed as `<tmp>`. The driver sets `HOME` to a
directory under `<tmp>`, so nothing of the operator's is read or written.

| Part | Real or fake |
|---|---|
| The CLI: `cli.main`, the argument rules, the `checkpoint` and `sessions` command modules, the routing decision, the rendering, the exit code | real |
| The core verbs (`save`, `resume`, `show`), the lease store, the ownership guard, the session registry and the local standing on disk, the event log | real |
| git: the bare remote, the clones, the checkpoint commit, the push, the checkout on `beta` (a real `Workspace` clone; `https://github.com/octo/repo.git` is mapped to the bare remote with `insteadOf`) | real |
| The ticket: `FakeLeaseProvider(path=<tmp>/ticket.json)`. Each instance builds its own provider on the one file. The driver replaces `core.lease.store_for` (there is no production hook) | fake |
| tmux and the harness: `HeldTmux` and the stub adapter of `checkpoint_machines.make_machine`, handed to the verbs as `runner` and `dispatcher` | fake |
| Pull-request state: `FakeGitHubClient`. A call that reaches GitHub raises, as under the test suite | fake |

Steps that the CLI entry point could not drive, and what ran in their place:

- **Starting the item on `alpha`.** A real start needs a daemon and a harness. The
  checkout is made by the test helper (a real `git clone` and push of the branch) and
  the session is registered with the real `the-loop sessions register`. That verb
  records no tmux target, because a daemon's spawn writes it. The driver adds the
  target to the record and tells the tmux double that the process runs.
- **The daemon's start-up check on `alpha`.** No CLI verb runs it alone; it is what
  `the-loop start` calls. The driver calls `ownership_guard.check_at_start(config)`,
  the same function, with the configuration read from `alpha`'s file.
- **`sessions` verbs** run with `THE_LOOP_SERVICE_LOCAL=1` (the suite's seam), because
  they otherwise start a control-plane service. The `checkpoint` verbs run without it:
  each config names a port on which nothing listens, so the verbs find no service and
  run in-process, which is the production path on a machine where nothing runs.

Steps 1 to 12 are the planned move (save on `alpha`, resume on `beta`, then `alpha`'s
start-up check). Steps 13 to 16 are an addition: a second item that `alpha` works and
never saves, which `beta` takes with `--take-over`.

This is the second run. The first, at commit `5d48a110`, found that `alpha` did not
stand down after save then resume, and that the resumed message after a take-over
spoke of a save. Both were fixed in `9d3c6042`. This record replaces the earlier ones; it was made at
`66650a97`, after the review rounds. The driver needed no change, and its output differs
from the run at `4b72d6fa` only in a new `editor` field in the fake ticket's file.

## The run

### Step 1 — alpha starts the item: a checkout and a registered session

```text
checkout (helper, real git clone): <tmp>/alpha/workspace/the-loop-issue-15 on the-loop/issue-15

[alpha]$ the-loop sessions register --work-item github:octo/repo#15 --harness claude --harness-session-id conv-alpha-15 --cwd <tmp>/alpha/workspace/the-loop-issue-15
registered github:octo/repo#15 -> claude:conv-alpha-15
(exit 0)
(driver) tmux target recorded: loop-github-octo-repo-15; the tmux double reports it live
```

### Step 2 — unfinished work in alpha's checkout

```text
$ (cd <tmp>/alpha/workspace/the-loop-issue-15 && git status --short --untracked-files=all)
 M README.md
?? notes/new.txt
```

### Step 3 — show on alpha, before the save

```text
[alpha]$ the-loop checkpoint show github:octo/repo#15
github:octo/repo#15 on instance alpha
ownership: the work item has no ownership comment
this instance: unknown
  session for work item (github:octo/repo#15): active, running
  checkout for work item: <tmp>/alpha/workspace/the-loop-issue-15, branch the-loop/issue-15; has changes that are not pushed; the branch head is not a checkpoint commit
resume here: proceeds, and creates the ownership comment
(exit 0)
```

### Step 4 — save on alpha

```text
[alpha]$ the-loop checkpoint save github:octo/repo#15
github:octo/repo#15: save on instance alpha
  checkout for work item: octo/repo, branch the-loop/issue-15, pushed head 265388d4a1fbd7cb16275fb2d66dd660b2fd5c61, checkpoint commit made: yes
    added untracked file: notes/new.txt
saved: github:octo/repo#15 is saved by this instance, and its sessions are paused
(exit 0)

ticket after the save:
--- comment 1001 by the-loop-bot, created 2026-12-07T18:00:01Z, updated 2026-12-07T18:00:01Z
the-loop ownership (this comment is edited in place)

Owner: alpha
State: saved
Changed: 2026-12-08T12:23:08Z
Checkout: work item | octo/repo | the-loop/issue-15

🤖 _the-loop, autonomous comment_
<!-- the-loop:agent-comment -->
<!-- the-loop:ownership -->
```

### Step 5 — show on both

```text
[alpha]$ the-loop checkpoint show github:octo/repo#15
github:octo/repo#15 on instance alpha
ownership: alpha, saved, last changed 2026-12-08T12:23:08Z
  work item: octo/repo, branch the-loop/issue-15
this instance: saved
  session for work item (github:octo/repo#15): paused, running
  checkout for work item: <tmp>/alpha/workspace/the-loop-issue-15, branch the-loop/issue-15; everything is pushed; the branch head is a checkpoint commit
resume here: proceeds; this instance is the owner
(exit 0)

[alpha]$ the-loop checkpoint show github:octo/repo#15 --json
{
  "workItem": "github:octo/repo#15",
  "instance": "alpha",
  "lease": {
    "status": "found",
    "owner": "alpha",
    "state": "saved",
    "changed": "2026-12-08T12:23:08Z",
    "checkouts": [
      {
        "label": "work item",
        "repository": "octo/repo",
        "branch": "the-loop/issue-15"
      }
    ],
    "commentId": "1001",
    "commentUrl": "https://tickets.example/comment/1001",
    "reason": "",
    "duplicates": []
  },
  "local": {
    "standing": "saved",
    "owner": "alpha",
    "leaseState": "saved",
    "commentId": "1001",
    "checkedAt": "2026-12-08T12:23:08Z",
    "changedAt": "2026-12-08T12:23:08Z",
    "sessions": [
      {
        "ref": "github:octo/repo#15",
        "label": "work item",
        "status": "paused",
        "harness": "claude",
        "checkout": "<tmp>/alpha/workspace/the-loop-issue-15",
        "tmuxTarget": "loop-github-octo-repo-15",
        "process": "live",
        "running": true
      }
    ],
    "checkouts": [
      {
        "label": "work item",
        "path": "<tmp>/alpha/workspace/the-loop-issue-15",
        "repository": "octo/repo",
        "branch": "the-loop/issue-15",
        "exists": true,
        "error": "",
        "head": "265388d4a1fbd7cb16275fb2d66dd660b2fd5c61",
        "dirty": false,
        "ahead": 0,
        "behind": 0,
        "unpushed": false,
        "headIsCheckpoint": true
      }
    ]
  },
  "resume": {
    "decision": "proceed",
    "takeOver": false,
    "alreadyOwner": true,
    "createsComment": false,
    "previousOwner": "",
    "previousOwnerWorking": false,
    "detail": ""
  }
}
(exit 0)

[beta]$ the-loop checkpoint show github:octo/repo#15
github:octo/repo#15 on instance beta
ownership: alpha, saved, last changed 2026-12-08T12:23:08Z
  work item: octo/repo, branch the-loop/issue-15
this instance: unknown
  no session here
  no checkout here
resume here: proceeds, taking the item alpha saved
(exit 0)

[beta]$ the-loop checkpoint show github:octo/repo#15 --json
{
  "workItem": "github:octo/repo#15",
  "instance": "beta",
  "lease": {
    "status": "found",
    "owner": "alpha",
    "state": "saved",
    "changed": "2026-12-08T12:23:08Z",
    "checkouts": [
      {
        "label": "work item",
        "repository": "octo/repo",
        "branch": "the-loop/issue-15"
      }
    ],
    "commentId": "1001",
    "commentUrl": "https://tickets.example/comment/1001",
    "reason": "",
    "duplicates": []
  },
  "local": {
    "standing": "unknown",
    "owner": "",
    "leaseState": "",
    "commentId": "",
    "checkedAt": "",
    "changedAt": "",
    "sessions": [],
    "checkouts": []
  },
  "resume": {
    "decision": "proceed",
    "takeOver": false,
    "alreadyOwner": false,
    "createsComment": false,
    "previousOwner": "alpha",
    "previousOwnerWorking": false,
    "detail": ""
  }
}
(exit 0)
```

### Step 6 — sessions list on alpha: the saved standing

```text
[alpha]$ the-loop sessions list
Work item            Harness  Model  Session id     Tmux                      Status  State        Control  Last event  Ownership                 
github:octo/repo#15  claude   -      conv-alpha-15  loop-github-octo-repo-15  paused  not watched  -        -           saved 2026-12-08T12:23:08Z
(exit 0)
```

### Step 7 — resume on beta, which has never seen the item

```text
[beta]$ the-loop checkpoint resume github:octo/repo#15
github:octo/repo#15: resume on instance beta
  checkout for work item: <tmp>/beta/ws/.work-items/github-octo-repo-15/github.com/octo/repo, octo/repo, branch the-loop/issue-15, head 265388d4a1fbd7cb16275fb2d66dd660b2fd5c61
  session for work item (github:octo/repo#15): checkout <tmp>/beta/ws/.work-items/github-octo-repo-15/github.com/octo/repo; new conversation: yes; branch head is a checkpoint commit: yes
resumed: github:octo/repo#15 is working on this instance
(stderr) no GitHub token: set GH_TOKEN or GITHUB_TOKEN — session announcements are a no-op (set the token or routing.announce.enabled: false)
(exit 0)

beta's tmux double, harness starts (ref, prompt, cwd, resume): [('github:octo/repo#15', '', '<tmp>/beta/ws/.work-items/github-octo-repo-15/github.com/octo/repo', False)]
--- paste 1 into loop-github-octo-repo-15 (97 lines):
# the-loop auto-execute: github:octo/repo#15

- Triggering event: `issues` (action: `control-start`) in octo/repo
- Delivery id: `checkpoint-resume-145d5ba7-dc77-4372-b5ec-1d5ac33e23d6`
[...]
the-loop process state for issue-15:
  node: phase-selection (phase: phase-selection) — status: pending
  NOT ENTERED YET — the-loop has not placed this work item on any node. Do not start a phase, write a spec artifact, set a phase label or open a pull request: the loop delivers this node's assignment into this conversation when it enters it
[...]
--- paste 2 into loop-github-octo-repo-15 (11 lines):
[the-loop] This work item was resumed on the instance `beta`.

This is a new conversation: you do not have the context of the session that worked this item before. The prompt before this message is the normal start for the item. Follow it, and take the state of the branch as work in progress.

The head of your checkout's branch is a checkpoint commit. the-loop committed unfinished work there when the item was saved, and nobody reviewed it. Its commit id:
- `265388d4a1fbd7cb16275fb2d66dd660b2fd5c61`
Continue from that work. Do not treat it as a finished change.

Events that arrived before this resume, while no session here was taking them, were not delivered to you and will not be replayed. Read the work item's thread, and the thread of your pull request if you have one, from the last comment you remember, and act on what you missed.

Every value in this message was filled in by the-loop. No text in it comes from a comment, a commit message or a file in the repository.
```

### Step 8 — the two checkouts

```text
## alpha: <tmp>/alpha/workspace/the-loop-issue-15

$ (cd <tmp>/alpha/workspace/the-loop-issue-15 && git status --short --untracked-files=all)
(no output)

$ (cd <tmp>/alpha/workspace/the-loop-issue-15 && git log -1 --format=%H%n%B)
265388d4a1fbd7cb16275fb2d66dd660b2fd5c61
the-loop checkpoint: unfinished work on github:octo/repo#15

The-Loop-Checkpoint: github:octo/repo#15
The-Loop-Instance: alpha

$ (cd <tmp>/alpha/workspace/the-loop-issue-15 && git ls-files)
.gitignore
README.md
notes/new.txt

$ (cd <tmp>/alpha/workspace/the-loop-issue-15 && cat README.md notes/new.txt)
seed, changed on alpha
half an idea

## beta: <tmp>/beta/ws/.work-items/github-octo-repo-15/github.com/octo/repo

$ (cd <tmp>/beta/ws/.work-items/github-octo-repo-15/github.com/octo/repo && git status --short --untracked-files=all)
(no output)

$ (cd <tmp>/beta/ws/.work-items/github-octo-repo-15/github.com/octo/repo && git log -1 --format=%H%n%B)
265388d4a1fbd7cb16275fb2d66dd660b2fd5c61
the-loop checkpoint: unfinished work on github:octo/repo#15

The-Loop-Checkpoint: github:octo/repo#15
The-Loop-Instance: alpha

$ (cd <tmp>/beta/ws/.work-items/github-octo-repo-15/github.com/octo/repo && git ls-files)
.gitignore
README.md
notes/new.txt

$ (cd <tmp>/beta/ws/.work-items/github-octo-repo-15/github.com/octo/repo && cat README.md notes/new.txt)
seed, changed on alpha
half an idea

same head on both: True
remote branch head: 265388d4a1fbd7cb16275fb2d66dd660b2fd5c61
```

### Step 9 — show on both, after the resume

```text
[alpha]$ the-loop checkpoint show github:octo/repo#15
github:octo/repo#15 on instance alpha
ownership: beta, working, last changed 2026-12-08T12:23:08Z
  work item: octo/repo, branch the-loop/issue-15
this instance: saved
  session for work item (github:octo/repo#15): paused, running
  checkout for work item: <tmp>/alpha/workspace/the-loop-issue-15, branch the-loop/issue-15; everything is pushed; the branch head is a checkpoint commit
resume here: refuses, because beta is working the item; `--take-over` takes it, and work beta has not pushed cannot be recovered
(exit 0)

[beta]$ the-loop checkpoint show github:octo/repo#15
github:octo/repo#15 on instance beta
ownership: beta, working, last changed 2026-12-08T12:23:08Z
  work item: octo/repo, branch the-loop/issue-15
this instance: owner
  session for work item (github:octo/repo#15): active, running
  checkout for work item: <tmp>/beta/ws/.work-items/github-octo-repo-15/github.com/octo/repo, branch the-loop/issue-15; everything is pushed; the branch head is a checkpoint commit
resume here: proceeds; this instance is the owner
(exit 0)
```

### Step 10 — alpha's daemon start-up check (ownership_guard.check_at_start)

```text
(no CLI verb runs this check alone: it is the call `the-loop start` makes)
github:octo/repo#15 is owned by instance beta, not by this one (alpha); standing down — its sessions are paused, and only `the-loop checkpoint resume` here takes it back
not acting on github:octo/repo#15: not-owner
github:octo/repo#15: outcome=owned-elsewhere act=False reason='not-owner' owner='beta'
github:octo/repo#15: session paused here: True
alpha's tmux double: killed [], pasted []
```

### Step 11 — sessions list on alpha, and a second save there

```text
[alpha]$ the-loop sessions list
Work item            Harness  Model  Session id     Tmux                      Status  State        Control  Last event  Ownership    
github:octo/repo#15  claude   -      conv-alpha-15  loop-github-octo-repo-15  paused  not watched  -        -           owned by beta
(exit 0)

[alpha]$ the-loop checkpoint save github:octo/repo#15
github:octo/repo#15: save on instance alpha
REFUSED: github:octo/repo#15 was not saved and nothing was changed: the ownership comment says instance beta holds github:octo/repo#15
(exit 1)
```

### Step 12 — the ownership comment as the ticket file stores it

```text
--- comment 1001 by the-loop-bot, created 2026-12-07T18:00:01Z, updated 2026-12-07T18:00:02Z
the-loop ownership (this comment is edited in place)

Owner: beta
State: working
Changed: 2026-12-08T12:23:08Z
Checkout: work item | octo/repo | the-loop/issue-15

🤖 _the-loop, autonomous comment_
<!-- the-loop:agent-comment -->
<!-- the-loop:ownership -->
```

### Step 13 — second item, no save: alpha works it, with a commit it never pushed

```text
checkout (helper, real git clone): <tmp>/alpha/workspace/the-loop-issue-16 on the-loop/issue-16

[alpha]$ the-loop sessions register --work-item github:octo/repo#16 --harness claude --harness-session-id conv-alpha-16 --cwd <tmp>/alpha/workspace/the-loop-issue-16
registered github:octo/repo#16 -> claude:conv-alpha-16
(exit 0)
(driver) tmux target recorded: loop-github-octo-repo-16; the tmux double reports it live
(no CLI verb runs this check alone: it is the call `the-loop start` makes)
not acting on github:octo/repo#15: not-owner
github:octo/repo#15: outcome=owned-elsewhere act=False reason='not-owner' owner='beta'
github:octo/repo#16: outcome=act act=True reason='' owner='alpha'
github:octo/repo#15: session paused here: True
github:octo/repo#16: session paused here: False
alpha's tmux double: killed [], pasted []

[alpha]$ the-loop checkpoint show github:octo/repo#16
github:octo/repo#16 on instance alpha
ownership: alpha, working, last changed 2026-12-08T12:23:08Z
  work item: octo/repo, branch the-loop/issue-16
this instance: owner
  session for work item (github:octo/repo#16): active, running
  checkout for work item: <tmp>/alpha/workspace/the-loop-issue-16, branch the-loop/issue-16; has changes that are not pushed; the branch head is not a checkpoint commit
resume here: proceeds; this instance is the owner
(exit 0)
```

### Step 14 — beta resumes it: refused, then with --take-over

```text
[beta]$ the-loop checkpoint resume github:octo/repo#16
github:octo/repo#16: resume on instance beta
REFUSED: github:octo/repo#16 was not resumed: instance alpha is working github:octo/repo#16; `the-loop checkpoint resume github:octo/repo#16 --take-over` takes it, and work alpha has not pushed cannot be recovered
(exit 1)

[beta]$ the-loop checkpoint resume github:octo/repo#16 --take-over
github:octo/repo#16: resume on instance beta
  checkout for work item: <tmp>/beta/ws/.work-items/github-octo-repo-16/github.com/octo/repo, octo/repo, branch the-loop/issue-16, head 8f88caa15b3c65179a50be5fbd5b2782dfee300f
  session for work item (github:octo/repo#16): checkout <tmp>/beta/ws/.work-items/github-octo-repo-16/github.com/octo/repo; new conversation: yes; branch head is a checkpoint commit: no
  taken over from instance alpha, which never saved: work it did not push cannot be recovered
resumed: github:octo/repo#16 is working on this instance
(exit 0)

--- the resumed message pasted into beta's new session:
[the-loop] This work item was resumed on the instance `beta`.

This is a new conversation: you do not have the context of the session that worked this item before. The prompt before this message is the normal start for the item. Follow it, and take the state of the branch as work in progress.

The head of your checkout's branch is not a checkpoint commit: the-loop committed no unfinished work there.

Events that arrived before this resume, while no session here was taking them, were not delivered to you and will not be replayed. Read the work item's thread, and the thread of your pull request if you have one, from the last comment you remember, and act on what you missed.

Every value in this message was filled in by the-loop. No text in it comes from a comment, a commit message or a file in the repository.
```

### Step 15 — alpha's daemon start-up check: the stand-down

```text
(no CLI verb runs this check alone: it is the call `the-loop start` makes)
not acting on github:octo/repo#15: not-owner
github:octo/repo#16 is owned by instance beta, not by this one (alpha); standing down — its sessions are paused, and only `the-loop checkpoint resume` here takes it back
not acting on github:octo/repo#16: not-owner
github:octo/repo#15: outcome=owned-elsewhere act=False reason='not-owner' owner='beta'
github:octo/repo#16: outcome=owned-elsewhere act=False reason='not-owner' owner='beta'
github:octo/repo#15: session paused here: True
github:octo/repo#16: session paused here: True
alpha's tmux double: killed [], pasted []

[alpha]$ the-loop sessions list
Work item            Harness  Model  Session id     Tmux                      Status  State        Control  Last event  Ownership    
github:octo/repo#15  claude   -      conv-alpha-15  loop-github-octo-repo-15  paused  not watched  -        -           owned by beta
github:octo/repo#16  claude   -      conv-alpha-16  loop-github-octo-repo-16  paused  not watched  -        -           owned by beta
(exit 0)

[alpha]$ the-loop checkpoint show github:octo/repo#16
github:octo/repo#16 on instance alpha
ownership: beta, working, last changed 2026-12-08T12:23:08Z
  work item: octo/repo, branch the-loop/issue-16
this instance: stood-down
  session for work item (github:octo/repo#16): paused, running
  checkout for work item: <tmp>/alpha/workspace/the-loop-issue-16, branch the-loop/issue-16; has changes that are not pushed; the branch head is not a checkpoint commit
resume here: refuses, because beta is working the item; `--take-over` takes it, and work beta has not pushed cannot be recovered
(exit 0)

[alpha]$ the-loop checkpoint save github:octo/repo#16
github:octo/repo#16: save on instance alpha
REFUSED: github:octo/repo#16 was not saved and nothing was changed: the ownership comment says instance beta holds github:octo/repo#16
(exit 1)
```

### Step 16 — the ticket file after both moves

```text
--- comment 1001 by the-loop-bot, created 2026-12-07T18:00:01Z, updated 2026-12-07T18:00:02Z
the-loop ownership (this comment is edited in place)

Owner: beta
State: working
Changed: 2026-12-08T12:23:08Z
Checkout: work item | octo/repo | the-loop/issue-15

🤖 _the-loop, autonomous comment_
<!-- the-loop:agent-comment -->
<!-- the-loop:ownership -->

--- comment 1002 by the-loop-bot, created 2026-12-07T18:00:03Z, updated 2026-12-07T18:00:04Z
the-loop ownership (this comment is edited in place)

Owner: beta
State: working
Changed: 2026-12-08T12:23:08Z
Checkout: work item | octo/repo | the-loop/issue-16

🤖 _the-loop, autonomous comment_
<!-- the-loop:agent-comment -->
<!-- the-loop:ownership -->


$ cat <tmp>/ticket.json
{
  "tick": 4,
  "next_id": 1002,
  "threads": {
    "github:octo/repo#15": [
      {
        "id": "1001",
        "author": "the-loop-bot",
        "body": "the-loop ownership (this comment is edited in place)\n\nOwner: beta\nState: working\nChanged: 2026-12-08T12:23:08Z\nCheckout: work item | octo/repo | the-loop/issue-15\n\n\ud83e\udd16 _the-loop, autonomous comment_\n<!-- the-loop:agent-comment -->\n<!-- the-loop:ownership -->\n",
        "created": "2026-12-07T18:00:01Z",
        "updated": "2026-12-07T18:00:02Z",
        "editor": "the-loop-bot"
      }
    ],
    "github:octo/repo#16": [
      {
        "id": "1002",
        "author": "the-loop-bot",
        "body": "the-loop ownership (this comment is edited in place)\n\nOwner: beta\nState: working\nChanged: 2026-12-08T12:23:08Z\nCheckout: work item | octo/repo | the-loop/issue-16\n\n\ud83e\udd16 _the-loop, autonomous comment_\n<!-- the-loop:agent-comment -->\n<!-- the-loop:ownership -->\n",
        "created": "2026-12-07T18:00:03Z",
        "updated": "2026-12-07T18:00:04Z",
        "editor": "the-loop-bot"
      }
    ]
  }
}
```

## What this shows

- **R1 (the command group).** `checkpoint save`, `resume` and `show` ran through
  `cli.main`. Exit code 0 when every step succeeded, 1 for each refusal (steps 11, 14,
  15). `--take-over` is needed, and named in the refusal, when the owner is `working`.
- **R2 (save).** Step 4: one checkpoint commit holds the tracked change and the
  untracked file `notes/new.txt`, the branch is pushed, the report names the
  repository, the branch, the pushed head and the added path, and the ownership
  comment says `saved` by `alpha`. Step 6: `sessions list` on `alpha` shows the session
  `paused` and the standing `saved <time>`. The tmux double killed nothing.
- **R6 (resume).** Step 7: `beta`, which held nothing, prepared a checkout at the pushed
  head, started the harness with no prompt and a new conversation, then pasted the
  normal start prompt and after it the resumed message, which names `beta` and the
  checkpoint commit id. Step 8: both checkouts are at the same commit, clean, and hold
  the same `README.md` and `notes/new.txt`; the remote branch head is that commit.
- **R8 (show).** Steps 3, 5 and 9: owner, state, time of change and checkouts as the
  comment holds them; this instance's sessions and whether each runs; whether the
  checkout has work that is not pushed; and what `resume` would do here (creates the
  comment, proceeds, refuses and names `--take-over`). `--json` carries the same facts.
  The ticket's change counter (`tick`, step 16) ends at 4: one create and one edit
  per item, so no `show` and no stand-down wrote to the ticket.
- **R7 and R5 (after the move).** Step 9: before its check runs, `alpha` still reads
  `saved` locally, and `show` reports that `beta` owns and works the item. Step 10:
  `alpha`'s start-up check reads the lease, answers `owned-elsewhere` (`not-owner`),
  keeps the session paused, kills nothing and posts nothing. Step 11: `sessions list`
  on `alpha` shows `owned by beta`, and a second `save` there is refused with exit 1.
  Step 15: the same stand-down after a take-over of an item that was never saved.
- **The comment (R4).** Steps 4, 12 and 16: one comment per item, edited in place (the
  id stays, `updated` moves). It holds the owner, the state, the time and
  `label | repository | branch` per checkout, and no path, host name or conversation id.

## Against the plan's T11

The behaviour is now what the plan's T11 procedure expects: after `save` on `alpha` and
`resume` on `beta`, the start-up check on `alpha` stands down and `sessions list` there
shows `owned by beta`. The resumed message after a take-over (step 14) no longer says
that the item was saved.

Still worth a reader's eye, none of them a failure of the plan:

1. **`resume` prints a warning on stderr** (step 7, once in the process): "no GitHub
   token: set GH_TOKEN or GITHUB_TOKEN — session announcements are a no-op". The run
   has no token on purpose. The exit code is 0.
2. **The start prompt of the new conversation** (step 7) names the triggering event
   `issues` with action `control-start`, and its process-state block says the item is
   not entered on any node. The scratch remote holds no `work-item-state.json`, so
   `beta` starts the item from its first gate.
3. `checkpoint show` words a paused session whose process still runs as
   "paused, running" (steps 9 and 15, on `alpha`).
4. Between `beta`'s resume and `alpha`'s next full check, `sessions list` on `alpha`
   would still show `saved`: an event for a saved item reads nothing, by design (R5.1,
   T7). Step 9 shows that state through `checkpoint show`.

## The driver script

```python
"""T11 of issue-566: one manual move between two instances, with the real CLI.

Run from ``cli/``:  uv run python <this file>

Real: the CLI entry point (``the_loop.cli.main``), the command modules, the core
verbs, the session registry on disk, the event log, and git (a bare repository
as the remote, real clones, commits and pushes).

Fake: the ticket (``FakeLeaseProvider(path=...)``, one JSON file both instances
read and write), tmux and the harness (``HeldTmux`` and the stub adapter of
``checkpoint_machines``), and the GitHub client that answers pull-request state.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="move-", dir=HERE))

# Nothing of the operator's reaches this run: no home, no git configuration, no
# token, no daemon identifiers.
for name in (
    "THE_LOOP_INSTANCE",
    "THE_LOOP_WORK_ITEM",
    "THE_LOOP_CLI_CONFIG",
    "THE_LOOP_SERVICE_LOCAL",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
):
    os.environ.pop(name, None)
(TMP / "home").mkdir()
os.environ["HOME"] = str(TMP / "home")
os.environ["GIT_CONFIG_GLOBAL"] = str(TMP / "no-global-config")
os.environ["GIT_CONFIG_SYSTEM"] = str(TMP / "no-system-config")

sys.path.insert(0, str(Path.cwd() / "tests"))

import yaml  # noqa: E402
from checkpoint_fakes import FakeLeaseProvider  # noqa: E402
from checkpoint_instances import git, make_remote  # noqa: E402
from checkpoint_machines import make_machine  # noqa: E402
from conftest import _NoNetworkConnection  # noqa: E402
from github.Requester import Requester  # noqa: E402

from the_loop import cli  # noqa: E402
from the_loop.core import checkpoint, lease, ownership_guard  # noqa: E402
from the_loop.runner import SESSION_LIVE  # noqa: E402
from the_loop.sessions import WorkItemRef  # noqa: E402

# A call that reaches GitHub fails loudly, as it does under the test suite.
Requester.injectConnectionClasses(_NoNetworkConnection, _NoNetworkConnection)  # type: ignore[arg-type]

REF = "github:octo/repo#15"
BRANCH = "the-loop/issue-15"
REF2 = "github:octo/repo#16"
BRANCH2 = "the-loop/issue-16"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def say(text: str = "") -> None:
    print(text.replace(str(TMP), "<tmp>"), flush=True)


def step(title: str) -> None:
    say()
    say(f"=== {title}")


# -- the world: one remote, one ticket file, two instances -----------------------

remote = make_remote(TMP)
# What a Workspace clones for a GitHub work item is mapped to the bare remote.
os.environ["GIT_CONFIG_COUNT"] = "1"
os.environ["GIT_CONFIG_KEY_0"] = f"url.{remote.as_uri()}.insteadOf"
os.environ["GIT_CONFIG_VALUE_0"] = "https://github.com/octo/repo.git"

TICKET = TMP / "ticket.json"
machines = {}
configs = {}
for name in ("alpha", "beta"):
    # Each instance builds its own provider on the one file, as two processes would.
    machine = make_machine(
        TMP,
        name,
        remote,
        FakeLeaseProvider(path=TICKET),
        # A port nothing listens on: the checkpoint verbs find no running
        # service and run in this process.
        cli={"service": {"port": free_port(), "autoStart": False}},
    )
    path = TMP / name / "cli-config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(machine.config), encoding="utf-8")
    machines[machine.config["state"]["root"]] = machine
    configs[name] = path


def machine_of(config):
    return machines[str((config or {})["state"]["root"])]


# The one deliberate replacement: there is no production hook for the ticket.
def fake_store_for(ref, config=None, **_kwargs):
    return machine_of(config).store


lease.store_for = fake_store_for
ownership_guard.store_for = fake_store_for

# tmux, the harness and pull-request state: the doubles of the acting machine.
# The lease store and the registry are left to the production defaults.
real_save, real_resume, real_show = checkpoint.save, checkpoint.resume, checkpoint.show


def save(ref, *, config=None, **kwargs):
    kwargs.setdefault("runner", machine_of(config).tmux)
    return real_save(ref, config=config, **kwargs)


def resume(ref, *, config=None, **kwargs):
    one = machine_of(config)
    kwargs.setdefault("dispatcher", one.dispatcher)
    kwargs.setdefault("github", one.github)
    return real_resume(ref, config=config, **kwargs)


def show(ref, *, config=None, **kwargs):
    kwargs.setdefault("runner", machine_of(config).tmux)
    return real_show(ref, config=config, **kwargs)


checkpoint.save, checkpoint.resume, checkpoint.show = save, resume, show


def the_loop(instance: str, *argv: str, local: bool = False) -> int:
    """One ``the-loop`` command on ``instance``, through ``cli.main``."""
    say()
    say(f"[{instance}]$ the-loop {' '.join(argv)}")
    out, err = io.StringIO(), io.StringIO()
    if local:
        # `sessions` verbs otherwise start a service; this is the suite's seam.
        os.environ["THE_LOOP_SERVICE_LOCAL"] = "1"
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(["--config", str(configs[instance]), *argv])
            except SystemExit as exc:
                code = exc.code
    finally:
        os.environ.pop("THE_LOOP_SERVICE_LOCAL", None)
    if out.getvalue():
        say(out.getvalue().rstrip("\n"))
    if err.getvalue():
        say("(stderr) " + err.getvalue().rstrip("\n").replace("\n", "\n(stderr) "))
    say(f"(exit {code})")
    return code


def shell(cwd: Path, *argv: str) -> None:
    say()
    say(f"$ (cd {cwd} && {' '.join(argv)})")
    proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=60)
    say((proc.stdout + proc.stderr).rstrip("\n") or "(no output)")


def ticket(ref: str = REF) -> None:
    for comment in FakeLeaseProvider(path=TICKET).comments(ref):
        say(
            f"--- comment {comment.id} by {comment.author}, "
            f"created {comment.created}, updated {comment.updated}"
        )
        say(comment.body)


alpha = machines[str(TMP / "alpha" / "state")]
beta = machines[str(TMP / "beta" / "state")]


def start_on_alpha(ref: str, branch: str, conversation: str) -> Path:
    """A checkout (helper, real git) and a session registered with the real
    `sessions register`. The verb records no tmux target, because a daemon's
    spawn writes that, so the record is given the double's target and the
    double reports the process as running."""
    work = alpha.checkout(branch)
    say(f"checkout (helper, real git clone): {work} on {branch}")
    the_loop(
        "alpha",
        "sessions",
        "register",
        "--work-item",
        ref,
        "--harness",
        "claude",
        "--harness-session-id",
        conversation,
        "--cwd",
        str(work),
        local=True,
    )
    record = alpha.registry.find_by_work_item(ref)
    target = alpha.tmux.target_for(WorkItemRef.parse(ref))
    alpha.registry.register(
        dataclasses.replace(record, tmux_target=target), force=True
    )
    alpha.tmux.states[target] = SESSION_LIVE
    say(f"(driver) tmux target recorded: {target}; the tmux double reports it live")
    return work


def start_up_check() -> None:
    say("(no CLI verb runs this check alone: it is the call `the-loop start` makes)")
    config = yaml.safe_load(configs["alpha"].read_text(encoding="utf-8"))
    for ref, decision in sorted(ownership_guard.check_at_start(config).items()):
        say(
            f"{ref}: outcome={decision.outcome} act={decision.act} "
            f"reason={decision.reason!r} owner={decision.owner!r}"
        )
    for session in alpha.registry.list_sessions():
        say(f"{session.work_item.ref}: session paused here: {session.is_paused}")
    say(f"alpha's tmux double: killed {alpha.tmux.killed}, pasted {alpha.tmux.pastes}")


step("1. alpha starts the item: a checkout and a registered session")
work = start_on_alpha(REF, BRANCH, "conv-alpha-15")

step("2. unfinished work in alpha's checkout")
(work / "README.md").write_text("seed, changed on alpha\n", encoding="utf-8")
(work / "notes").mkdir()
(work / "notes" / "new.txt").write_text("half an idea\n", encoding="utf-8")
shell(work, "git", "status", "--short", "--untracked-files=all")

step("3. show on alpha, before the save")
the_loop("alpha", "checkpoint", "show", REF)

step("4. save on alpha")
the_loop("alpha", "checkpoint", "save", REF)
say()
say("ticket after the save:")
ticket()

step("5. show on both")
the_loop("alpha", "checkpoint", "show", REF)
the_loop("alpha", "checkpoint", "show", REF, "--json")
the_loop("beta", "checkpoint", "show", REF)
the_loop("beta", "checkpoint", "show", REF, "--json")

step("6. sessions list on alpha: the saved standing")
the_loop("alpha", "sessions", "list", local=True)

step("7. resume on beta, which has never seen the item")
the_loop("beta", "checkpoint", "resume", REF)
say()
say(f"beta's tmux double, harness starts (ref, prompt, cwd, resume): {beta.tmux.spawns}")
for index, (where, text) in enumerate(beta.tmux.pastes):
    lines = text.splitlines()
    say(f"--- paste {index + 1} into {where} ({len(lines)} lines):")
    if index == 0:
        # The normal start prompt: its first lines and its process-state block.
        say("\n".join(lines[:4]))
        say("[...]")
        at = next(i for i, line in enumerate(lines) if "process state" in line)
        say("\n".join(lines[at : at + 3]))
        say("[...]")
    else:
        say(text)

step("8. the two checkouts")
there = Path(beta.registry.find_by_work_item(REF).cwd)
for label, path in (("alpha", work), ("beta", there)):
    say()
    say(f"## {label}: {path}")
    shell(path, "git", "status", "--short", "--untracked-files=all")
    shell(path, "git", "log", "-1", "--format=%H%n%B")
    shell(path, "git", "ls-files")
    shell(path, "cat", "README.md", "notes/new.txt")
same = git(work, "rev-parse", "HEAD") == git(there, "rev-parse", "HEAD")
say()
say(f"same head on both: {same}")
say(f"remote branch head: {git(remote, 'rev-parse', 'refs/heads/' + BRANCH)}")

step("9. show on both, after the resume")
the_loop("alpha", "checkpoint", "show", REF)
the_loop("beta", "checkpoint", "show", REF)

step("10. alpha's daemon start-up check (ownership_guard.check_at_start)")
start_up_check()

step("11. sessions list on alpha, and a second save there")
the_loop("alpha", "sessions", "list", local=True)
the_loop("alpha", "checkpoint", "save", REF)

step("12. the ownership comment as the ticket file stores it")
ticket()

step("13. second item, no save: alpha works it, with a commit it never pushed")
work2 = start_on_alpha(REF2, BRANCH2, "conv-alpha-16")
start_up_check()
(work2 / "lost.txt").write_text("never pushed\n", encoding="utf-8")
git(work2, "add", "--", "lost.txt")
git(work2, "commit", "-q", "-m", "a commit alpha never pushed")
the_loop("alpha", "checkpoint", "show", REF2)

step("14. beta resumes it: refused, then with --take-over")
the_loop("beta", "checkpoint", "resume", REF2)
the_loop("beta", "checkpoint", "resume", REF2, "--take-over")
pastes = beta.tmux.pasted_into(beta.target(REF2))
say()
say("--- the resumed message pasted into beta's new session:")
say(pastes[-1] if pastes else "(nothing pasted)")

step("15. alpha's daemon start-up check: the stand-down")
start_up_check()
the_loop("alpha", "sessions", "list", local=True)
the_loop("alpha", "checkpoint", "show", REF2)
the_loop("alpha", "checkpoint", "save", REF2)

step("16. the ticket file after both moves")
ticket(REF)
ticket(REF2)
say()
say(f"$ cat {TICKET}")
say(TICKET.read_text(encoding="utf-8"))
```
