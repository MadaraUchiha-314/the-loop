---
configBase: routing
---

# Routing options

Options under the top-level `routing` key — what happens to an event once it has been
accepted. This is the largest block in the CLI config, and it is shared: the
[poller](/config/cli/polling-options) reuses the whole of it for dispatch, so everything here
applies to **both** ingresses.

::: warning Moved in issue-142
This block used to be nested under `routing`, which read as though it
were the receiver's — it never was. A config still declaring the old path is **refused**
rather than silently ignored, because `authorizedUsers` decides which logins may drive
your daemon. Run [`the-loop migrate-config`](/cli/commands/migrate-config) (or
`/the-loop:upgrade-the-loop`) to move it.
:::

The mental model these options configure is on [concepts](/cli/concepts). In short: an
event is matched to a work item, a work item maps to exactly one session, and a session is
resumed — or spawned, if policy allows and an authorized human has said so.

## Enabling and matching

### `enabled`

- **Type:** `boolean`
- **Default:** `false`

Whether the receiver dispatches at all. With routing off it still
verifies, logs and drops — useful for confirming deliveries arrive before letting anything
spawn.

### authorizedUsers

- **Type:** `(string | object)[]`
- **Default:** `[]`
- **Related:** [Guards](/cli/concepts#guards) · [decision-023](/decisions/decision-023) ·
  [decision-103](/decisions/decision-103)

::: danger Prompt-injection guard. Required, no fallback, fails closed.
The **people** whose actions the-loop may act on, declared once with their id on every
channel they act on ([issue-309](https://github.com/MadaraUchiha-314/the-loop/issues/309)).
A comment, review or label from anyone not listed is ignored by **both** the receiver and
the poller, before dispatch — judged by the author of the action itself, so who opened the
issue or PR it sits on is irrelevant.

Each entry is one person. A bare string is a GitHub login — the ledger's identity, and
what this list has meant since issue-63. A mapping names that person's id on every
channel they act on, plus an optional `name` for logs:

```yaml
routing:
  authorizedUsers:
    - octocat                          # a GitHub login
    - github: hubot                    # one person, every channel they act on
      slack: U0456GHIJKL               # the Slack member id (U…/W…) — or "@hubot"
      name: Hu
```

Every consumer reads the ids of its own channel: the receiver, the poller, the control
seam and the graph's human gates read exactly the `github` logins; the
[Slack channel](/config/cli/channels-options#who-may-speak) reads the `slack` ids (its own
`channels.slack.authorizedUsers` is gone — `the-loop migrate-config` folds it in here).
An entry naming no `github` id is a person who may act on the channels they are named
on and on nothing that reads GitHub logins. An entry that is neither a string nor a
mapping is dropped with a warning, never coerced.

### `authorizedUsers[].github`

- **Type:** `string`
- **Default:** none

The person's GitHub login — the **ledger's** identity, and what every login consumer
reads: the receiver, the poller, the control seam, the graph's human gates. Exact
match, as it has always been. A bare string entry is shorthand for exactly this key.

### `authorizedUsers[].slack`

- **Type:** `string`
- **Default:** none

The person's Slack identity: what the [Slack channel](/config/cli/channels-options)
authorizes replies, button presses and kickoffs on, and what a ledger record of their
message carries in its envelope beside their login. Either form is accepted:

- a **member id** — `U0456GHIJKL`, or `W…` on Enterprise Grid. Compared directly, as
  it always has been. No scope, no lookup, no cache.
- a **handle** — `@hubot`, or bare. Resolved to that member's id through the cached
  workspace directory, which needs the app's `users:read` scope. An entry that cannot
  be resolved — no such handle, no token, no scope — authorizes **nobody**, so the
  failure direction is fewer people, never more.

::: warning An id names a person; a handle names whoever holds it.
Slack handles can be changed and re-used. An entry naming `@dana` authorizes whoever
holds that handle *at the time the directory is read* — so if dana renames or leaves
and somebody else takes it, that person inherits the grant. the-loop re-reads a stale
directory and logs a warning when a handle it had resolved starts pointing at a
different member, but it cannot close the hole: only a member id can.

**Prefer the member id** for anyone whose authorization matters. Use a handle when the
convenience of a readable config outweighs that, and know which you chose.
:::

A **display name** is not accepted in either form. It is neither unique nor
constrained — the person sets it themselves — so only the handle resolves.

### `authorizedUsers[].jira`

- **Type:** `string`
- **Default:** none

The person's Jira id on [`integrations.jira.site`](/config/cli/integrations-options#jira-site):
the Cloud `accountId` (`5b10ac8d82e05b22cc7d4ef5`), or the Data Center user `key`
(`JIRAUSER10100`). It is the immutable id the Jira API returns, never a display name or
an email (issue-475, R7). A Jira comment on a Jira work item is authorized on this id,
by both ingresses and by the control seam's named-actor re-check, with an exact match.

Two rules differ from GitHub on purpose:

- A Jira event with **no author** is never authorized. GitHub's "no actor means a CI
  event" exemption has no counterpart on Jira.
- A person's GitHub login does not stand in for their Jira id, and the reverse is also
  true. Name both ids on one entry to let a person act on both trackers.

Find an `accountId` in the person's Jira profile URL (`/jira/people/<accountId>`), or
from `GET /rest/api/3/myself` while signed in as them.

### `authorizedUsers[].name`

- **Type:** `string`
- **Default:** none

An optional label for logs and `the-loop channels status`. Never an identity: nothing
authorizes on it.

- **REQUIRED.** There is **no** fallback to any repository's harness config. Which logins
  may drive your daemon is a property of your machine, not of a repo anyone can open a PR
  against.
- **Empty fails closed**: every human-authored event is ignored, with a warning at
  startup. Nothing runs.

Each operator runs their own instance for their own logins. CI and system events, which
carry no human instructions, still pass; and a `closed` event still auto-closes that
item's own session regardless of who closed it. Who closed it does decide one thing:
whether that closure also [cleans up](#controlkeywordscleanup) the item's local
resources, which only an authorized closer may cause.

**One decision does look at the work item's author, and only on the poll ingress:** whether
the poller starts work on a labelled item *by itself*. A listing carries the item's labels
but not who applied them, so an item opened by an unlisted login waits until an authorized
user arms it (`the-loop start` / `the-loop contribute`, or `the-loop sessions start`) — and
their comment gets through whoever opened the item.
[decision-074](/decisions/decision-074).
:::

### `autoExecuteLabels`

- **Type:** `string[]` — at least one entry
- **Default:** `["the-loop: auto-execute"]`

Issue/PR labels that **arm** a work item for autonomous execution — **every one of them
must be on the item** (issue-381). Keep the shared `the-loop: auto-execute` (it is what
`/the-loop:work-on` applies and what a Slack kickoff's `labels` names) and add a label of
your own when other instances watch the same repository:

```yaml
routing:
  autoExecuteLabels:
    - "the-loop: auto-execute"   # the shared convention
    - "the-loop: alice"          # only the items alice also labels are hers
```

Two operators on one repository each add their own second label, and neither instance
arms the other's items. Adding a label can only narrow what an instance arms; an item
carrying some of the list is not armed, whichever entry is missing. Read straight from
the webhook payload and the poll listing — no extra API call. Necessary but not
sufficient: with `control.requireStartCommand` left at its default (see
[execution control](#execution-control)), an armed item still waits for an explicit start.

::: warning Upgrading from ≤ 19.3 (issue-381)
`autoExecuteLabel` (one string) was replaced by this list. A config still declaring it is
**refused** rather than read, because reading the shared default in place of a label you
set would arm more than you asked for. Run
[`the-loop migrate-config`](/cli/commands/migrate-config) — it wraps your label into a
one-entry list, which behaves exactly as before.
:::

### `spawnOnUnmatched`

- **Type:** `'never' | 'always' | 'labeled'`
- **Default:** `never`

Policy for an event that matches no registered session:

| Value | Behaviour |
|-------|-----------|
| `never` | Log and drop. Sessions must be registered by hand with [`sessions register`](/cli/commands/sessions). |
| `labeled` | Spawn only when the issue/PR carries every label in `autoExecuteLabels`. |
| `always` | Spawn and register for any unmatched event. |

`always` widens **which** items may spawn — never **who** may start them.
`authorizedUsers` and `control` still apply.

### `defaultHarness`

- **Type:** `'claude' | 'cursor'`
- **Default:** `claude`

Harness used when spawning a session for an unmatched event.

### `mergeOnApproval`

- **Type:** `boolean`
- **Default:** `true`

What an approval at the `human-approval` gate does (issue O9).

| Value | Behaviour |
|-------|-----------|
| `true` | Once the gate is satisfied, the session **merges** the pull request and closes the work item — the behaviour before this knob existed. |
| `false` | The-loop stops at **approved** and leaves the merge to a person — right for a repository with branch protection or required reviews, where an auto-merge would be refused or unwanted. |

Either way the `pr-review-pending` message states which behaviour is in effect, so a
reviewer knows before approving whether the tap merges now or only marks it approved. The
session reads this same knob to decide whether to run the merge.

## CI: monitoring and self-healing

CI webhooks (`check_run`, `status`, `check_suite`, `workflow_run`) are routed to the
session working the pull request, like a comment. These options decide which of them wake
the session, and for how long a failing check is healed before a person is asked
(issue-462).

With `ci.autofix` on, only a check that **failed** is delivered. The prompt then carries a
section naming the check, the commit and the attempt, and telling the session to diagnose
with [`the-loop pr checks`](/cli/commands/pr) before it changes anything. Queued, running,
passing, cancelled and aggregate events (`check_suite`, `workflow_run`) are not delivered;
each is recorded as `dispatch.dropped` with reason `ci-not-actionable`.

A session started with `the-loop review` never receives a CI event through the gate: a
reviewer changes no code, so it is not asked to heal a check, and its failures spend no
attempt. Each is recorded as `dispatch.dropped` with reason `ci-review-loop` (issue-524).

The gate needs `check_run` in the webhook's events, and `status` too for CI that reports
commit statuses. Both are in the receiver's default
[`events`](/config/cli/webhook-options). A poll-only installation gets the same events
from the poller, which reads each live pull request's checks on its own clock
([`polling.ci`](/config/cli/polling-options#ci-monitoring)).

### `ci.autofix`

- **Type:** `boolean`
- **Default:** `true`

Run the CI gate. `false` delivers every CI event to the session as it came, with no
section and no budget, which is how the-loop behaved before issue-462.

### `ci.maxAttempts`

- **Type:** `integer` (1–20)
- **Default:** `3`

How many distinct commits a check may fail on, since it last passed, before the session is
told to stop changing code for it and escalate on the pull request. That notice is
delivered once (`ci.autofix_exhausted`). After it, no failure of the check is delivered
(`dispatch.dropped`, reason `ci-autofix-exhausted`) until the check passes, which resets
the count.

The count is kept per pull request and check name, in the daemon's memory, so a restart
starts it again.

## Execution control

`authorizedUsers` says **who** may be an input and `autoExecuteLabels` says **which** items
may run. These say **when**. A comment carrying a declared keyword is interpreted by
the-loop and is **not** forwarded to the agent.

Control parsing runs strictly *after* the self-comment marker check and *after*
`authorizedUsers`, so it never becomes a second, weaker way in. The parser recognises the
fixed vocabulary only and yields one of the declared commands — never text from the
comment.

### `control.enabled`

- **Type:** `boolean`
- **Default:** `true`

Recognise control keywords in comments. `false` forwards every comment to the harness as
before issue-106 — and disables the start requirement with it.

### `control.requireStartCommand`

- **Type:** `boolean`
- **Default:** `true`

Makes the auto-execute label **necessary but not sufficient**. A labelled work item is
*armed*; a session spawns only once an authorized user has issued the start command for it
(by comment, or [`the-loop sessions start`](/cli/commands/sessions)).

An accepted start is **durable**: it survives a daemon restart, and a later `stop`/`pause`
disarms the item again — so a stopped work item does not re-spawn on the next event. A
start on an item that is *not* armed is refused and remembers nothing; labelling it
afterwards will not start it.

::: warning Upgrading from ≤ 0.22
With the default `true`, labelling an issue no longer starts a session on its own —
comment `the-loop start`, or run `the-loop sessions start`. Set `false` for the
old behaviour.
:::

::: warning Upgrading from ≤ 4.2 (issue-135)
The default keywords changed shape from `the-loop:<verb>-execution` to `the-loop <verb>`.
If you rely on the shipped defaults (never set `keywords` explicitly), your comment
habit changes; an explicit `keywords` override in your own config is unaffected.
:::

### `control.keywords.start`

- **Type:** `string`
- **Default:** `the-loop start`

Start (or resume) execution for the work item.

### `control.keywords.stop`

- **Type:** `string`
- **Default:** `the-loop stop`

Close the session and end its harness.

### `control.keywords.pause`

- **Type:** `string`
- **Default:** `the-loop pause`

Hold events; the session keeps its conversation.

### `control.keywords.resume`

- **Type:** `string`
- **Default:** `the-loop resume`

Deliver events again.

### `control.keywords.execute`

- **Type:** `string`
- **Default:** `the-loop execute`

Answers the graph's [`phase-selection`](/capabilities/process-graph) gate
([issue-177](https://github.com/MadaraUchiha-314/the-loop/issues/177)): the authorized
user has chosen which phases this work item needs, so **freeze that selection and start
walking**. The tick state of the-loop's checklist comment at that moment is what gets
frozen — a checklist inside the execute comment itself wins over it.

Different in kind from the session commands, and worth knowing why: `execute` never
touches the session registry — it neither arms nor disarms anything — and the comment
carrying it is still **delivered**, because the gate's own exit chain is what reads the
selection. The authorization is identical: a named, allowlisted human, checked before
anything happens.

### `control.keywords.contribute`

- **Type:** `string`
- **Default:** `the-loop contribute`

Arms the work item exactly as `start` does — same spawn policy, same durable record,
same named-actor authorization — and additionally selects the **contribution loop**
(`pdlc-contribution-loop`,
[issue-185](https://github.com/MadaraUchiha-314/the-loop/issues/185)) for its outer
walk: the-loop joins an **existing, in-progress** issue or PR as a contributor rather
than owning it from scratch.

That loop refuses to begin until an authorized user has stated a **goal and success
criteria** — a `Goal:` line plus a `Success criteria:` bullet list, in one comment; the
comment carrying this keyword qualifies, so stating both there costs no extra round
trip. The criteria become the intervention's definition of done: its verification gate
holds until every one is met. See the
[process graph](/capabilities/process-graph) capability for the loop's phases.

### `control.keywords.do`

- **Type:** `string`
- **Default:** `the-loop do`

`contribute`'s sibling one loop over. Arms the work item exactly as `start` does — same
spawn policy, same durable record, same named-actor authorization — and additionally
selects the **ad-hoc loop** (`pdlc-adhoc-loop`,
[issue-225](https://github.com/MadaraUchiha-314/the-loop/issues/225)) for its outer
walk: a tactical task that runs **no PDLC process at all**.

That loop has three nodes — `work`, `review`, `complete` — and no spec chain, no
`goal-definition` gate, no phase-selection gate, no artifact gates and no review chain.
the-loop does the work, reports back on the thread, and treats **any** authorized reply
that is not a declaration of completion as more work, routing straight back to `work`.
The item ends when the requester says it is done, or when they close it.

:::note Typing this word is the declaration
There is no separate setting that turns the process off for a work item. The keyword
*is* the decision, and it is recorded like every other one — in the portable control
record, then in `work-item-state.json`'s `loop` field — so a reviewer of the resulting
change can see that no review chain ran, and who decided that. Set this option to an
empty string to remove the word from the vocabulary entirely.
:::

See the [process graph](/capabilities/process-graph) capability for the loop's shape and
what it deliberately omits.

### `control.keywords.review`

- **Type:** `string`
- **Default:** `the-loop review`

The same shape a third time — arms exactly as `start` does, same spawn policy, same
durable record, same named-actor authorization — and additionally selects the **review
loop** (`pdlc-review-loop`,
[issue-279](https://github.com/MadaraUchiha-314/the-loop/issues/279)): the-loop becomes
the **reviewer** of the thread it was typed on, never its author.

Typed on a pull request, the review binds to the **pull request itself**, even when the
PR links a ticket — the subject of a review is the change, where every other keyword's
subject is the work item delivering one. Typed on a **work item**, one review
conversation spans every pull request delivering it: the fill-in template additionally
asks which pull requests are in scope, pre-filled with the ones the-loop detects from
its own `pr-loops/` state and the work item's linked pull requests. The loop refuses to
begin until an authorized user states a **review brief** — `Questions:` / `Angles:` /
`Validations:` bullet lists,
at least one section, in one comment; the comment carrying this keyword qualifies, and
otherwise the-loop posts the fill-in template and waits. Each round answers the frozen
brief and lands as one comment on the thread; **any** authorized reply that is not a
declaration of completion is another round. The review session changes **no code**: it
commits nothing, pushes nothing and opens no pull request — a finding worth fixing is a
new work item.

Set this option to an empty string to remove the word from the vocabulary entirely. See
the [process graph](/capabilities/process-graph) capability for the loop's shape.

### `control.keywords.cleanup`

- **Type:** `string`
- **Default:** `the-loop cleanup`

The other end of the life cycle
([issue-186](https://github.com/MadaraUchiha-314/the-loop/issues/186)): release the
**local** resources this work item accumulated on the machine running the-loop.

:::danger Destructive, and deliberately unconditional
Cleanup kills the tmux session of **every** endpoint (the work item's own, plus one per
pull request delivering it), removes the workspace checkout — **uncommitted work in it is
gone** — and deletes the machine-local session record. It ignores
[`tmux.keepSessionOnClose`](#tmuxkeepsessiononclose) and
[`workspace.keepCheckoutOnClose`](#workspacekeepcheckoutonclose): those answer "what
should survive the end of the work", and a retention default that silently made this a
no-op would be a verb that lies.
:::

What it does **not** touch: the portable record (`control`, `poll`, and the frozen
graph — that is persistence and tracking, not a resource), the shared per-repository
clone, the checked-in spec tree, the event log, and anything remote. No branch, pull
request, issue or label is changed.

It works **retroactively** on anything the-loop ever tracked, with or without a live
session — a checkout left behind by a crash is reclaimed from the work-item ref alone —
and it durably **disarms** the item, like `stop`, so nothing re-spawns afterwards. The
work item's graph pointer moves to the terminal `cleanup` node first, so the teardown is
a recorded transition with a `loop:cleanup` label rather than a silent side effect.

Closing the work item does this on its own **when the close event names an authorized
actor**. When it names none — a bot, an automation, or a ticketing system whose close
action carries no identity — the-loop closes the session, defers the cleanup and records
why; this keyword is the remedy, and it is exactly why it exists.

That split falls along the ingress. A **webhook** `closed` event carries `sender`, so a
closure by an authorized user cleans up by itself. A closure the **poller** detects is
reconstructed from the item's state and names nobody — so on a polling deployment every
closure defers, and this keyword is how cleanup happens.

### `control.keywords.add-collaborator`

- **Type:** `string`
- **Default:** `the-loop add-collaborator`
- **Related:** [`the-loop add-collaborator`](/cli/commands/add-collaborator) · [webhook-triggers](/capabilities/webhook-triggers)

Grant a GitHub login **work-item collaborator** status on this work item
([issue-307](https://github.com/MadaraUchiha-314/the-loop/issues/307)):

```text
the-loop add-collaborator @dana
the-loop add-collaborator @dana @ann — they know the retry path
```

From then on that login's comments on this work item — and on the pull requests it
delivers, in any repository — are delivered to the session as **agent input**. A pull
request counts when the-loop linked it (`the-loop pr create --work-item`,
`the-loop sessions link-pr`). One that only names the work item in its branch or body
does not carry the grant (issue-560).

That is the whole grant. A work-item collaborator cannot issue a control command (these
two included, so a grant is never transitive), cannot spawn or arm a session, and cannot
satisfy a human gate: `phase-selection`, `goal-definition`, the review brief, artifact
approval and security sign-off all read
[`authorizedUsers`](#authorizedusers), and a grant puts nobody on that list.

Only a **named** login in `authorizedUsers` may grant. A grant is scoped to **one** work
item — the same person on another one needs another grant — and is cleared when the item
closes. Logins are matched case-insensitively and stored without the `@`.

Several `@login` tokens may follow one keyword, and the keyword may appear more than once
in a body; scanning stops at the first token after the keyword that is not an `@login`,
so prose after the names is ignored. A body naming **no** valid login is refused
(`control.rejected` / `missing-collaborator`) — and only GitHub's login shape counts, so
nothing else from the comment reaches the roster, a path or an argv.

:::tip Not `.the-loop/collaborators.yaml`
That file names a *project's* stewards and their roles for the plugin, and the daemon
never reads it. This is runtime state: a roster per work item.
:::

### `control.keywords.remove-collaborator`

- **Type:** `string`
- **Default:** `the-loop remove-collaborator`
- **Related:** [`the-loop remove-collaborator`](/cli/commands/remove-collaborator)

Revoke a grant. Same authorization — a named login in `authorizedUsers`, never the
collaborator themselves — and it takes effect on the next event, because the roster is
read per event and never cached in a running session.

### `control.keywords.add-channel`

- **Type:** `string`
- **Default:** `the-loop add-channel`
- **Related:** [`the-loop add-channel`](/cli/commands/add-channel) · [channels](/capabilities/channels)

Declare a **collaboration channel** on this work item
([issue-375](https://github.com/MadaraUchiha-314/the-loop/issues/375)):

```text
the-loop add-channel slack@#tmp-issue-375   — the name people know it by
the-loop add-channel slack@C0TMP375         — or its conversation id
the-loop add-channel slack://C0TMP375       — same thing, stored canonically
the-loop add-channel slack@#tmp-issue-375 --listen all   — hear every message, not only mentions
```

From then on this work item's updates are posted in that channel instead of
[`channels.slack.channel`](/config/cli/channels-options#slack-channel), and messages there
that **address the-loop** (`@the-loop …`,
[issue-389](https://github.com/MadaraUchiha-314/the-loop/issues/389)) from that channel's
authorized users and this work item's collaborators reach this work item as input rather
than opening a new one. A top-level message in a declared room is a reply on the work
item, never a kickoff — a dedicated room has one subject.

**`--listen mentions|all`** (default `mentions`) is the room's one switch. A declared
room hears only messages carrying the mention; `all` makes every message an authorized
member or collaborator types there input, as a room was before issue-389, and the
mention there is simply a message. The mode is recorded on the declaration with the
declaration's own provenance, a re-declaration replaces it, a value outside the two reads
as `mentions`, and — because switching a room is an act on the work item — only a named
login in `authorizedUsers` may set it, on the ticket, from the CLI
([`the-loop add-channel --listen`](/cli/commands/add-channel)) or by mention; a
collaborator's attempt is refused (`control.rejected`). `the-loop channels threads`
prints the mode. The mention rule itself, the grammar after it and who may say what are
in the [Slack guide](/guide/slack#addressing-the-loop).

**It grants nobody anything.** Who may speak is still `channels.slack`'s principals; who
may direct the loop is still [`authorizedUsers`](#authorizedusers); who may be input on one
work item is still the collaborator roster. A channel is a place, not a person, which is
why declaring the room and inviting the people can happen in either order.

Only a **named** login in `authorizedUsers` may declare. A declaration is scoped to **one**
work item and is cleared when the item closes. **One channel per type per work item** — a
second declaration *moves* the conversation, opening a root in the new room and leaving a
pointer in the old thread — and **one work item per channel**: a channel another live work
item declares is refused (`control.rejected` / `channel-taken`), because attributing a
room's messages must not be a guess.

The argument is `<type>@<target>`, validated per type and never treated as prose. A Slack
target may be the channel's **name** or its **conversation id**: a name is resolved to an
id when the channel is declared — which needs the app's `channels:read` (public) /
`groups:read` (private) scopes and a bot that can see the channel — and the **id** is what
is stored, so a later rename changes nothing and no message costs a lookup. A name that
resolves to nothing, a type the-loop has no adapter for, and a body naming no valid channel
are each refused (`control.rejected` / `missing-channel`) rather than stored.

### `control.keywords.remove-channel`

- **Type:** `string`
- **Default:** `the-loop remove-channel`
- **Related:** [`the-loop remove-channel`](/cli/commands/remove-channel)

Undeclare a collaboration channel. Same authorization — a named login in
`authorizedUsers` — and it takes effect on the next event, because the declarations are
read per event and never cached in a running session. The conversation returns to the
central channel at the next update; the thread already open in the room stays bound, so
replies in it still reach the work item.

### `control.keywords.quiz-taken`

- **Type:** `string`
- **Default:** `the-loop quiz-taken`
- **Related:** [the quizzes](/operating-model/reference/quiz), [decision-158](/decisions/decision-158)

What a **reviewer** replies on a pull request to say they took the work item's code quiz.

**This is the one open keyword.** Every other keyword here is refused for anyone outside
`authorizedUsers`. This one is accepted from any account that can comment, because it can
do exactly one thing: add that person's login to the who-has-taken-it table in the pull
request description.

- It gates nothing. The author's ticked box is still the only answer to the `code-quiz`
  gate.
- It starts, resumes and spawns nothing, and it is never delivered to a session.
- None of the comment's text is kept: only the author's login, as GitHub reports it.
- It is recorded only on a pull request that delivers a work item, after that work item's
  code quiz was posted. Anywhere else nothing is recorded.

It follows the parse rule of every keyword: it must open the comment, alone on its line.
A comment that also opens a line with another keyword is not read as this one. It may not
be spelled like another keyword; the config is refused at load if it is.

Set it to an empty string to disable the word. The banner then asks only the author to
tick the box. Recorded replies are in the event log as `graph.quiz_taken`.

### `control.commands`

- **Type:** `object` — command word → `{graph, keyword?}`
- **Default:** `{}` — every arming command selects its shipped loop
- **Related:** [bringing your own graph](/cli/graphs) · [top-level `graphs`](/config/cli/graphs-options) · [`the-loop graph loops`](/cli/commands/graph#loops) · [decision-136](/decisions/decision-136)

Which graph each arming command selects
([issue-343](https://github.com/MadaraUchiha-314/the-loop/issues/343)). A command with no
entry keeps the loop it has always selected: `start` the work-item loop, `contribute` the
contribution loop, `do` the ad-hoc loop, `review` the review loop. You need an entry only to
change that.

```yaml
routing:
  control:
    commands:
      triage: {graph: acme-triage-loop}                          # a new word
      scan: {graph: acme-scan-loop, keyword: "@acme scan"}       # a new word, own keyword
      do: {graph: acme-quick-loop}                               # re-pointed
```

A **key** is a command word: lowercase letters, digits and hyphens.

- **One of `start`, `contribute`, `do` or `review`** is re-pointed. Everything else about
  the command is unchanged, and `review` still binds to the pull request it was typed on.
- **Any other word is a new command.** It arms exactly as `start` does — the same
  authorization, the same spawn policy — and selects its graph.
- **Refused:** `stop`, `pause`, `resume`, `execute`, `cleanup`, the collaborator and
  channel commands (they select no loop), and the-loop's own CLI verbs (`graph`, `check`,
  `sessions`, …), because a comment quoting `the-loop graph complete …` must never arm a
  work item.

Each value is a mapping:

- **`graph`** (required) is a shipped outer-path loop (`pdlc-work-item-loop`,
  `pdlc-contribution-loop`, `pdlc-adhoc-loop`, `pdlc-review-loop`) or a name declared
  under the top-level [`graphs`](/config/cli/graphs-options). Anything else fails the load.
- **`keyword`** (a new command only) is the text a person types. It defaults to
  `the-loop <word>` and is matched like every other keyword. A keyword equal to one already
  configured is refused. A built-in command's keyword is set under `control.keywords`
  above, not here.

Keywords match as **whole tokens, case-insensitively**, and only where a comment **opens**
with one; a further keyword counts only when it opens a line of its own (issue-498). A
keyword mid-sentence, in backticks, in a quote or in a code block is conversation and is
forwarded like any comment. Setting one to an empty string disables that command. A
comment that opens lines with **two different** keywords executes neither and is forwarded
as conversation. Commands live in
**comments**: a keyword in an issue body or a PR description is not one. Opening an issue
that already carries the label arms it, exactly like labelling an existing one.

## Process graph

### `graph.enabled`

- **Type:** `boolean`
- **Default:** `true`
- **Related:** [process-graph](/capabilities/process-graph) · [`the-loop graph`](/cli/commands/graph)

Couple dispatch to the-loop's [process graph](/capabilities/process-graph). Before this,
the ingress and the graph never met: spawning a session left the work item's graph
unentered, so the entry hooks never wrote the `loop:<phase>` labels, and an arriving
comment never reached the human gate waiting for it.

With it on, a spawn enters the graph's start node and a delivered event advances **at most
one** node boundary, carrying the event's comments to the gate's `classify-feedback`.
Best-effort by design: a graph failure is logged (`graph.link_failed`) and never costs the
delivery. `false` restores the pre-issue-113 behaviour, where the graph moves only when a
human or CI runs `the-loop graph advance`.

### `graph.specDir`

- **Type:** `string`
- **Default:** `docs/specs`
- **Related:** [decision-123](/decisions/decision-123) · [harness config](/config/harness-config) · [`check`](/cli/commands/check)

Where the work items' specs live, relative to the checkout root, in **every** repository
this instance drives. One value for the whole instance: since
[issue #352](https://github.com/MadaraUchiha-314/the-loop/issues/352) the CLI reads no
repository's harness config, and the loop's convention is `docs/specs/<id>/` — set this
only for an instance whose repositories are laid out differently. Empty reads as the
default. `the-loop check --spec-dir` / `the-loop graph --spec-dir`
override it for one invocation, which is what a CI job in a repository with an unusual
layout uses.

A work item with no directory under the resolved path is skipped, which is what makes the
coupling inert for repositories that keep no specs. The skip is recorded as
`graph.skipped` in [`the-loop events`](/cli/commands/events) with the resolved directory
and the reason — a work item that is labelled, armed and spawned but whose graph never
moves is answerable from the event log.

::: warning Until 14.x this was an override, and the repository decided
issue-123 had made an empty value mean "read the work item's own harness config",
so one daemon could serve repositories with different layouts. That read is gone with
the rest of the CLI's harness-config reads; an instance now drives every repository under
this one directory.
:::

### graph.hooks

- **Type:** `object` — the `modules` and `attach` lists documented below
- **Default:** none (no hooks)
- **Related:** [process-graph](/capabilities/process-graph) · [adding a hook](/cli/hooks) · [decision-096](/decisions/decision-096) · [decision-123](/decisions/decision-123)

Hooks of **your own** on the-loop's process graph, applied to every checkout this instance
drives. Until issue-352 a repository declared them under `graph.hooks` in its harness
config and this block held only a switch to refuse them (`repoHooks`); the CLI reads no
repository's declaration any more, so the declaration is yours — and the switch is gone,
because a hook you did not write here does not run.

```yaml
routing:
  graph:
    hooks:
      modules:
        - path: .the-loop/hooks/house_rules.py     # a .py file inside each checkout
        - module: acme_loop_hooks.compliance       # or an installed dotted name
      attach:
        - hook: x-licence-header
          node: implementation
          boundary: exit
        - hook: x-arch-signoff
          node: design
          with: {board: platform}
```

**Those modules execute inside the-loop's own process, with your credentials** — the same
statement [`critics[]`](/config/cli/critics-options) carries. Review an entry like code.
`the-loop graph hooks` prints what is declared without importing any of it; `the-loop
check` is what loads it, and a declaration that cannot load fails there rather than being
skipped.

### `graph.hooks.modules[].path`

- **Type:** `string`
- **Default:** none — exactly one of `path` or `module` per entry

A `.py` file relative to the checkout root and inside it. An absolute path, a `..` escape
or a symlink leaving the tree is refused — hook code is run from the checkout the loop
walks, never from elsewhere on the machine.

### `graph.hooks.modules[].module`

- **Type:** `string`
- **Default:** none — exactly one of `path` or `module` per entry

An importable dotted module name installed alongside the-loop's CLI — how a team ships
shared hooks as a package.

### `graph.hooks.attach[].hook`

- **Type:** `string`, matching `^x-.+`
- **Default:** none — required

The hook's registered name. Must start with `x-`: only your own hooks may be attached,
since attaching a shipped hook elsewhere would be editing the-loop's process.

### `graph.hooks.attach[].node`

- **Type:** `string`
- **Default:** none — required

The node to attach to, e.g. `design` or `implementation`. `the-loop graph show` lists the
nodes of the loop being walked.

### `graph.hooks.attach[].boundary`

- **Type:** `string` — `entry` | `exit`
- **Default:** `exit`

Which of the node's two chains to append to: `exit` gates leaving the node, `entry` runs
on arrival.

### `graph.hooks.attach[].with`

- **Type:** `object`
- **Default:** `{}`

Typed parameters handed to the hook as `ctx.params`, exactly as a shipped chain entry's
`with:` is.

### `graph.hooks.attach[].loops`

- **Type:** `string[]` — shipped loop names or your own from the top-level [`graphs`](/config/cli/graphs-options)
- **Default:** none — the attachment applies to every loop
- **Related:** [bringing your own graph](/cli/graphs) · [decision-136](/decisions/decision-136)

The loops this attachment applies to
([issue-343](https://github.com/MadaraUchiha-314/the-loop/issues/343)). Omitted, it applies
to **every** loop, and a loop that does not declare the node fails to load — which is what
you want for a typo, and not what you want for a hook on `design` once a graph without a
`design` node is in use. Scope such an attachment: `loops: [pdlc-work-item-loop]`. A name
that is neither shipped nor declared fails the load.

## Where sessions run

### `spawnWorkdir`

- **Type:** `string`
- **Default:** `.`

Working directory for sessions spawned on unmatched events. Used **only** when
`workspace.root` is unset; with a workspace configured, each spawned session runs in its
own per-work-item checkout instead.

### `workspace.root`

- **Type:** `string`
- **Default:** `""` (workspace disabled)
- **Related:** [decision-034](/decisions/decision-034)

Path to the workspace root where repositories are checked out, e.g.
`~/.the-loop/workspace` — `~` **is** expanded here, unlike
[`state.root`](/config/cli/#state-root). When set, the dispatcher checks out each event's repository under
this root and runs the spawned session there instead of the static `spawnWorkdir` — so
concurrent work items never share a working tree. Empty (the default) disables it.

Auth is the operator's own git credentials (`gh auth setup-git`, an SSH key, a credential
helper). The daemon holds no token of its own.

### `workspace.strategy`

- **Type:** `'worktree' | 'clone'`
- **Default:** `worktree`

Checkout layout:

| Value | Layout | Trade-off |
|-------|--------|-----------|
| `worktree` | one shared clone per repo at `<root>/<host>/<owner>/<repo>`, plus one git worktree per work item under `<root>/.worktrees/…` | concurrent work items on a repo share objects — cheap |
| `clone` | one folder per work item at `<root>/.work-items/<slug>/`, holding a full clone of each repo it touches | self-contained, simpler to reason about and clean up when a work item spans several repos, at the cost of a full clone each |

Both layouts make each clone the same way (issue-569). One caller at a time
checks, clones or fetches a destination, under a lock file at
`<root>/.locks/<destination>.lock`; a caller that waits longer than
`dispatchTimeoutSeconds` fails and the spawn is retried. A new clone is built
under `<root>/.clone-staging/` and renamed into place when git succeeds, so a
failed or killed clone never sits at the real path. A shared clone whose HEAD does not
resolve (left half-built by an older version) is repaired in place on the next
spawn: the-loop fetches, detaches HEAD at origin's default branch and logs a
warning. It never deletes the clone, because worktrees keep their git data in
it. Both hidden directories are the-loop's own and safe to delete while no
spawn is running.

### `workspace.cloneProtocol`

- **Type:** `'https' | 'ssh'`
- **Default:** `https`

Preferred clone URL scheme. `https` uses the payload's `clone_url` (or
`https://<host>/<owner>/<repo>.git`); `ssh` uses `ssh_url` (or
`git@<host>:<owner>/<repo>.git`).

### `workspace.defaultHost`

- **Type:** `string`
- **Default:** `github.com`

Host directory used when the event payload carries no `html_url` to infer it from — the
poller's leaner payloads, for instance. Set it to your enterprise domain on a GitHub
Enterprise deployment. This names a **directory** under `workspace.root`; which GitHub
the-loop *talks to* is [`integrations.github.host`](/config/cli/integrations-options#github-host)
(issue-311), and the two are deliberately separate keys.

### `workspace.keepCheckoutOnClose`

- **Type:** `boolean`
- **Default:** `false`

Keep a work item's checkout after its PR is merged or closed, for post-mortem, instead of
removing it — the worktree under `worktree`, the work-item folder under `clone`. The
shared per-repo clone is always kept under `worktree` regardless.

### `workspace.gitBinary`

- **Type:** `string`
- **Default:** `git`

Path or name of the git binary used for clone and worktree operations.

## How sessions are hosted

Every spawned session is hosted as the interactive harness TUI in a named tmux session
(`loop-<slug>`) a human can attach to, watch and type into — see
[interactive-sessions](/capabilities/interactive-sessions). There is no runner choice: the
headless `process` runner was removed (issue-156, [decision-056](/decisions/decision-056)),
and a leftover `runner` key in the config is ignored with a startup warning. `tmux` is
therefore a required dependency of both ingress daemons.

### `tmux.keepSessionOnClose`

- **Type:** `boolean`
- **Default:** `true`

Leave the tmux session running when the work item's session is closed (PR merged/closed,
or `sessions close`), so the transcript stays attachable; the registry entry closes either
way. `false` restores kill-on-close.

Retained sessions **accumulate** until you kill them —
`the-loop sessions list --status closed` finds them, `sessions close --kill-tmux` ends one
— and a new spawn for the same work item **reclaims** the deterministic `loop-<slug>` name,
clearing whatever was retained under it. "Retained" means its harness has exited, which
the default `killHarnessOnClose: true` guarantees; a session whose harness is **still
running** is never reclaimed silently (issue-146). On the respawn path the pending event
is delivered into it instead (`session.respawn_averted`); on a from-scratch spawn, which
has no registered session to deliver into, the spawn fails with the remedy in the log —
`tmux kill-session -t loop-<slug>`, or `the-loop sessions reset --work-item <ref>`.

### `tmux.remainOnExit`

- **Type:** `boolean`
- **Default:** `true`

Set tmux's `remain-on-exit` on spawned sessions, so the pane and its scrollback survive the
harness process exiting. Best-effort: an older tmux that rejects it only warns. Events
delivered to a session whose pane has died still trigger a respawn — a dead pane never
silently swallows an event.

### `tmux.resumeOnRespawn`

- **Type:** `boolean`
- **Default:** `true`

When a dead tmux session is respawned, continue the **same** harness conversation
(`claude --resume <recorded id>`) instead of booting a blank one, so the agent keeps what
it knew about the work item. The registry keeps that id, so repeated crashes converge on
one conversation.

So a tmux session that was killed while the-loop still considered it active is recovered
on the next event *with its conversation intact*: a fresh `loop-<slug>` session running
`claude --resume <the recorded id>`, in the session's recorded cwd.

Anything doubtful falls back to a fresh conversation and says so — `session.resume_failed`
in [`the-loop events`](/cli/commands/events), plus `resumed: false` on
`session.respawned`. Doubtful means: the harness has no interactive resume (anything but
Claude Code today), the recorded id is missing or malformed, tmux failed, or the resumed
harness exited immediately, which is what an unresumable id looks like. A tmux session
already **holding** the name is not doubt about the conversation and is not reported as
such — it is handled by the occupancy rules under `tmux.keepSessionOnClose` above.

### `tmux.resumeProbeSeconds`

- **Type:** `number`
- **Default:** `2`

How long a resume waits before checking the harness is still running. `tmux new-session -d`
succeeds the moment the pane forks, while a harness that cannot resume exits in a fraction
of a second — without the probe such a respawn would report success forever while events
went nowhere. `0` checks immediately. A probe tmux is too busy to answer counts as **live**,
so a loaded server no longer discards a resume that in fact took (issue-146).

### `tmux.killHarnessOnClose`

- **Type:** `boolean`
- **Default:** `true`

When the work item closes and its tmux session is **kept**, end the harness process inside
it — so the retained pane is a *record* of what happened, not a live TUI a stray keystroke
or paste could resume. SIGTERM, escalating to SIGKILL; `remain-on-exit` is re-set first so
the scrollback survives the process.

### `tmux.harnessKillGraceSeconds`

- **Type:** `number`
- **Default:** `5`

How long the harness gets to exit after SIGTERM before SIGKILL. `0` escalates immediately.

### `tmux.finishGraceSeconds`

- **Type:** `number`
- **Default:** `300`
- **Since:** issue-405

How long a work item's closure is **held** when it ends while its session stands on the
graph's terminal node — the endgame, where the session posts its completion summary and
claims `the-loop graph complete <id>`. A merge whose body says `Closes #N` closes the
ticket the moment it lands; before this the close path ended the harness and removed the
checkout mid-summary. The session's completion claim ends the hold at once; the deadline
ends it regardless (`session.closing` when held, then `session.autoclosed` with
`waited_seconds` and `finished`). A session anywhere else in the graph, a dead pane or a
graph that cannot be read is closed immediately, as before; a reopen during the hold
cancels it. `0` restores the immediate close.

### `tmux.sessionPerPr`

- **Type:** `string` (`never` · `cross-repository` · `always`) — the legacy booleans still parse
- **Default:** `cross-repository`
- **Related:** [decision-064](/decisions/decision-064), [decision-088](/decisions/decision-088), [decision-092](/decisions/decision-092), [decision-093](/decisions/decision-093)

How many tmux+claude sessions a work item's pull requests get. A pull request that gets one
is recorded on the work item's single session record (`sessions list --format json` shows
them under `pullRequests`), spawned lazily by the first event that needs it, and announced
on the work item like any other spawn.

::: tip This is the **default**, not the verdict (issue-260)
Each work item states its own answer at `phase-selection` — three checklist rows,
`pr-sessions-never` / `pr-sessions-cross-repository` / `pr-sessions-always`, with the value
you set here already ticked. An authorized `the-loop execute` freezes the choice into that
work item's portable record, and routing reads it there first; this key answers for every
work item that left the rows alone, and for every work item started before the question
existed. One repository has both a one-repo bugfix and a three-repo migration, and they can
now differ. See [decision-093](/decisions/decision-093).
:::

| Value | A pull request in the work item's own repository | A pull request in another repository |
|---|---|---|
| `never` | the work item's session | the work item's session |
| `cross-repository` *(default)* | the work item's session | its own session |
| `always` | its own session | its own session |

- **`never`** is the pre-issue-172 shape: one work item, one conversation, whatever opens
  against it.
- **`cross-repository`** splits off the case the inner loop was built for (issue-183) — a
  contribution this work item makes elsewhere, which has a repository of its own to work in.
  A pull request in the work item's *own* repository is that work item's delivery: same
  branch, same checkout, and under `outer-loop-on-pull-request` the same conversation the
  work item's session is already holding on it.
- **`always`** is a conversation per pull request anyway (issue-258). Read the box below
  before setting it — as a default, or as a work item's own selection.

::: warning `always` needs a checkout per pull request — in practice `strategy: clone`
An endpoint gets a conversation only when it gets a **working tree of its own**
([decision-088](/decisions/decision-088) D2), in every mode. That rule is not relaxed by
`always`, because relaxing it is exactly the [#253](https://github.com/MadaraUchiha-314/the-loop/issues/253)
defect: two harness conversations on one branch, no lock, interleaved commits and duplicated
verification.

Under [`workspace.strategy: worktree`](#workspacestrategy) the work item's own session holds
the pull request's branch, and **two worktrees of one clone cannot both check out one
branch** — that is git, not policy. So a same-repository endpoint declines under `worktree`
and is served under [`clone`](#workspacestrategy), where it gets an independent clone that
really is on the pull request's code.

A decline is not a lost event: it is delivered into the work item's session and recorded as
`session.pr_session_declined`. If you set `always` and see one session, `the-loop events`
says which of `no-separate-checkout`, `workspace-failed` or `shared-worktree` it was. The
work item's session is told too: the event arrives behind a short notice naming the pull
request and the reason (issue-538).
:::

Whatever the mode, the work item's own session gets one short notice each time one of its
pull requests' sessions is spawned, declined, respawned, merges, closes, completes or
escalates, and a merge re-checks the `await-inner-loops` gate the work item may be parked
on. No setting governs this; `session.pr_notice_*` in `the-loop events` records each
notice.

A cross-repository endpoint has the same requirement, and it is why
[`workspace.root`](#workspaceroot) must be set for any mode but `never` to produce a second
session at all.

A PR closing (merged or not) ends only **that PR's** session, through the same
`keepSessionOnClose`/`killHarnessOnClose` rules as any close; the work item's session
keeps running until the item itself ends. This is issue-101's several-PRs rule expressed
in the model rather than special-cased.

In every mode, *which* work item owns a PR's events is read from the session record, never
re-derived from GitHub on each event — and *how many conversations* those events are spread
across is read from the work item's own frozen selection, falling back to this key.

::: tip Upgrading from the boolean
`true` and `false` still validate and still mean what they mean today — `true` is
`cross-repository`, `false` is `never`. Nothing changes on upgrade unless you edit the file.
A value that is neither a boolean nor one of the three names resolves to `cross-repository`
with a warning, never to `always`.
:::

### `webTerminal.enabled`

- **Type:** `boolean`
- **Default:** `false`
- **Related:** [decision-021](/decisions/decision-021)

Serve the tmux sessions over HTTP via [ttyd](https://github.com/tsl0922/ttyd), verified at
receiver start.

::: danger ttyd has no authentication of its own
Access control is entirely environmental — localhost, a VPN, or your hosting provider's
network. A browser terminal onto a tmux session is a shell on your machine. Leave this off
unless you have deliberately put something in front of it.
:::

### `webTerminal.host`

- **Type:** `string`
- **Default:** `127.0.0.1`

Interface/IP ttyd binds. Keep `127.0.0.1` unless the network layer protects wider exposure.

### `webTerminal.port`

- **Type:** `integer` (1–65535)
- **Default:** `7681`

ttyd listen port.

## Idle sessions and unanswered questions

A session the daemon drives must not go idle unnoticed (issue-551). The control-plane
service watches each live session's turn records. A session that ended a turn with work
owed, and took no new turn, is told to continue. When the nudges are spent, a person is
told once, in the work item's conversation (`session.stalled`).

The same watcher keeps the deadline of a question asked with
[`the-loop ask`](/cli/commands/ask): it takes the default when nobody answered in time, or
posts one reminder when the question has no default.

A config without these two blocks behaves as the defaults say. A session whose harness
hooks are not installed writes no turn record, is not watched, and is shown as
`not watched`.

### `watchdog.enabled`

- **Type:** `boolean`
- **Default:** `true`
- **Since:** issue-551

Run the watchdog. `false` sends no nudge and no stall notice. The Stop gate, the turn
records and the ask deadlines below are not affected.

### `watchdog.idleSeconds`

- **Type:** `integer` (1 or more)
- **Default:** `600`
- **Since:** issue-551

How long a session may sit idle, with work owed and no wait in effect, before it is
nudged. The time is counted from the moment the reason for its last stop lapsed, not from
the turn's end: a session whose declared wait expired at 17:40 is idle from 17:40.

### `watchdog.maxNudges`

- **Type:** `integer` (0 or more)
- **Default:** `2`
- **Since:** issue-551

How many nudges one visit to a node gets before the stall notice (`session.nudged`). The
count belongs to the node visit, not to the idle period, so a session that answers every
nudge with one empty turn is not nudged forever. `0` skips the nudges and goes to the
notice.

### `watchdog.maxWaitSeconds`

- **Type:** `integer` (1 or more)
- **Default:** `3600`
- **Since:** issue-551

The longest wait `the-loop wait` accepts; a longer one is refused. It is also the longest
time background work the harness reports is believed without a new turn.

### `asks.minDefaultWaitSeconds`

- **Type:** `integer` (1 or more)
- **Default:** `1800`
- **Since:** issue-551

The shortest time a person gets to answer before `the-loop ask --default … --after …`
takes its default. A shorter `--after` is raised to this, and the command's output says
so.

### `asks.reminderSeconds`

- **Type:** `integer` (0 or more)
- **Default:** `7200`
- **Since:** issue-551

How long a question with no default stays unanswered before one reminder is posted on its
thread (`session.ask_reminded`). `0` sends no reminder.

## Invoking the harness

### `harnessArgs.claude`

- **Type:** `string[]`
- **Default:** `[]`
- **Deprecated** since 16.0.0 — declare it as
  [`harnesses[].args`](/config/cli/harnesses-options#harnesses-args) instead. Still
  read, with a warning at start-up.

Extra CLI args passed to Claude Code, e.g. `["--permission-mode", "acceptEdits"]`. The
dispatcher never widens permissions itself — whatever you put here is exactly what is
passed.

Both homes are resolved through one resolver and reach **every** session the-loop
launches on this harness — a work item's first session, the one spawned when its
`phase-selection` gate is answered, a respawn, a pull request's own session, a standing
session that inherits its arguments, and the argv `the-loop models check` probes with
([issue-377](https://github.com/MadaraUchiha-314/the-loop/issues/377); until 19.2.0
only the deprecated key reached the sessions, so a config that had moved to the new
home launched them bare). When a harness is declared in both, `harnesses[].args` wins
and `the-loop models list|check` says so; the two are never merged.

### `harnessArgs.codex`

- **Type:** array of strings.
- **Default:** `[]`.
- **Deprecated:** use `harnesses[].args` for `name: codex`.

`the-loop migrate-config` moves these arguments into the top-level declaration.
Codex sandbox and approval flags remain the operator's choice.

### `harnessArgs.cursor`

- **Type:** `string[]`
- **Default:** `[]`
- **Deprecated** since 16.0.0 — see `harnessArgs.claude` above.

Extra CLI args passed to `cursor-agent`, e.g. `["--force"]`.

### `promptTemplate`

- **Type:** `string`
- **Default:** `skills/the-loop/templates/webhook-event-prompt.md`

`string.Template` rendered into the prompt that **resumes** a session. This is the-loop's
internal template; the dispatcher falls back to a built-in default when the path is absent,
which is the normal case in a project repository that does not carry the-loop's templates.
Set a repo-relative path to override.

The placeholders a template may declare:

| Placeholder | What it renders |
|---|---|
| `$work_item` | The work item's ref, e.g. `github:octo/repo#15` |
| `$event` / `$action` | The GitHub event name and its action |
| `$repository` | `owner/repo` |
| `$delivery_id` | The delivery id, for tracing against [`the-loop events`](/cli/commands/events) |
| `$interaction_directive` | Where this session takes its answers from — see [`interaction.mode`](#interactionmode). **Appended** if the template omits it |
| `$graph_context` | Where the item stands in the process graph; empty when there is no context |
| `$payload_excerpt` | What happened, distilled |

`$payload_excerpt` is **not** the raw webhook payload. Since issue-243 it is a field
allow-list per event: a comment renders as its body, its `html_url` and its author's
login — no `sender`, no `issue` object, no `api.github.com` URLs — an inline review
comment adds its `path` and `line` ahead of the body, and lifecycle and CI events keep
their number/title/state and name/status/conclusion. Free text is capped **per field**, so
a pasted 10 KB log costs its own tail and never the comment's URL, and the block is always
parseable JSON. The full payload is still what routing, `authorizedUsers`, control
keywords and reactions judge by — the distillation is what the *agent reads*. See
[webhook-triggers](/capabilities/webhook-triggers) for the per-event table.

### `spawnPromptTemplate`

- **Type:** `string`
- **Default:** `skills/the-loop/templates/webhook-autoexecute-prompt.md`

`string.Template` rendered into the prompt for a **newly spawned** (auto-execute) session —
it kicks off the `work-on` flow. Same fallback behaviour as `promptTemplate`.

### `interaction.mode`

- **Type:** `string` (`work-item` | `cli`)
- **Default:** `work-item`
- **Related:** [decision-052](/decisions/decision-052) ·
  [webhook-triggers](/capabilities/webhook-triggers)

Where a session the daemon drives takes its **answers** from. Before this existed, a
spawned session was never told whether a human was at its terminal, so the model guessed —
and both guesses fail. A session asking interactively when nobody ever attaches to its
tmux pane asks into a void; an operator sitting in an attached pane gets round-tripped
through GitHub for no reason.

| Mode | The agent asks… | Still records the decision on the ticket? |
|------|-----------------|------------------------------------------|
| `work-item` (default) | as a comment on the issue/PR — via [`the-loop ask`](/cli/commands/ask), which stamps the loop-prevention marker centrally and records the wait as `session.awaiting_input` — then **waits**: the reply arrives as the next event, or straight into the pane via `POST /api/v1/sessions/reply` | yes (it *is* the comment) |
| `cli` | interactively, in its own session | yes — the outcome, as a comment |

Like every option on this page, it is **not webhook-only**: the poller reads the same
`routing` block verbatim, so one declaration governs both ingresses.

The resolved mode reaches the agent through the `$interaction_directive` placeholder in
[`promptTemplate`](#prompttemplate) / [`spawnPromptTemplate`](#spawnprompttemplate). A
custom template that omits the placeholder gets the directive **appended** rather than
dropped, so the rule cannot be lost to a template edit. The mode also appears on
`session.spawned` in [`the-loop events`](/cli/commands/events).

In `work-item` mode the mode is also **enforced**, not just stated (issue-426). Every
Claude Code session launched for a work item gets `--disallowedTools=AskUserQuestion`,
placed after [`harnesses[].args`](/config/cli/harnesses-options#harnesses-args) and right
before the prompt. That tool's multiple-choice menu renders only in the tmux pane and
waits for a keypress. In a pane nobody watches, it froze the session with nothing on the
ticket, while later messages were recorded as delivered and never read. Without the
tool, the agent asks in text or through `the-loop ask` and its turn ends. **`cli` is the
opt-out:** an operator who answers in the pane keeps the tool. A reload applies from the
next launch, and standing sessions are not affected.

::: tip Why the default is `work-item`
A tmux session is *attachable*, not *attended* — the-loop announces the `tmux attach`
command precisely because nobody is there yet. So the default is the channel that reaches
a human who was not watching. An unrecognised value resolves to `work-item` with a warning,
never to `cli`: a wrong `work-item` leaves a visible comment awaiting a reply, a wrong `cli`
leaves a question in a void.
:::

Independent of the mode, iteration on a **generated artifact** (`brainstorm.md`,
`requirements.md`/`bugfix.md`, `design.md`, `tasks.md`) always happens in pull-request
review. That is an invariant of the loop rather than a setting — see the skill's
`reference/collaboration.md`.

### `harnessTrust.enabled`

- **Type:** `boolean`
- **Default:** `true`
- **Related:** [decision-036](/decisions/decision-036), [decision-052](/decisions/decision-052)

Pre-seed the harness's own config before each spawn so the session starts working instead
of stopping on an interactive dialog.

Claude Code's **workspace-trust** dialog ("Accessing workspace: … Yes, I trust this
folder") and its one-time **bypass-permissions disclaimer** are not permission *rules*,
which is why no CLI flag — `--dangerously-skip-permissions` very much included — silences
them. And since every work item gets its own checkout, every spawn lands in a directory the
harness has never seen. The result was a daemon that looked healthy (`session.spawned`
logged, prompt pasted) while the TUI sat on a modal nobody was there to answer.

So before each spawn the-loop writes exactly what the harness is about to ask for, on the
**exact spawn directory**: `hasTrustDialogAccepted` and `hasCompletedProjectOnboarding`
(plus a wider entry per `harnessTrust.scope` below), and
`skipDangerousModePermissionPrompt` only per `acceptBypassPermissions`.

The writes are deliberately narrow: those keys only, merged into what is already there,
temp file plus atomic rename, `0600` on files it creates, **nothing written at all** when
the value is already correct, and a file that does not parse as JSON is reported and left
alone. Every applied change is auditable with `the-loop events --type 'workspace.trust*'`.
Failures are best-effort — a warning, a `workspace.trust_failed` record, and the spawn
still happens. `cursor-agent` has no such config surface, so it is a silent no-op there.

::: warning Know what "trusted" buys the checkout
Workspace trust is what lets a repository's **own** `.claude/settings.json` pre-approve
tool permissions and add directories to the workspace. Pre-trusting a clone therefore
honours grants authored by anyone who can push to that repository — the same thing you
would be agreeing to by answering the dialog by hand. `enabled: false` is the opt-out; it
brings the dialog back.
:::

### `harnessTrust.scope`

- **Type:** `'workspace-root' | 'directory'`
- **Default:** `workspace-root`

Whether trust **additionally** widens to an ancestor. The spawn directory itself is
trusted either way — that is not the choice here.

- `workspace-root` writes a **second** entry on `workspace.root`. The harness's base trust
  check walks **up** from the cwd, so every checkout beneath the root is covered —
  including folders the-loop never spawned into (a repo you clone there by hand, a nested
  repo the agent walks into).
- `directory` keeps trust on the exact spawn directory only — least privilege, one entry
  per work item. Use it when the workspace root holds more than the-loop's own checkouts.

::: tip Why the spawn directory is always written
`hasTrustDialogAccepted` has **two** readers in the harness and only one of them walks up.
The other reads the **exact** project key with no walk, and it is the one that decides
whether the dialog appears *anyway* — and whether the repo's own `permissions.allow` /
`additionalDirectories` load at all. Trusting only the root left every checkout of a repo
that ships `.claude/settings.json` grants sitting on the dialog, with its grants dropped
(`Ignoring N permissions.allow entries … this workspace has not been trusted`).
`hasCompletedProjectOnboarding` has no ancestor walk either, or root trust would silence
the dialog and reveal the onboarding screen behind it. See
[decision-052](/decisions/decision-052).
:::

Safety rails on `workspace-root`: a root that does not actually contain the spawn directory
is dropped, and a root broad enough to be meaningless (`/`, or your home directory itself)
degrades to per-directory trust with a warning. With no workspace root configured, the two
scopes behave identically.

### `harnessTrust.acceptBypassPermissions`

- **Type:** `'auto' | 'always' | 'never'`
- **Default:** `auto`

Whether to also record the one-time bypass-permissions disclaimer acceptance
(`skipDangerousModePermissionPrompt`, plus the legacy `bypassPermissionsModeAccepted` for
older builds). Without it, a session configured for bypass mode is prompted, or silently
downgraded to `default`.

- `auto` records it **only** when this harness's launch arguments
  ([`harnesses[].args`](/config/cli/harnesses-options#harnesses-args), or the deprecated
  `harnessArgs` above) already ask for bypass mode (`--dangerously-skip-permissions` or
  `--permission-mode bypassPermissions`) — the-loop never widens permissions you did not
  request.
- `always` records it regardless; `never` never does.

::: warning This one is user-global, and the asymmetry is worth a conscious decision
The trust key is **per directory**, but `skipDangerousModePermissionPrompt` is a
**user-global** setting. Accepting it removes the bypass-mode confirmation from *every*
Claude Code session on that account — interactive ones you start by hand included, not just
the ones the-loop spawns.

That is the only form the harness exposes. If you would rather keep the confirmation on
your own sessions, set `never` and drop `--dangerously-skip-permissions` from the
harness's arguments; a narrower `--permission-mode acceptEdits` needs no acceptance at
all.
:::

### `harnessPlugins.enabled`

- **Type:** `boolean`
- **Default:** `true`
- **Related:** [decision-054](/decisions/decision-054)

Enable the-loop's **own plugin** in the harness before each spawn, so the session actually
has the loop.

Everything a spawned session knows about the loop ships in the plugin: the `the-loop`
skill, the `/the-loop:*` commands, and the SessionStart hook that states the operating
rules. Nothing else in the spawn path installs it — the-loop pre-seeded workspace trust so
the session *starts*, then handed it a work-on prompt for machinery that was not loaded. On
a machine where nobody ran `/plugin marketplace add` by hand, the session worked the ticket
as a plain agent: no phase labels, no spec chain, no gates.

So before each spawn the-loop writes what the harness reads, into the **user settings
file** (`<config dir>/settings.json`, honouring `CLAUDE_CONFIG_DIR`) — exactly what
`/plugin marketplace add` + `/plugin install` write:

```json
{
  "extraKnownMarketplaces": {
    "the-loop": { "source": { "source": "github", "repo": "MadaraUchiha-314/the-loop" } }
  },
  "enabledPlugins": { "the-loop@the-loop": true }
}
```

Same discipline as [`harnessTrust`](#harnesstrustenabled), and the same writer: those two
keys only, merged into what is already there, temp file plus atomic rename, **nothing
written** once both are set, and a file that does not parse as JSON is reported and left
alone. A value that already exists is never changed — your marketplace keeps pointing where
you pointed it, and an entry you deliberately set to `false` stays `false`. Failures are
best-effort: a warning, a `workspace.trust_failed` record, and the spawn still happens.
`cursor-agent` has no plugin-configuration surface, so it is a silent no-op there.

The two pre-spawn steps are **independent**: turning trust off does not turn this off, and
vice versa.

::: warning This one is user-global
`enabledPlugins` in the user settings file is not scoped to the-loop's checkouts. Enabling
the plugin there means its skill, commands and **SessionStart hook** also load in the Claude
Code sessions you start by hand.

That is what installing a plugin means, and it is the only form the harness offers — the
alternative, writing into each cloned checkout, would leave a file the daemon authored
inside a working tree the agent is about to open a PR from. `enabled: false` is the opt-out;
`/plugin` remains yours to manage.
:::

### `harnessPlugins.marketplaceRepo`

- **Type:** `string`
- **Default:** `MadaraUchiha-314/the-loop`

The `owner/repo` the `the-loop` marketplace is registered from. Point it at your fork to run
that fork's plugin — which means running whatever code that repository ships, in every
session on the machine.

Validated as `owner/repo`: anything else (a URL, a path, a value with shell metacharacters)
is refused and nothing is written. It is read only from your own config file, never from an
event payload or a cloned repository, so a work item cannot redirect it. Set it to `""` to
enable the plugin without registering any marketplace — the escape hatch when you register
the marketplace some other way.

## Feedback on the ticket

### `reactions.enabled`

- **Type:** `boolean`
- **Default:** `true`

Emoji reactions on the triggering GitHub entity — the comment that triggered the event, or
the issue/PR itself for presence, label and review events. So a human watching the thread
can see what the-loop did before any reply comment exists.

Every event the-loop **finishes with** is acknowledged, whichever of its two branches it
took (issue-371):

| What happened to the event | Reactions |
|---|---|
| **delivered** to a session, or spawned one | `started` when it is dequeued, then `completed` or `error` from the outcome |
| **consumed** — it *was* a [control command](#controlenabled), and the-loop executed it | `completed` |
| **refused** — the command was not honoured, or the comment carried two conflicting keywords | `error` |
| **suppressed** on purpose — nothing is running for this work item yet, the session is paused, or the commenter is a work-item collaborator (who may be input, never a start) | `started` — seen, and pending: the harness reads the thread when the session runs |
| **refused as out of this instance's scope** | none — another instance may own the work item, and a mark from a non-owner would have two daemons appear to steer it |
| dropped before any decision — a duplicate delivery, no resolvable work item, or the spawn policy released it for retry | none |

A comment refused at **ingress** — the-loop's own comment, or an unauthorized author — is
never reacted to either: the refusal is silent by design.

Best-effort by design: reactions post with the daemon's GitHub token
([`integrations.github.api.tokenEnv`](/config/cli/integrations-options#github-api-tokenenv)),
a reaction failure never affects the dispatch, and a missing token, a non-GitHub
provider or an event with no reactable target is a silent no-op. Shared by the receiver and
the poller, and hot-reloaded with the rest of `routing`.

Reacting is the daemon's one **write** to GitHub, and it is reaction-only — no text. Set
`false` to opt out.

The Slack channel mirrors this on the message a reply arrived on
([`channels.slack.reactions`](/config/cli/channels-options#slack-reactions-enabled),
issue-325): 👀 when an authorized reply is accepted, ✅ / ⚠️ when the pipeline is done
with it — on the operator's own Slack message, with Slack's own palette.

### `reactions.started`

- **Type:** palette name, or `""`
- **Default:** `eyes` (👀)

Reaction added when the event is dequeued for delivery or spawn, and when an event is
suppressed on purpose (nothing is running yet, the session is paused). `""` skips this
state.

### `reactions.completed`

- **Type:** palette name, or `""`
- **Default:** `hooray` (🎉)

Reaction added when the dispatch succeeds, and when a control command the-loop consumed
was executed. `""` skips this state.

### `reactions.error`

- **Type:** palette name, or `""`
- **Default:** `confused` (😕)

Reaction added when the dispatch fails, the worker crashes, or a control command is
refused or unreadable. `""` skips this state.

GitHub's reaction palette is fixed — `+1`, `-1`, `laugh`, `confused`, `heart`, `hooray`,
`rocket`, `eyes`. There is no ✅ and no ⁉️, so the defaults are the closest supported match.

### `announce.enabled`

- **Type:** `boolean`
- **Default:** `true`

When a tmux-mode session is spawned for a work item, comment on it with the tmux session
name and the `tmux attach -t loop-<slug>` command, so the humans reading the ticket can
watch it work without digging through daemon logs.

A **respawn** posts nothing further — it reuses the same session name, so the comment
already there stays correct and a flapping session cannot bury the thread.

Best-effort with the daemon's GitHub token, like reactions: a failure never affects the
dispatch, and a non-GitHub work item or a missing token is a no-op. The body
is built only from registry fields — work-item ref, tmux target, harness — never from event
payloads, and carries no filesystem paths, harness session ids or hostnames.

This posts **text** to GitHub under the daemon's token. Set `false` to opt out.

## Registry and throughput

### `registryDir`

- **Type:** `string`
- **Default:** `<state.root>/local`

Directory of per-session registry JSON files — the machine-**local** half of a work item's
state (a harness conversation id, its `cwd`, its tmux target). Unset resolves under
[`state.root`](/config/cli/#state-root) — with the default root, `.the-loop/local`.

Never track it in git. A copied session record is still counted *live*, so the
duplicate-session guard would refuse the spawn the other machine needs
([decision-046](/decisions/decision-046)). The portable half — what was armed, what has
been seen — lives in `<state.root>/portable/` and does not move with this setting; see
[State on disk](/cli/state).

### `maxConcurrentDispatches`

- **Type:** `integer`
- **Default:** `4`

Cap on harness dispatches running in parallel. Dispatch *within* a session is always
serialized — one event at a time per session, in parallel across sessions.

### `dedupCacheSize`

- **Type:** `integer`
- **Default:** `1024`

Bounded LRU of `X-GitHub-Delivery` ids, giving at-most-once processing across GitHub's
redeliveries.

### `dispatchTimeoutSeconds`

- **Type:** `integer`
- **Default:** `1800`

Timeout for a single harness resume/spawn subprocess.

## Hot reload

While the receiver runs, edits to `routing` and `events` are picked up on the **next
received event** — no restart. The soft policy swaps live: the events filter, the label,
the spawn policy, the harness, per-harness args, prompt templates, the interaction
mode. The dedup cache,
the per-session queues and the registry are preserved.

These still need a restart, because they are infrastructural:
[`host`](/config/cli/webhook-options#host), [`port`](/config/cli/webhook-options#port),
[`path`](/config/cli/webhook-options#path),
[`secretEnv`](/config/cli/webhook-options#secretenv), `maxConcurrentDispatches`,
`dedupCacheSize`, `registryDir`, `webTerminal`.

An invalid edit is logged and the previous config kept.

## Next

- [Polling options](/config/cli/polling-options) — the pull-based ingress that reuses all
  of the above.
- [Concepts](/cli/concepts) — the model these options configure.
