---
type: design
phase: design
workItem: "github:MadaraUchiha-314/the-loop#579"
status: draft
approvedBy: []
overrides: {}
---

# Design: import-handoff keeps declared skips on a shape finding

> Phase 2 of 3 (bugfix → design → tasks). Derives from
> [`bugfix.md`](bugfix.md).

## The short version

`import-handoff` gets a second outcome for a carried file. Today a file either
verifies or demotes. Now a file that passes the integrity checks and fails the
section check is **verified with a finding**: it is kept, locked when approved in
chat, and the check moves on to the next file. Nothing is un-skipped for it.

The finding travels the way a lock does: the hook returns it, the runtime records
it in the work item's stored handoff, and the hook posts one comment on the work
item. A recorded finding is not posted again.

The integrity path (missing, unreadable, symlinked, wrong `sha256`) is not touched.

Start with **Interfaces → Persisted formats** and **User-visible behaviour**: one
new state key, one new event, one new comment.

## Interfaces

### CLI

No new command or flag. `the-loop graph complete` at `import-handoff` already
prints the hook's messages; a shape finding prints as a warning
(`kept as carried: <reason>`) where `demoted to <node>: <reason>` printed before.

### Configuration

No change.

### API and schema

One new event type, `handoff.shape_findings` (warning level): `work_item`,
`artifacts`. Emitted once per finding newly recorded.

`handoff.demoted` keeps its fields. Its description drops "a failed section
check", and so does `handoff.imported`'s.

The hook's result data gains `handoffFindings`: a list of
`{node, artifact, reason}`, the same shape as `handoffDemoted`.

### Persisted formats

`work-item-state.json` → `handoff.shapeFindings`: a list of
`{node, artifact, reason}`. It sits beside `handoff.lockedSha256`, for the same
reason: the hook reads only the stored handoff, and a re-run must see what the
last run recorded. The key is absent when there is no finding. An older CLI
ignores it.

`handoffDemoted` no longer receives section-check entries. Entries already written
by an older version are left as they are.

### User-visible behaviour

- The walk leaves `import-handoff` for the node the declared skips route to,
  whatever the section check says about an intact file.
- The work item gets **one** comment per import that lists each file and its
  missing sections, says no phase was re-opened, and says the skips stand as
  declared. Text in `cli/the_loop/strings/en.json`.
- If the comment cannot be posted, the hook still passes and records `error`, which
  the runtime already reports as a degradation.
- A carried file that fails an integrity check behaves as today.

## Architecture

```mermaid
flowchart TD
    A[carried artifact, in chain order] --> B{exists, inside spec dir,<br/>readable, sha256 matches?}
    B -- no --> D[demote: un-skip producer .. enter,<br/>stop checking]
    B -- yes --> C{producing node's<br/>section check passes?}
    C -- yes --> V[verified]
    C -- no --> F[verified + finding]
    V --> N[next artifact]
    F --> N
    F --> R[runtime: handoff.shapeFindings,<br/>event handoff.shape_findings]
    F --> P[hook: one comment on the work item,<br/>unless already recorded]
    D --> S[runtime: remove from state.skips,<br/>handoffDemoted — unchanged]
```

Three parts change, and each keeps the job it has:

| Part | Today | After |
|---|---|---|
| The check (hook) | One failure list; any entry demotes | Integrity failure demotes; section failure is a finding on a verified file |
| The record (runtime) | Applies `handoffUnskip`, `handoffSelect`, `handoffDemoted`, locks | Also copies `handoffFindings` into the stored handoff, without duplicates |
| The report (hook) | Warning message in the result | Warning message, plus one best-effort comment |

**Why the hook posts and the runtime records.** This is the split the-loop already
uses: a hook cannot write state, and outbound calls are best-effort hook work whose
failure the runtime reports as a degradation. The phase-selection confirmation is
posted the same way.

**Why the finding is stored in the handoff mapping.** The hook sees the stored
handoff and nothing else of the state. Storing the finding there lets a re-run
recognise it and stay silent, with no new field on the hook context.

**Order with the lock.** The comment is posted only when the hook is about to pass.
A hook that blocks on a failed lock posts nothing and hands over no finding, so the
retry that passes posts once.

**A chain that blocks after the hook.** An operator may attach a hook after
`import-handoff`. By the time that hook blocks, the comment is already posted, so
the runtime records findings on the blocked path as well as on the passing one. A
stored value that is not a list is replaced.

**No change to routing code.** The runtime's skip routing and the handoff landing
rule are untouched. The bug is fixed by the hook no longer asking for an un-skip.

## Technology choices

| Choice | Chosen | Alternatives | Why |
|---|---|---|---|
| Where to stop the un-skip | In the hook: a section failure is not a demotion | In the runtime: refuse to remove a skip whose record says `via: selection` | Every skip in the un-skip range is a selection skip, so the runtime filter would also disable the integrity demotion that Requirement 2 keeps |
| Where the finding is stored | `handoff.shapeFindings` | A top-level `handoffFindings` key | The hook can read the first on a re-run; the second needs a new hook-context field |
| Who posts the comment | The hook, best-effort | The session, told by the hook's message | A comment that depends on an agent reading a message is not guaranteed; the hook is deterministic |
| How a repeat is avoided | The stored finding | A hidden marker searched in the thread | No extra API call, and it works when the thread cannot be listed |

No durable decision record: the change narrows issue-517's demotion rule and the
capability docs carry it.

## UI/UX design

N/A — no user-facing surface beyond one ticket comment.

## Security design

Both trust boundaries named in `bugfix.md` are kept by existing mechanisms, which
this change leaves in place. The integrity trust boundary is the hash, existence,
symlink and containment checks, which run before the section check. The
authorization trust boundary is the rule that only the runtime writes skips, and
only from an authorized reply.

- **AuthN/AuthZ.** Unchanged. A skip exists only when an authorized user's
  `the-loop execute` declared it; the hook still cannot add one, and the runtime
  still only removes.
- **Input validation & injection surfaces.** The carried file's body is the
  untrusted input. Integrity checks run first and are unchanged. The comment and
  the stored reason are built from the artifact's chain name and the section
  check's own messages, which name sections declared in the compiled graph. No
  heading, front-matter value or body text from the carried file is copied.
- **Secrets handling.** None involved.
- **Least privilege.** The hook uses the work item's existing integration to add
  one comment. No new scope.
- **Fail-closed behaviour.** Only one path yields a finding: a file that passed
  every integrity check and whose section check reports nothing but missing or
  empty sections. Every other failure, including an unreadable file, two files in
  one slot or a front-matter mismatch, demotes. Without a compiled graph the hook verifies
  nothing and changes nothing, as today.
- **Abuse-case coverage.**

| Abuse case | Mechanism | Negative test |
|---|---|---|
| 1 — hollow spec to dodge a phase | No skip is created; the warning comment names the file | A hollow intact `design.md` leaves `state.skips` equal to the declared set, and the comment is posted |
| 2 — injected text in the warning | Comment built from chain names and graph sections only | A carried file with hostile headings and front matter; the comment and `shapeFindings` contain none of it |
| 3 — forged finding in state | Findings are a report; routing never reads them | A stored `shapeFindings` entry with an arbitrary node changes no skip and no pointer |
| Tampered file (issue-517 abuse case 4) | Hash check unchanged, runs before the section check | Existing hash-mismatch tests, unchanged, still demote |

## Testing strategy

Unit tests on the hook cover the split: an intact file with a section failure is
verified with a finding and asks for no un-skip and no opt-in selection; each
integrity failure still demotes; a finding followed by a later integrity failure
does both. Walk tests through the runtime cover the reported case end to end and
the lock. The comment is tested against a stub integration: posted once, not
repeated when the finding is already stored, and a failing post recorded as a
degradation while the walk moves on.

Integration scenarios, by `Scenario:` title:

- *a design-settled handoff with an off-template design.md keeps the declared skips*
  (Requirement 1, 4.1 — the regression test)
- *a requirements.md missing Security considerations is kept and reported*
  (rewritten from the demotion scenario)
- *a spec-approved design that misses sections is locked and the gates stay skipped*
- *a shape finding is posted once* (Requirement 3)
- *a carried file whose hash does not match is refused* (unchanged)

The executable detail is in [`testing-plan.md`](testing-plan.md).

## Open questions

None.

## Review comments
