# `checkpoint`

Move a work item from one machine to another, or stop it on this one and pick it up
later ([issue-566](https://github.com/MadaraUchiha-314/the-loop/issues/566)).

```bash
the-loop checkpoint save   github:OWNER/REPO#N [--wait DURATION]
the-loop checkpoint save   --all [--wait DURATION]
the-loop checkpoint resume github:OWNER/REPO#N [--take-over]
the-loop checkpoint resume --all [--take-over]
the-loop checkpoint show   github:OWNER/REPO#N [--json]
```

`save` leaves the work in git and this machine stopped. `resume` rebuilds the checkouts
and the sessions, here or on another machine. `show` says who owns the item and what
`resume` would do here, and changes nothing.

Two things carry the item: its git remote, which holds the work, and one **ownership
comment** on its ticket, which names the instance that owns it. Every verb takes a
GitHub ref or a Jira ref (`jira:SITE/KEY-N`).

The instance needs a name. `save` and `resume` refuse on an instance with no
[`instance.name`](/config/cli/instance-options), because the ownership comment states
its owner by name. `show` works there.

## `save`

`save` does these steps in order:

1. It reads the ownership comment. It refuses, and changes nothing, when this instance
   has no session for the item, when the comment names another instance, or when the
   comment cannot be read.
2. It marks the item as saved on this machine and pauses every session of the item.
   The tmux sessions and the harness processes keep running. From this moment the
   daemon drops every event for the item.
3. It waits for a running turn to end. `--wait` sets the limit (`45s`, `2m`, `30m`; the
   default is `2m`). When the limit is reached, `save` says so and goes on. The limit
   can be at most `30m`, because the item is locked on this machine for the whole wait.
   A larger value is a usage error.
4. In each checkout it commits the unfinished work as one **checkpoint commit**, when
   there is any, and pushes the branch. The push is never forced.
5. When every checkout is pushed, it sets the ownership comment to `saved`.

`save` holds the item's lock on this machine for all of these steps. A second
`checkpoint` command for the same item on this machine waits up to 120 seconds for that
lock. When the lock is still held then, the command refuses and changes nothing:
another checkpoint command is running for the item.

```text
github:octo/repo#15: save on instance laptop
  checkout for work item: octo/repo, branch the-loop/issue-15, pushed head 4f0c…e21, checkpoint commit made: yes
    added untracked file: notes/new.txt
saved: github:octo/repo#15 is saved by this instance, and its sessions are paused
```

**The checkpoint commit** is an ordinary commit by your git identity, visible in the
branch and in its pull request. Its subject says that it is a the-loop checkpoint of
unfinished work and names the work item. Two trailers make it machine-readable:

```text
The-Loop-Checkpoint: github:octo/repo#15
The-Loop-Instance: laptop
```

It holds every tracked change and every untracked file that git does not ignore. It
leaves out ignored files and the files the-loop itself keeps in a worktree for this
machine. `save` lists each untracked file it added, also for a checkout that failed
after its push: those files are on the remote. The repository's commit and push hooks
do not run for a checkpoint.

**What a checkpoint commit leaves out.** These files stay out whether or not the
repository ignores them:

| What | Where |
|---|---|
| Session records, credentials of a session, logs, pid files, channel state | `.the-loop/local/`, `.the-loop/logs/`, `.the-loop/*.pid`, `.the-loop/channels/` and the other machine files of [`state.md`](/cli/state) |
| An env file at the default place | `.the-loop/.env`, also when the branch tracks it |
| Everything else in `.the-loop/` that is not the project's | Any name there except `portable/`, `harness-config.yaml`, `collaborators.yaml`, `manifest.yaml` and `*.schema.json`. This covers `cli-config.yaml` and `gateway-config.yaml`. A name the branch already tracks is committed |
| The state root of this instance | [`state.root`](/config/cli/#state-root) when it is in the checkout: everything in it except `portable/` |
| The session registry and the event log of this instance | `routing.registryDir` and `eventLog.path` when they are in the checkout |
| The env file of this instance | The file `env.file` names, when it is in the checkout |
| The CLI config of this instance | The config file itself, when it is in the checkout and the branch does not track it |
| The-loop's lock files and Codex instructions | `work-item-state.lock`; `AGENTS.md` and `AGENTS.override.md` while the branch does not track them |

`portable/` is committed: it is the half of the state that travels with the work. An
untracked file of the project that git does not ignore is committed too. `save` does
not look for secrets in project files; it lists what it added so that you can check.

**The default branch is never pushed to.** A checkout that is on the remote's default
branch and has changes or commits that the remote lacks fails, and nothing in it is
committed or pushed: create a branch first, then run `save` again. A checkout on the
default branch with nothing to commit and nothing to push is listed as it is.

`save` reads the default branch from the checkout's record of the remote
(`origin/HEAD`). When the checkout has no such record, `save` asks the remote
(`git ls-remote --symref origin HEAD`). When the remote does not answer either, `save`
does not assume a name: a checkout with changes or commits that the remote lacks fails
with the reason "could not determine the default branch". Make the remote reachable, or
run `git remote set-head origin --auto` in the checkout, then run `save` again.

**When a checkout fails,** `save` names it and the reason, leaves the ownership comment
as it was, and exits `1`. The reasons are: the directory is gone, the checkout is not
on a branch, it is on the default branch with work to publish, the default branch could
not be determined, the push was rejected, a git command failed or reached its time
limit, or the checkout changed after the push because the harness was still writing.
`save` fails the same way when every checkout is pushed and the ownership comment
cannot be written, or was changed by another instance after `save` read it. The item
stays paused on this machine. Fix the cause and run `save` again, or run `resume` to go
back to work here. A second `save` repeats only the steps that are not done.

## `resume`

`resume` first refuses a work item on a host this instance is not configured for, an
instance with no name, and a work item that this instance's [scope](/cli/instances)
does not allow. `--take-over` changes none of the three. Then it takes the item's lock
on this machine, reads the ownership comment and decides from it:

| The comment | `resume` |
|---|---|
| names this instance | proceeds |
| names another instance, `saved` | proceeds |
| names another instance, `working` | refuses; `--take-over` proceeds |
| does not exist | proceeds, and creates it |
| cannot be read | fails |

When it proceeds, it builds everything in a held state and lets no session work until
the comment names this instance:

1. It prepares the work item's checkout on the branch the comment names, at the head
   of that branch on the remote. A checkout this machine already holds is
   fast-forwarded. One with commits or changes that the remote lacks is named and
   refused; nothing in it is discarded. The same holds for a local branch that has no
   checkout: `resume` builds no worktree over a branch that has commits the remote
   lacks.
2. It reads `work-item-state.json` from that checkout and prepares a checkout for each
   open pull request that has a session of its own. A merged or closed pull request
   gets none. Whether a pull request is open, and its head branch, come from GitHub.
   A pull request whose branch lives in a fork gets no checkout and no session:
   `resume` names it and goes on with the rest of the item.
3. For each checkout: a session that still runs here stays paused. A session whose
   process is gone is started again with its conversation. With no record of one, or
   when the conversation cannot be resumed, a new session is started. A harness that
   `resume` starts receives no prompt yet.
4. It sets the ownership comment to `working` on this instance. The write goes over
   the comment exactly as `resume` read it: the same owner, state and time. When the
   comment changed in between, nothing is written and `resume` decides again from the
   comment as it is now. An owner that went back to work then needs `--take-over`, as
   in the table.
5. It un-pauses the sessions and sends each one the **resumed message**. A new
   conversation gets the normal start prompt first.

```text
github:octo/repo#15: resume on instance desktop
  checkout for work item: /srv/ws/.work-items/github-octo-repo-15/github.com/octo/repo, octo/repo, branch the-loop/issue-15, head 4f0c…e21
  session for work item (github:octo/repo#15): checkout /srv/ws/…/octo/repo; new conversation: yes; branch head is a checkpoint commit: yes
resumed: github:octo/repo#15 is working on this instance
```

**The resumed message** says that the item was resumed, on which instance, at which
process node, whether the conversation is new, and which commits hold unfinished work,
by commit id. It tells the session to read the thread for what it missed. Events that
arrived while the item was saved are not replayed. The message carries no text from a
comment, a commit message or a file in the repository.

**When a step fails,** `resume` names the checkout or the session, closes the sessions
this run started, leaves the others paused, leaves the ownership comment as it was, and
exits `1`. No session has received a prompt. This holds for every way the run can end
before the comment names this instance, an error or an interrupt included. The same
happens when another instance writes the comment at the same moment and wins: this
instance then stands down.

A message that cannot be pasted in step 5 is different. The comment already names this
instance, so the item is resumed and its sessions stay. `resume` names each session
that did not get its message and exits `1`.

`resume` holds the item's lock on this machine from its read of the comment to the last
paste, so a `save` of the same item cannot run in the middle.

**Which hosts the verbs talk to.** A ref names its own host, and every request to a
ticket carries this instance's token. The three verbs therefore refuse a work item on
a host this instance is not configured for, before they read anything. The configured
hosts are github.com, the instance's own GitHub host (`integrations.github.host`, the
host of an enterprise `baseUrl`, or `GH_HOST`) and its Jira site
(`integrations.jira.site`). `save` and `resume` report the item as refused and exit
`1`; `show` exits `2`. The daemon's ownership check and the session verbs apply the
same rule.

`resume` refuses, without cloning or fetching anything, a comment that names a
repository other than the work item's own (for a Jira ticket, the repository its
project maps to) or that of a pull request already linked to the item. It refuses a
branch that does not exist on the remote and never creates one. It refuses to start a
session with a harness, model or effort from the pushed state file that this
instance's configuration does not allow.

The pushed `work-item-state.json` is written by whoever can push to the branch, so
`resume` does not take its word for which repositories belong to the item. A pull
request it lists is used only when it is on the work item's GitHub host and its
repository is one of these:

- the work item's own repository (for a Jira ticket, the one its project maps to);
- a repository in this instance's [`repositories`](/config/cli/repositories-options) list;
- the repository of a pull request that this instance already holds a record of for
  the item.

`resume` names any other pull request, and clones nothing, fetches nothing and asks
GitHub nothing for it. On an instance that gives pull requests sessions of their own
([`routing.tmux.sessionPerPr`](/config/cli/routing-options)), the run fails, because that pull request
would have had a checkout and a session. On any other instance the pull request is
reported and the rest of the item goes on. A pushed state file that is not a state
document, or that is larger than 4 MB, fails the run before any session starts.

**With no ownership comment,** `resume` uses the checkouts this instance holds for the
item. When it holds none, it starts the item from its ticket, as
[`sessions start`](/cli/commands/sessions) does, and says that it found no saved work.
In both cases it creates the comment. A start from the ticket that does not end with
the comment naming this instance is undone: the session it started is closed, and the
item is not armed here.

**`--take-over`** takes an item from an instance that the comment says is still
working it: the machine that died without a `save`. The item continues from what is
pushed, and `resume` says that work the other instance never pushed cannot be
recovered. When that instance comes back, it reads the comment, pauses its sessions
for the item and stays silent.

**Already working.** When this instance owns the item as `working` and all its sessions
run, `resume` changes nothing and says so.

## `--all`

| Verb | Selects |
|---|---|
| `save --all` | every work item this instance owns and has a session for |
| `resume --all` | every work item this instance holds a session record for, that it saved or that has no running session |

`resume --all` never selects an item this instance stood down from, because another
instance holds it. To take such an item back, name it: `resume REF`, with `--take-over`
when the other instance is still working it.

Each item gets its own block and its own result line. One item's failure does not stop
the rest. After a reboot, `the-loop checkpoint resume --all` brings back every item
that is this instance's.

## `show`

`show` prints the ownership comment (owner, state, time of the last change, and each
checkout's repository and branch), a second ownership comment if one exists, this
instance's sessions and whether each runs, each local checkout and whether it has
changes that are not pushed, whether its branch head is a checkpoint commit, and what
`resume` would do here. `--json` prints the same facts as one document. It changes no
file, no comment, no session and no branch.

## Exit codes

| Exit | Means |
|------|-------|
| `0` | every step for every selected item succeeded |
| `1` | a refusal or a failure for at least one item; for `show`, the ownership comment could not be read |
| `2` | a usage error: a ref together with `--all`, neither of them, a ref or a `--wait` value that does not parse, a `--wait` above `30m`; for `show`, a ref on a host this instance is not configured for. Nothing was read or changed |

## Through the service

When the [control-plane service](/cli/service) is running, each verb runs through it.
When it is not, the verb runs in the CLI's own process. The text and the exit code are
the same on both paths, and the verb never starts a service.

The same three verbs are operations of the HTTP API and tools of the MCP endpoint
([control plane](/capabilities/control-plane)):

| Verb | HTTP | MCP tool |
|---|---|---|
| `save` | `POST /api/v1/checkpoint/save` (`workItem` or `all`, `waitSeconds`) | `checkpoint_save` |
| `resume` | `POST /api/v1/checkpoint/resume` (`workItem` or `all`, `takeOver`) | `checkpoint_resume` |
| `show` | `GET /api/v1/checkpoint?workItem=…` | `checkpoint_show` |

`save` and `resume` answer `{items, ok}` with one entry per item, holding the facts the
CLI prints. The HTTP status is `200` when every item succeeded and `409` when one did
not; the `409` body is the same document. `waitSeconds` can be at most `1800`; a larger
value is refused with `422`, and as a tool error over MCP. A request with both
`workItem` and `all`, with neither, or with a ref that does not parse is `400`. So is
`show` for a ref on a host this instance is not configured for; `save` and `resume`
report such an item as refused, with the reason `untrusted-host`.

The MCP tool `checkpoint_resume` cannot take an item over. It has no take-over input,
and a call that carries any input the tool does not declare is refused before the tool
runs. A take-over is an act of a person, at the CLI or over HTTP.

## While an item is saved

On the machine that saved it, the item is silent: the daemon delivers no event to its
sessions, posts no reaction and no reply, and starts no session for it. It decides
this from its own record, so an event for a saved item costs no read of the ticket.
Only `checkpoint resume` on that machine ends this. A daemon restart does not.

At each start the daemon reads the ticket of a saved item once. When the comment then
names another instance, this instance stands down for the item: `sessions list` shows
`owned by <instance>` in place of `saved <time>`, and `resume --all` no longer selects
it. The [session verbs](/cli/commands/sessions#execution-control) `start`, `resume`,
`restart` and `reply` refuse a saved or stood-down item and name `checkpoint resume`.

## Next

- **[`sessions`](/cli/commands/sessions)** — the session registry and the verbs that
  pause, stop and clean up one item.
- **[Running several instances](/cli/instances)** — instance names and scope.
- **[State on disk](/cli/state)** — what stays on a machine and what travels.
- **[`events`](/cli/commands/events)** — `checkpoint.saved`, `checkpoint.resumed`,
  `checkpoint.taken_over` and `checkpoint.stood_down`.
