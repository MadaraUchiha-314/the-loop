---
type: design
phase: design
workItem: "issue-560"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Design: a collaborator grant reaches every pull request bound to its work item

> Phase 2 of 3 (bugfix → design → tasks). Derives from [`bugfix.md`](bugfix.md), and is
> reviewed with `testing-plan.md`.

## The short version

One shared check answers "is this actor a collaborator here?" for all three call sites.
It asks the rosters of the refs the event names, as today. For a pull request it also
asks the roster of one more work item: the one that **lists the pull request as a
delivery in its own work-item state**.

That list has a single writer, `the-loop sessions link-pr`, which the-loop runs when it
opens a pull request. The session registry is used only to find which work item to
look at. It is not proof, because a routed CI event on a stranger's pull request can
write a registry binding.

The poller also emits one new event, `poll.comment_dropped`, for each comment it refuses
for its author.

Start with the Technology choices table: the first row is the decision that carries the
security of the change.

```mermaid
flowchart TD
    A["comment by actor X on pull request P"] --> B{"X on the allow-list?"}
    B -->|yes| OK["accepted, as today"]
    B -->|no| C{"X on the roster of P itself?"}
    C -->|yes| IN["accepted as a collaborator:<br/>input only"]
    C -->|no| D["session registry:<br/>which live work item W serves P?"]
    D -->|none| NO["refused, with an event"]
    D -->|W| E{"W's work-item state lists P<br/>as a delivery, linked by the session?"}
    E -->|no| NO
    E -->|yes| F{"X on W's roster?"}
    F -->|yes| IN
    F -->|no| NO
```

## Interfaces

### CLI

No command, flag or output changes.

`the-loop sessions link-pr` gains one consequence. It is now also how an authorized
person extends a work item's grants to a pull request they opened by hand. A pull
request opened with `the-loop pr create --work-item` is linked in the same act, so the
loop's own pull requests need nothing.

### Configuration

No change. No new key, and no existing key changes meaning.

### API and schema

One new event type in the event log, emitted by the poller:

| Field | Value |
|---|---|
| type | `poll.comment_dropped` |
| level | `info` |
| `work_item` | the ref of the issue or pull request the comment is on |
| `comment_id` | the provider's id of the comment |
| `actor` | the comment's author, as the provider names them |
| `reason` | `unauthorized` |
| `provider` | the tracker the comment came from |

The event carries no text from the comment. It is emitted once for each refused comment,
because the poller marks the comment as seen in the same step. It is not emitted for one
of the-loop's own comments.

The event is registered in the event-type catalogue with its description, like every
other `poll.*` type. `routing.dropped` on the webhook path is unchanged.

The control-plane OpenAPI contract does not change.

### Persisted formats

No change. The check reads three records and writes none:

- the collaborator roster in a work item's portable record;
- the session registry's record of which pull requests a live work item serves;
- the `pullRequests` list in a work item's checked-in `work-item-state.json`, and in it
  only rows with `linkedBy: session` that are not the work item itself.

A row with `linkedBy: event` proves nothing. Those rows were written from routing
metadata before issue-370 and may still exist in old state files.

### User-visible behaviour

- A collaborator's comment on a pull request the work item delivers is forwarded, in any
  repository. This holds for a conversation comment, a review body and an inline review
  comment, on poll and on webhook ingress.
- A collaborator's comment on a pull request that only names the work item, by branch,
  body or closing reference, is refused. Today it is forwarded when the pull request is
  in the work item's own repository.
- A comment refused by the poller for its author now shows in `the-loop events` as
  `poll.comment_dropped`.
- Under per-pull-request sessions, the comment is delivered where an authorized user's
  comment on that pull request is delivered. See Open questions, point 1.

## Architecture

The change puts one question in one place. Today three call sites each hand the roster
store the refs the event named. After the change, each hands the same input to one
shared **grant-scope check**, which owns the lookup of the delivering work item. The
call sites keep their own jobs: the poller and the router decide delivery, and the
spawn seam decides that a collaborator may not start a work item.

```mermaid
flowchart LR
    P["poller<br/>(per comment)"] --> G
    R["webhook router<br/>(per event)"] --> G
    S["dispatcher spawn seam"] --> G
    G["grant-scope check"] --> RS[("roster<br/>portable record")]
    G --> REG[("session registry<br/>pointer only")]
    G --> ST[("work-item state<br/>pullRequests: the proof")]
    P --> EV["poll.comment_dropped"]
```

**Why two records for one answer.** Each record answers a different question, and only
one of them is safe to trust for a grant.

- The session registry answers "whose conversation hears this pull request's events?"
  It has two writers. One is the explicit link. The other records a binding whenever an
  event on a pull request routes to a live session, and routing follows the branch name
  and the body. A CI event carries no person, so it passes the actor check. So a
  stranger's pull request with an `issue-<n>` branch gets a registry binding as soon as
  CI runs on it.
- The work-item state answers "which pull requests deliver this work item?" Since
  issue-370 it has one writer, the explicit link, and its rows say so (`linkedBy:
  session`).

So the registry is used as an index: it names the candidate work item W in one cheap
lookup. The state list is the proof. Both must agree before W's roster is asked.

**What the poller's own owner lookup is not used for.** The ticket proposed passing the
poller's resolved owner to the roster check. That owner comes from the registry binding
and from the poll ledger, and the poll ledger is filed under whatever the registry said.
Both inherit the registry's second writer, so that would break criterion 2.2.

**Cost.** An authorized user's event never reaches the new lookup, and neither does an
event that is not on a pull request. The proof reads a local checkout, which is the
costly part, so a stranger's comment cannot trigger it: it is made only for an actor who
is already on the candidate work item's roster.

**The claim-only narrowing (Requirement 2).** For a pull request, the rosters of
event-named refs that are not the pull request itself stop counting unless the state
proof holds for them. In practice the check asks: the pull request's own roster, and the
roster of the proven delivering work item. A ref that only the branch, the body or a
closing reference supplied is not asked. For an issue event nothing changes.

**A collaborator's event is narrowed to what the grant covers (criterion 2.3).** An
accepted event is delivered to every session that one of its refs resolves to, and a
pull request's description can name any work item. So when an ingress accepts an event
because of a grant, it keeps only the refs the grant covers: the proven work item and
the pull request. An authorized user's event keeps all its refs, as today.

**The refusal event.** The poller's refusal branch has two reasons to set a comment
aside: it is the-loop's own, or its author is not allowed. Only the second emits
`poll.comment_dropped`. Emitting is best-effort, like every event: a failure to write
the log line does not change the refusal.

Components per requirement:

| Requirement | Component |
|---|---|
| 1.1–1.4 | grant-scope check, called by the poller and the router |
| 1.5 | poller integration test, cross-repository scenario |
| 2.1–2.4 | grant-scope check: state proof, fail-closed reads; the poller and the router narrow a collaborator's event |
| 3.1, 3.3 | dispatcher spawn seam calls the same check |
| 3.2 | unchanged control path, which re-checks the allow-list; proven by test |
| 3.4 | allow-list asked first, issue events untouched; proven by regression tests |
| 4.1–4.4 | poller refusal branch, event catalogue |

## Technology choices

| Choice | Chosen | Alternatives | Why |
|---|---|---|---|
| What proves a pull request is bound to a work item | The work item's checked-in state: a `pullRequests` row with `linkedBy: session` | (a) the session registry binding alone; (b) the poller's resolved owner, as the ticket proposed; (c) a new provenance flag on the registry binding | (a) and (b) can be created by a CI event on a stranger's pull request, which breaks 2.2. (c) is sound but adds a persisted field, and every pull request linked before the upgrade would lose its grant until it is linked again. The state list already exists, already has one writer, and already covers pull requests in flight |
| How the delivering work item is found | The session registry, as an index, then confirmed against the state | Scan every work item's state for the pull request | The registry lookup is one read for the common case. A wrong or forged registry answer costs nothing, because the state must confirm it |
| Where the check lives | One shared check for the three call sites | Patch each call site | Criterion 3.3 needs one answer. If the router admitted a collaborator that the spawn seam did not recognise, the spawn seam would treat the actor as authorized (abuse case S3) |
| The refusal event | A new type, `poll.comment_dropped` | Reuse `routing.dropped`; reuse `poll.unauthorized` | `routing.dropped` describes a webhook delivery and carries a delivery id the poller does not have at that point. `poll.unauthorized` already means something else: an item whose author may not start it |
| Comments refused before a grant | Not replayed | Re-arm them on a grant | Out of scope in `bugfix.md` |

No new dependency. The claim-only narrowing is a durable authorization decision, so it
is logged under `docs/decisions/` with this work item.

## UI/UX design

N/A. The change has no user-facing surface beyond an event-log line.

## Security design

The trust boundary named in `bugfix.md` is the step from a comment to a session's input.
The binding records are part of it, because they now decide whose roster is asked. Each
mechanism below is a check in code, with the test that proves it.

- **AuthN/AuthZ.** Identity is the login the provider reports on the comment or event,
  as today. Authorization is asked in one place, in a fixed order: the allow-list, the
  roster of the object commented on, then the roster of the proven delivering work item.
  A grant still buys input only. The control path and the human gates keep asking the
  allow-list alone, and this change does not touch them.
- **Input validation and injection surfaces.** The check takes no free text. Its inputs
  are a login and refs, both already parsed and normalised by existing code. The branch
  name, title and body of a pull request no longer reach the roster question at all.
  The new event carries ids and a login, never the comment body, so the event log gains
  no prompt-injection or log-injection surface.
- **Secrets handling.** None involved. No token is read or written.
- **Least privilege.** The check is read-only. It writes no binding, no roster and no
  state. The only new write is one event-log line.
- **Fail-closed behaviour.** Each of these makes the answer "not a collaborator": no
  login; a ref that does not parse; no live work item serving the pull request; a
  registry or state read that fails; a state file that is missing or belongs to another
  checkout; a row that is not `linkedBy: session`; a row that is the work item itself;
  a disabled graph, which leaves no state to read.

**Abuse-case coverage.**

| # | Abuse case | Mechanism | Negative test |
|---|---|---|---|
| S1 | A stranger's pull request names W by branch or body | The state proof: no `linkedBy: session` row, so W's roster is not asked. This holds even after CI has created a registry binding | A claim-only pull request with a registry binding and no state row: the collaborator's comment is refused |
| S2 | A collaborator on W comments on V or on V's pull request, or on W's pull request whose description also names V | Only the proven delivering work item's roster is asked, and an event accepted on a grant is narrowed to the refs that grant covers | Grant on W, comment on a pull request bound to V: refused. Comment on W's pull request that names V: the event names W and the pull request only |
| S3 | A collaborator's comment starts a session for W | The spawn seam asks the same check, so it sees a collaborator and refuses the spawn | Bound pull request, W has no session: no spawn, outcome `collaborator-no-spawn` |
| S4 | A collaborator types a control command on a bound pull request | The control path re-checks the allow-list for a named actor, unchanged | `the-loop start` from a collaborator on a bound pull request: `control.rejected`, not forwarded |
| S5 | An unauthorized act creates a binding the check relies on | The only trusted record is written by the explicit link, never by routing | Route a CI event for a claim-only pull request, then comment as a collaborator: refused |
| S6 | Hostile text reaches the event log | The event has a fixed field set without the body | The emitted event has exactly the documented fields |
| S7 | A flood of refused comments floods the log | One event per comment id, because the comment is marked seen in the same step | Two poll cycles over the same refused comment emit one event |

## Testing strategy

The grant-scope check is unit-tested as a truth table: each row of "Fail-closed
behaviour" and each abuse case is one case, written before the code. The poller, the
router and the spawn seam each get tests that drive a real roster, registry and state
file through the existing test harnesses, because the bug lived in how the parts were
wired, not in any one of them.

Integration scenarios, by Gherkin title:

- `Scenario: a collaborator's comment on a cross-repository pull request is forwarded`
  (1.1, 1.5; fails before the fix)
- `Scenario: a collaborator's review and inline review comment on a bound pull request
  are forwarded` (1.2)
- `Scenario: a collaborator's webhook comment on a bound cross-repository pull request
  is routed` (1.3)
- `Scenario: a revoked collaborator is refused on a bound pull request` (1.4)
- `Scenario: a pull request that only claims a work item does not carry its grant`
  (2.1, 2.2, S1, S5)
- `Scenario: a collaborator's comment reaches only the work item that granted it`
  (2.3, S2)
- `Scenario: a collaborator's comment on a bound pull request never starts a session`
  (3.1, S3)
- `Scenario: a refused comment leaves exactly one event` (4.1–4.3, S7)

No API contract changes, so no contract test is added. The evidence is the red run of
the first scenario before the fix, the green run after, and the full check suite. The
executable detail is in `testing-plan.md`.

## Open questions

Neither blocks the work. Both are stated on the pull request.

1. **A pull request with its own session.** Under `cross-repository` or `always`, a
   delivering pull request can have a conversation of its own, which starts on the first
   event delivered to it. A collaborator's comment is delivered like any other accepted
   event, so it can be that first event. This already happens today for a pull request
   in the work item's own repository under `always`. The design keeps it: the work item
   was started by an authorized user, and the pull request was opened by the loop.
   Criterion 3.1 is about starting the work item, and that stays refused.
2. **A deployment that disables the graph** writes no work-item state, so no pull
   request is proven there and a grant covers the work item only. The graph is on by
   default, and the-loop's process depends on it.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109).
