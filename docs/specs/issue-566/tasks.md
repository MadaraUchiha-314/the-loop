---
type: tasks
phase: tasks-breakdown
workItem: issue-566
status: draft
approvedBy: []
overrides: {}
---

# Tasks: save a work item on one machine and resume it on another

> The last spec artifact (requirements → design → testing plan → tasks). A DAG of
> implementation tasks derived from the approved [`design.md`](design.md) and
> [`testing-plan.md`](testing-plan.md). It has no approval gate of its own.

## The short version

Sixteen tasks in four tracks, all in this repository and on this pull request's branch.

- **Lease (1–3):** the ownership comment, the provider calls it needs, and the local
  record with its lock.
- **Guard (4–6):** the check, its wiring into every place that acts on an item, and the
  check at daemon start.
- **Verbs (7–12):** the git part, then `save`, `resume` and `show`, the command group,
  and the existing session verbs.
- **Surfaces and docs (13–16):** the HTTP API, the MCP tools and SDK, the
  documentation, and the repository gate.

The risky tasks are 5 and 9. Task 5 touches the dispatcher's delivery paths, where a
missed path means an instance that should be silent still acts. Task 9 holds the order
that keeps a failed `resume` from leaving sessions at work.

## Task list

Each task starts with its test, which must fail before the code is written.

- [ ] 1. The ownership comment's format
  - Render and parse the comment: the two invisible markers and the visible
    `Field: value` lines, in the GitHub form and the Jira form. A marked comment that
    does not parse is unreadable. Instance names and states are checked against their
    closed forms.
  - _Depends on:_ none
  - _Requirements:_ R4.2, R4.3, R4.6, R4.8
  - _Test:_ T1 — `tests/test_checkpoint_ownership.py` (red→green)
- [ ] 2. Reading and writing the lease on both providers
  - GitHub: comments listed with stable ids, authors and change times, and listed by
    change time. Jira: comment editing, and the same facts per comment.
  - The lease store: find the marked comments, keep only those whose author is
    the-loop's account or an authorized user by provider metadata, take the most
    recently updated one, report a duplicate. Create, and edit in place. A write is
    read, write, read again, and reports a lost write.
  - _Depends on:_ 1
  - _Requirements:_ R4.4, R4.7, R4.8, R4.9, abuse case 1
  - _Test:_ T1 — `tests/test_checkpoint_ownership.py`; T8 —
    `tests/test_checkpoint_security.py` abuse case 1 and the duplicate rule
- [ ] 3. The local ownership record and the per-item lock
  - A new section of the item's machine-local state file: the standing (`owner`,
    `saved`, `stood-down`) and what was last read from the lease. A file without the
    section reads as "owner unknown". Classify it as local in the state module and in
    `docs/cli/state.md`.
  - One lock per work item on the machine, usable by the daemon and by the CLI.
  - _Depends on:_ none
  - _Requirements:_ R5.4, R5.6, R7.6, R7.7
  - _Test:_ T1 — `tests/test_checkpoint_ownership.py`; T12 —
    `tests/test_state_portability.py`
- [ ] 4. The ownership guard
  - One decision for "may this instance act on this item now": the known comment plus
    the comments changed since the last check, or a full read when asked, when the
    known comment is gone, or when the provider cannot list by change time.
  - Outcomes: act; item saved here; owned elsewhere (stand down: set the standing,
    pause the sessions, write nothing to the ticket); ownership unreadable.
  - Event types `checkpoint.stood_down` and the three new dropped-event reasons, with
    their catalogue strings.
  - _Depends on:_ 2, 3
  - _Requirements:_ R5.1–R5.3, R7.3–R7.8, non-functional (observability)
  - _Test:_ T2 — `tests/test_ownership_guard_integration.py`: "the old machine stays up
    and stands down at its next event", "ownership cannot be read, so nothing is
    delivered", "a second ownership comment by an authorized user is seen at the next
    event"
- [ ] 5. Wire the guard into every path that acts on an item
  - Event intake, before the acknowledging reaction. Every paste that is not an event:
    graph assignment, owner notification, watchdog nudge, respawn. Every session start.
    Each holds the item's lock from the check until its act is done.
  - The first session start creates the ownership comment. An item with no comment gets
    one at its first check. A linked pull request and a changed checkout branch update
    the comment's list, only when this instance is the owner.
  - The test asserts the number of provider reads per event.
  - _Depends on:_ 4
  - _Requirements:_ R4.1, R4.5, R5.1–R5.3, R5.7, R7.3, R7.4
  - _Test:_ T2 — `tests/test_ownership_guard_integration.py`: "a saved item drops events
    and survives a daemon restart", "the first session start creates the ownership
    comment and later changes edit it in place"; T10 — `-k "no_comment or old_state"`
- [ ] 6. The check at daemon start
  - Before the service or a standalone daemon accepts an event, a full-read check of
    every work item this instance holds a live session record for.
  - _Depends on:_ 4
  - _Requirements:_ R7.3, R7.4, the review comment on R7
  - _Test:_ T2 — `tests/test_ownership_guard_integration.py`: "take-over, then the old
    machine starts its daemon and stands down"
- [ ] 7. Checkpoint git
  - Ref-name validation, and every name passed after an end-of-options marker. The
    checkpoint commit with its two trailers, recognised by the first trailer alone. The
    fixed list of the-loop's own machine-local files that a commit leaves out. Push
    without force. The comparison after the push. Fetch, fast-forward, and the refusal
    of a checkout with work the remote lacks. A time limit on each command.
  - _Depends on:_ none
  - _Requirements:_ R2.4–R2.7, R2.9, R3.1–R3.6, R6.15, R6.16, abuse cases 4 and 6,
    non-functional (bounded waits)
  - _Test:_ T1 — `tests/test_checkpoint_git.py`; T8 — abuse cases 4 and 6
- [ ] 8. `save`
  - The order of the design: full read and refusals, lock, standing `saved` and pause,
    bounded wait for running turns from the turn events, commit and push per checkout,
    the comparison, the lease write, the per-checkout result. Repeatable. Event type
    `checkpoint.saved`.
  - _Depends on:_ 5, 7
  - _Requirements:_ R2, R3.6, R5.5, non-functional (no daemon commits)
  - _Test:_ T2 — `tests/test_checkpoint_integration.py`: "save is repeated after a
    rejected push", "the harness writes after the turn wait ran out, and save reports
    the checkout"
- [ ] 9. `resume`
  - The decision table. The scope check first. Repository allow-list and branch
    existence. The item's checkout, then the pushed state file: pull requests, and
    harness, model and effort through the existing start validation. One checkout per
    open pull request that has its own session.
  - The held state: running sessions stay paused, new harnesses start with no prompt.
    Then the lease write, then un-pause and paste. On any failure, or a lost write:
    close the sessions this run started, leave the others paused.
  - The resumed message as a prompt file, built only from values of a closed form.
    The no-comment case. Take-over, with its report and `checkpoint.taken_over`.
    Event type `checkpoint.resumed`.
  - _Depends on:_ 5, 7
  - _Requirements:_ R6, R7.1, R7.2, R3.7, abuse cases 2, 3, 5, 7, 8
  - _Test:_ T1 — `tests/test_checkpoint_command.py` (decision table); T2 —
    `tests/test_checkpoint_integration.py`: "save then resume on a machine that has
    never seen the item", "resume on the same machine continues the conversations",
    "resume refuses an item another instance is working", "resume starts one session
    per open pull request that has its own", "resume fails at one checkout and no
    session receives a prompt", "resume refuses a local checkout with work the remote
    lacks", "resume with no ownership comment and no local checkout starts from the
    ticket"; T8 — abuse cases 2, 3, 5, 7, 8 and the lost lease write
- [ ] 10. `show`
  - The same full read and decision as `resume`, with no write: the lease, a duplicate
    if one exists, this instance's sessions and checkouts, and what `resume` would do.
    One JSON document on request.
  - _Depends on:_ 2, 3, 7
  - _Requirements:_ R8, R3.8
  - _Test:_ T2 — `tests/test_checkpoint_integration.py`: "show reports the lease and the
    local state and changes nothing"
- [ ] 11. The `checkpoint` command group
  - The three verbs, `--all` with its two selection rules, the usage errors, per-item
    blocks, exit codes. Every printed text from the strings catalogue. The command's
    reference page and its place in the command index and the sidebar.
  - _Depends on:_ 8, 9, 10
  - _Requirements:_ R1, R2.14, R9.1, non-functional (strings and prompts)
  - _Test:_ T1 — `tests/test_checkpoint_command.py`; T12 — `tests/test_docs_parity.py`,
    `tests/test_strings_catalog.py`
- [ ] 12. The existing session verbs and `sessions list`
  - For a saved or stood-down item, `sessions resume`, `restart`, `start` and `reply`
    refuse and name `checkpoint resume`. `sessions list` shows `saved <time>` or
    `owned by <instance>`. Nothing changes for any other item.
  - _Depends on:_ 3
  - _Requirements:_ R5.4, R5.5, R7.6, non-functional (existing verbs keep their meaning)
  - _Test:_ T2 — `tests/test_checkpoint_integration.py`: "an existing session verb
    refuses a saved item and is unchanged for any other item"
- [ ] 13. The HTTP API and the CLI's routing
  - The three operations written into the authored OpenAPI contract first, then served
    from the router over one facade entry per verb, on a worker and on a manager. The
    CLI verbs run through a running service and in-process without one. The two
    changing operations are audited.
  - _Depends on:_ 11
  - _Requirements:_ R10.1, R10.4–R10.8, abuse case 10
  - _Test:_ T3 — `tests/test_api_contract_parity.py`; T2 —
    `tests/test_checkpoint_api_integration.py`: "save and resume over the HTTP API give
    the result of the CLI verbs", "the CLI verb runs through a running service and
    in-process without one"; T8 — abuse case 10
- [ ] 14. The MCP tools and the SDK
  - `checkpoint_save`, `checkpoint_resume` with no take-over input, and
    `checkpoint_show`, over the same facade entries. The SDK's three operations and
    their documentation.
  - _Depends on:_ 13
  - _Requirements:_ R10.2, R10.3, R10.9, abuse case 9
  - _Test:_ T2 — `tests/test_checkpoint_api_integration.py`: "the MCP tools save, show
    and resume, and refuse a take-over"; T3 — `tests/test_sdk_docs_parity.py`; T8 —
    abuse case 9
- [ ] 15. Documentation and the decision record
  - `docs/cli/state.md` § Carrying state to another machine. The capability documents
    for sessions, instances, the CLI and the control plane. Decision-160, with its
    relation to decision-046 and decision-141 and the accepted risk of two resumes at
    once.
  - _Depends on:_ 11, 13, 14
  - _Requirements:_ R9.2–R9.4
  - _Test:_ T12 — `make check` (the docs and writing parity tests)
- [ ] 16. The repository gate
  - `make check` is green with everything above in place.
  - _Depends on:_ 6, 12, 15
  - _Requirements:_ all
  - _Test:_ T12 — `make check`

## Dependency graph (DAG)

```mermaid
flowchart LR
    T1["1 comment format"] --> T2["2 lease on providers"]
    T2 --> T4["4 guard"]
    T3["3 local record, lock"] --> T4
    T4 --> T5["5 wire the guard"]
    T4 --> T6["6 daemon start"]
    T7["7 checkpoint git"] --> T8["8 save"]
    T5 --> T8
    T5 --> T9["9 resume"]
    T7 --> T9
    T2 --> T10["10 show"]
    T3 --> T10
    T7 --> T10
    T8 --> T11["11 command group"]
    T9 --> T11
    T10 --> T11
    T3 --> T12["12 session verbs"]
    T11 --> T13["13 HTTP API"]
    T13 --> T14["14 MCP and SDK"]
    T11 --> T15["15 docs, decision"]
    T13 --> T15
    T14 --> T15
    T6 --> T16["16 make check"]
    T12 --> T16
    T15 --> T16
```

Tasks 1, 3 and 7 have no dependency and can start together.

## Checkpoints

- After each task: its own test selection, red then green, recorded in the commit that
  carries it.
- After task 6: the whole guard selection, and the existing dispatcher and watchdog
  tests, because task 5 changes their paths.
- After task 12: the whole `checkpoint` selection and the existing session tests.
- After task 14: the contract and SDK parity tests.
- After task 16: the `verification` node runs `testing-plan.md`, including the manual
  move (T11). The self, critic and security reviews follow.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.
