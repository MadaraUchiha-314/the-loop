# Capability: process-graph

> the-loop's PDLC as an executable **graph**: nodes are the steps, hooks are the checks and
> side effects that run at their boundaries, and declared edges route on hook outcomes.
> Prose describes the process; the graph *is* the process.

## What it is

The runtime under `cli/the_loop/graph/` plus the shipped loop definitions
(`cli/the_loop/graph/pdlc-work-item-loop.yaml`, `pdlc-pr-loop.yaml`,
`pdlc-contribution-loop.yaml`, `pdlc-adhoc-loop.yaml` and `pdlc-review-loop.yaml`),
plus any graphs the operator declares of their own (the top-level `graphs`, issue-343),
surfaced as `the-loop check` and `the-loop graph`.
It exists because before it, the PDLC was enforced only by prompts: there was no event
anywhere in the-loop meaning *"this node of the process completed"*, so there was nowhere
to hang a gate, a notification, or an advance (issue-109, [decision-041](../decisions/decision-041.md)).

There are exactly **two** runtime concepts and **one** contract between them.

## Current behaviour

### The graph

- The PDLC SHALL be declared as data — nodes and edges in
  `cli/the_loop/graph/pdlc-work-item-loop.yaml`, versioned and validated against its
  schema — and the runtime SHALL execute that declaration rather than re-deriving the
  process from prose.
- **The runtime publishes the lifecycle** (issue-378,
  [decision-130](../decisions/decision-130.md)). Beside the `graph.started`,
  `graph.advanced`, `graph.completed` and `graph.cleaned` lines it already writes, the
  runtime SHALL publish `phase.started` and `phase.completed` on the channel bus — for
  every graph, shipped or custom, with no `notify` hook — following the `loop:<phase>`
  label: the phase the walk is in is the state file's `phase` (the last node entered
  that declares one), so two nodes under one phase are silent, a node without a phase
  inherits the one before it, and a force (no entry chain, no label) publishes nothing.
  `cleanup` starts its own phase and completes none. A config with no `channels` section
  publishes nothing and the transition is unchanged. See
  [channels](channels.md).
- **The process is two loops** (issue-172, [decision-065](../decisions/decision-065.md)).
  The **outer** `pdlc-work-item-loop` walks a *work item* through the full PDLC, exactly
  as the single graph always did. The **inner** `pdlc-pr-loop` walks one *pull request*
  through the component-scoped subset that delivers it — starting at `implementation`
  (everything earlier is the work item's, decided once at the outer level), through
  verification and the same review chain, to the PR's own human gate (`pr-approval`)
  and a terminal `complete`. Same vocabulary, same hooks, same runtime; a
  `pdlc-project-management-loop` is anticipated by the naming and not yet shipped.
- **The third loop is the contribution loop** (issue-185,
  [decision-070](../decisions/decision-070.md)). `pdlc-contribution-loop` SHALL be
  walked instead of the outer loop when an authorized user arms a work item with the
  `contribute` control keyword — the-loop joining an **existing, in-progress** issue or
  PR as a contributor, with no assumption that any spec-chain artifact exists.
  - The loop SHALL NOT start until an authorized user's comment states a goal and at
    least one success criterion (`Goal:` + a `Success criteria:` bullet list); the
    `goal-definition` node is `required: true`, the parsed goal is frozen into
    `work-item-state.json`'s decisions with provenance and confirmed in a comment, and
    unauthorized or self-authored text SHALL NOT be read at all.
  - Its planning nodes (`context-intake`, `scoped-plan`, `plan-approval`) SHALL author
    **one** artifact — `contribution.md` — in place of the four-file spec chain; its
    `verification` node SHALL block until every success-criterion checkbox is complete
    and `Verification results` is recorded (in `evidence/verification.md` when the plan
    was declared away). Every node but `goal-definition` and `phase-selection` is
    skippable (skip sets `plan` and `review-chain`).
  - A contribution has **no outer loop**, so it SHALL NOT be asked where to put one
    (issue-199). The `phase-selection` checklist SHALL omit the `outer-loop-on-pull-request`
    row for this loop, the token SHALL be ignored if a reply carries it anyway, the
    confirmation SHALL claim no surface, and the frozen record SHALL carry an **empty**
    surface — the fact "never asked", which is not the fact "the default was kept". The
    session's `$graph_context` SHALL likewise place its work on the work item without
    naming an outer loop.
  - Which loop a work item walks SHALL be recorded durably: `GraphState.loop`, written
    once at start from the compiled graph's name, resolved state-first (then the
    portable control record, then the default) by the daemon and every CLI verb. Only
    shipped loop names SHALL be honoured — an invented value in the agent-writable
    state file reads as the default, never as a graph choice.
  - A contribution is a **guest** (PR #187 review; keyed on the loop since issue-352,
    [decision-123](../decisions/decision-123.md)): the-loop installs nothing in the
    repository it was invited into — and since issue-352 the CLI installs nothing in
    *any* repository, adoption having gone with the harness-config reads. WHEN the
    runtime's loop is a guest loop (`config.guestLoop`) THEN the spec tree SHALL be kept
    out of the repository's history structurally (`Runtime.start` writes the spec root
    into the checkout's git exclude file — the contribution PR carries only the
    intervention), and the `publish-artifact` hook SHALL post `contribution.md`'s
    content to the thread at `plan-approval` and `human-approval` — the review surface
    a guest has. In the work item's own loops the hook SHALL skip: the checked-in
    artifact is the surface, and no extra comment is posted.
- **The fourth loop is the ad-hoc loop** (issue-225,
  [decision-083](../decisions/decision-083.md)). `pdlc-adhoc-loop` SHALL be walked
  instead of the outer loop when an authorized user arms a work item with the `do`
  control keyword — a **tactical task that runs no PDLC process at all**. It is the
  answer to "does `contribute` fit an ad-hoc task?": it does not, because
  `pdlc-contribution-loop` is defined by the two `required: true` gates an ad-hoc task
  has no content for — a stated goal with success criteria, and a verification node that
  blocks until each is proved.
  - The loop SHALL declare exactly three walkable nodes — `work` (agent, phase
    `implementation`), `review` (human) and `complete` (phase `complete`) — plus the
    terminal `cleanup` and `escalated` nodes, with edges `work --pass--> review`,
    `review --more-work--> work` and `review --done--> complete`.
  - It SHALL declare **no** `produces` and **no** `validate-artifacts` entry (no spec
    chain, no `contribution.md`, no evidence tree), **no** `goal-definition` and **no**
    `phase-selection` node, and therefore **no** `skipSets` and no `skippable` or
    `required` node. The issue-177/179 invariant — every phase that does not run carries
    a named human's attribution — SHALL hold by construction rather than by gate: nothing
    is skipped because the loop declares nothing to skip, and arming with `the-loop do`
    IS that named, authorized, durably recorded declaration.
  - The `review` node SHALL classify the requester's reply through `classify-adhoc-reply`
    into exactly two outcomes. WHEN an authorized reply declares completion THEN the
    outcome SHALL be `done`; WHEN an authorized reply says anything else THEN it SHALL be
    `more-work` — the inverse of `classify-feedback`'s wait-until-decisive default, which
    is correct for a review gate and wrong for a conversational one. WHILE no authorized,
    non-self-authored reply exists the gate SHALL stay open. The **newest** authorized
    comment SHALL decide, so a done-word in the arming comment ("tell me when you're
    done") cannot end the item before any work has run. The hook SHALL reuse
    `feedback._authorized_comments`, so self-authored text is dropped before
    authorization is considered and an empty `authorizedUsers` reads nothing.
  - "Until the user closes the work item" SHALL need no new machinery: the existing
    close path (a closed issue, or a merged/closed PR) already ends the session
    (issue-94), and this loop inherits it.
  - It SHALL reuse the existing phase vocabulary (`implementation`, `complete`,
    `cleanup`) — the graph's, the only phase list since issue-352.
  - Unlike a contribution, an ad-hoc item is **not a guest**: its spec tree is the work
    item's own. The harness config, where the repository has one, is what supplies the
    agent the test and lint commands the ad-hoc session still runs.
  - Which non-default outer-path loop a recorded name selects SHALL be decided in exactly
    one place, `graph.model.resolve_outer_loop`, which returns `""` for the default, for
    the inner loop (addressed by pull-request number, never by name) and for anything
    invented — the fail-closed rule the state file's agent-writability demands, now
    localized instead of copied per reader.
- **The fifth loop is the review loop** (issue-279,
  [decision-101](../decisions/decision-101.md)). `pdlc-review-loop` SHALL be walked
  instead of the outer loop when an authorized user arms a thread with the `review`
  control keyword — the-loop as the **reviewer** of a change, never its author. Its
  product is judgement posted on the thread, so the session SHALL change no code: it
  commits nothing, pushes nothing and opens no pull request; a finding worth fixing is
  a new work item.
  - Typed on a pull request, the review SHALL bind to the **pull request's own ref** —
    control record, spawn and work-item state alike — even when the PR links work items
    (the router's linked-first ordering is right for delivery and wrong for a review);
    on a plain issue the ordinary target stands.
  - The loop SHALL declare exactly four walkable nodes — `review-brief` (human,
    `required: true`), `review` (agent, phase `needs-review`, stage `critic-review`),
    `follow-up` (human) and `complete` — plus the terminal `cleanup` and `escalated`
    nodes, with edges `review-brief --briefed--> review --pass--> follow-up`,
    `follow-up --more-work--> review` and `follow-up --done--> complete`.
  - **No brief, no review.** The `review-brief` gate SHALL post a fill-in template
    (questions / angles / validations) idempotently — and not at all when the brief
    rode in on the arming comment — then freeze the newest authorized,
    non-self-authored brief into `work-item-state.json`'s decisions with provenance and
    confirm it in a comment. Unauthorized or self-authored text SHALL NOT be read at
    all, and the gate SHALL re-read the whole thread because the arming comment is
    consumed by the control path.
  - Each `review` round SHALL answer every question, examine every angle and run every
    requested validation (or state why one could not run), posted as one self-marked
    comment. The `follow-up` gate SHALL reuse `classify-adhoc-reply` (decision-101):
    an authorized reply that declares completion is `done`, anything else is another
    round, silence keeps the gate open.
  - **A work item is reviewable too** (R8, PR #280): armed on a work item, the loop
    runs one review conversation across every pull request delivering it. The template
    SHALL additionally ask which pull requests the review spans, pre-filled with the
    ones the-loop **recorded** — `work-item-state.json`'s `pullRequests[]` first, then
    its own `pr-loops/` state, best-effort — and stated entries SHALL be normalized to
    composed refs, unparseable bullets dropped, the scope frozen with the brief. It
    Where the work item **is** a pull request — `the-loop review` and
    `the-loop contribute` are armed on one — that pull request SHALL itself be
    recorded in `pullRequests[]` at arming, marked `self: true` and carrying no
    `stateDir` (issue-370, R7): the entity the-loop manages is a work item
    whatever represents it, so one list answers "which pull requests does this
    work item involve?" for an issue and a pull request alike. Whether the work
    item is a pull request SHALL be read from the arming event, never from the
    selected loop and never by asking the provider.
    The pre-fill
    SHALL ask GitHub nothing: the `linked-pulls` integration op was retired by
    issue-370, because a pull request is in scope when the-loop opened it and said so,
    and the provider's answer could neither see a spec pull request (which closes
    nothing) nor exclude a stranger's. A brief with no pull requests reviews
    the work item itself; a pull-request list alone is not a brief.
  - It SHALL declare **no** `produces`, **no** `validate-artifacts`, **no**
    `phase-selection` and **no** skip vocabulary — arming with `the-loop review` IS
    the named, authorized, durably recorded declaration (the issue-177/179 invariant,
    held as the ad-hoc loop holds it) — and SHALL reuse the existing phase vocabulary
    (`needs-review`, `complete`, `cleanup`).
  - A review is a **guest** (`GUEST_LOOPS`, generalizing the contribution carve-out):
    its spec tree (the work-item-state cache) SHALL stay out of git via the `guestLoop`
    seam, and it installs nothing in the repository it reviews.
- **Every work-item-level loop ends at a `cleanup` node** (issue-186). `pdlc-work-item-loop`,
  `pdlc-contribution-loop`, `pdlc-adhoc-loop` and `pdlc-review-loop` SHALL each declare a
  terminal `cleanup`
  node — phase
  `cleanup`, `actor: code`, entry chain `set-phase-label` + `log-entry` — that the-loop
  enters just **before** it releases the work item's local resources (its tmux sessions,
  its workspace checkout, its machine-local session record), so the teardown is a
  transition with a timestamp and a `loop:cleanup` label rather than a silent side
  effect. `pdlc-pr-loop` SHALL declare none: a pull request owns no checkout of its own.
  - It SHALL have **no inbound edge**, like `escalated`: it is not a node a work item
    walks into by satisfying a gate, so `complete` stays terminal (which
    `await-inner-loops` and the PR-merge path both read). Entering it from mid-walk — a
    work item closed unfinished — is legitimate and honest: the earlier nodes keep
    whatever they evaluated to, and `check --recompute` still reports every gate that
    never ran.
  - The move SHALL NOT be a `force`: no gate is bypassed and no verdict is claimed, so
    nothing is recorded as forced and no override announcement is posted. It is
    idempotent, and a no-op for a work item that never entered the graph.
  - It is the **one** graph action exempt from the start requirement, because a cleanup
    disarms the work item by the very command that asks for it — every other gate
    (the checkout-ownership proof, spec-directory containment) still applies.
  - The loops SHALL meet at exactly **one seam**: the outer `implementation` node's
    `await-inner-loops` exit hook. WHEN inner loops have been started under
    `docs/specs/<id>/pr-loops/` THEN the work item SHALL `wait` at `implementation`,
    naming the pending PRs, until every one of them reaches its `complete` node — "wait
    for tasks to be complete (inner loop start and finish)" — after which verification
    runs across all the PRs. WHEN none was ever started THEN the gate SHALL pass
    vacuously: a single-session work item behaves exactly as before issue-172.
  - Each inner loop's state SHALL live at
    `docs/specs/<id>/pr-loops/pr-<number>/work-item-state.json` — beside the outer
    `work-item-state.json`, checked in, a cache and never an authority. Artifacts SHALL
    resolve against the work item's **one** spec chain: a PR does not get a spec chain
    of its own. An unreadable inner state SHALL hold the outer gate (naming the PR),
    never release it.
- **The loops run in named places when the work spans repositories** (issue-183,
  [decision-069](../decisions/decision-069.md)). The **origin** repository is the one the
  ticket was created in — the work item's ref as the daemon knows it, or the checkout's
  `origin` remote in-session (issue-352; until then `ticketing.github`).
  - The outer loop SHALL walk in the origin repository, and the work item's one spec chain
    SHALL live there. WHEN a work item needs contributions in *n* repositories THEN *n*
    pull requests SHALL be raised — one per repository, each walking its own
    `pdlc-pr-loop` — and no implementation pull request SHALL be raised in the origin
    repository unless it is itself one of the *n*.
  - WHEN a pull request is in a repository other than the origin THEN its inner-loop state
    SHALL live at `docs/specs/<id>/pr-loops/<owner>__<repo>/pr-<n>/`, **in the origin
    repository's checkout**; WHILE it is in the origin repository the shipped
    `pr-loops/pr-<n>/` path SHALL be kept, so no work item in flight needs migrating.
  - IF a repository value reaching that layer is not `<owner>/<repo>` with each segment
    matching `[A-Za-z0-9._-]+` (never `.` or `..`) THEN the-loop SHALL raise rather than
    resolve a path from it — the value becomes a directory name and arrives from a payload
    or an operator's `--pr-repo`.
  - **One repository name, one folder** (issue-576,
    [decision-166](../decisions/decision-166.md)). WHEN a repository on this deployment's
    GitHub host is named with the host (`ghe.example.com/acme/api`) or without it
    (`acme/api`) THEN every part that reads or writes under `pr-loops/` SHALL resolve
    both spellings to the same folder: the graph verbs' `--pr-repo`, `graph repos`, the
    daemon, `pr-spec-current`, `await-inner-loops` and the work-item review's scope. The
    short `<owner>/<repo>` is the spelling written to disk, on every host. WHEN the name
    is the origin repository's THEN it SHALL mean the origin's `pr-loops/pr-<n>/`, as if
    `--pr-repo` were left out. IF the name carries a host that is not this deployment's
    THEN the-loop SHALL refuse it, naming the value, and SHALL NOT read it as the same
    repository here. On an enterprise deployment github.com is such a host: a pull
    request ref that names no host is on github.com, and the daemon SHALL refuse it too.
  - **State an earlier version wrote is read where it is** (issue-576). A pull request's
    state MAY be in one of these folders, searched in this order: `pr-<n>/` (origin
    only), `<owner>__<repo>/pr-<n>/`, and on an enterprise host
    `<host>__<owner>__<repo>/pr-<n>/`. The first that holds a state file SHALL be used;
    with none, the first is where new state goes. A PR-spec record and a declared skip
    SHALL be looked for in all of them. Nothing is moved or deleted. WHEN more than one
    of them holds state for the same pull request THEN `await-inner-loops` SHALL count
    one inner loop, SHALL hold until every one of those state files is finished, and
    SHALL name each folder. To release the gate, remove the stray folder.
  - WHEN a pull request carries a closing reference qualified with another repository
    (`Closes <owner>/<repo>#<n>`, its URL form, or a `closingIssuesReferences` entry naming
    its repository) THEN routing SHALL map the event to the work item in **that**
    repository. This widens which work item an arrived event names — never which events
    arrive, nor which work items are armed.
  - WHEN `work-item-state.json` declares `repos: [<owner>/<repo>, …]` — written by
    `the-loop graph repos`, the AGENT's verb, once `design.md` and `tasks.md` say what
    the change spans — THEN
    `await-inner-loops` SHALL hold `implementation` until each declared repository has at
    least one inner loop **and** every started loop has reached `complete`; a declared
    repository with no loop SHALL be named in the wait. IF a declared entry is not a usable
    repository name THEN the gate SHALL **block** — waiting on it would wait forever. IF no
    repositories are declared THEN the gate SHALL behave exactly as it did before
    issue-183.
  - WHEN a work item is **multi-PR** — two or more delivering pull requests recorded, or
    any pull request or declared repository outside the origin — THEN each delivery PR
    SHALL carry a **PR spec** (issue-543, [decision-153](../decisions/decision-153.md)):
    four files at `docs/specs/<id>/pr-<n>/` in its branch (`<owner>__<repo>__<id>` of the
    origin when the PR is elsewhere), derived from the approved chain and citing it.
    `the-loop graph pr-spec` verifies them once (online: the PR checkout, both
    repositories' visibility, any comment URL) and writes `pr-spec.json` beside the PR's
    inner-loop state. The inner loop SHALL start at `pr-spec`, its one skippable node;
    the offline `pr-spec-current` hook SHALL gate leaving `pr-spec`, leaving
    `reviewer-briefing`, and leaving the outer `implementation`. It re-derives
    applicability and recomputes the chain digest (front matter stripped) on every
    evaluation, never trusting the record's own claims. A `spec-only` record older than
    the PR's inner `implementation` run SHALL block. A single-PR work item SHALL pass
    vacuously.
  - Which **model** a work item's sessions run on, and at what **effort**, SHALL be
    declared per work item at `phase-selection` too (issue-358,
    [decision-124](../decisions/decision-124.md)) — two independent row groups
    (`model-<name>`, `effort-<level>`) answered by the same authorized reply, resolved
    **per section** so an ambiguous model cannot discard a valid effort. A section SHALL
    be rendered only with something to offer, and SHALL omit any choice this work item's
    harness is known to refuse, so a human cannot pick one that would leave a session
    dead. Exactly one ticked row is a choice; none, several, an unknown token and an
    unreadable checklist all mean **no choice** — which is a different recorded fact from
    "the default", and is what lets a later change to the operator's configuration apply
    to the item. The checklist renders the default row of each section **ticked**
    when it is on offer (issue-510): the default harness, that harness's
    `defaultModel`, and `medium` effort — so an untouched reply records them as chosen.
    Both are written to the frozen record beside `surface` and
    `sessionPerPr`, and the confirmation names each outcome in both directions.
  - Which **harness** a work item's sessions run on SHALL be declared at
    `phase-selection` as a third row group, `harness-<name>`, rendered first and only
    when **two or more** declared harnesses can host a work item's session (issue-440).
    It is resolved first, by the same one-tick rule; the model and effort rows are then
    offered across every offered harness and kept only if the resolved harness can run
    them — a tick that cannot is dropped and named in the confirmation. `harness` is
    frozen beside `model` and `effort`, and the default harness the checklist names is
    the one the daemon spawns on (`modelchoice.default_harness`).
  - WHEN a work item is armed and its pointer parks on a **human gate that is the graph's
    own start node** THEN the graph SHALL be entered and **no session SHALL be spawned**
    (issue-358, R8). The node's work is the daemon's: `phase-selection` posts its
    checklist through the CLI's github integration, and the arming event is handed to that
    first gate exactly as issue-199 established — only earlier. The session is spawned
    when an authorized reply unparks the pointer, so it carries the model that gate froze.
    Deferral SHALL apply only while the pointer has never left the start node and that
    node waits on a human; a pointer that has moved, an agent node, and every existing
    graph-link skip path SHALL spawn as before.
  - Where the **outer** loop's artifacts are iterated with humans SHALL be declared **per
    work item** at `phase-selection`, by the same authorized reply that freezes the phase
    selection: one extra checklist row (`outer-loop-on-pull-request`) whose resolved value
    is written to `work-item-state.json` and to the portable record. The row SHALL be
    rendered **ticked** (issue-510): left alone, the surface is a pull request. IF it is
    unticked, absent or unreadable THEN the surface SHALL be the **work item itself** —
    the direction that opens nothing. It SHALL NOT be a key in the harness config or the CLI config: one repository has
    both a one-repo bugfix and a three-repo migration (owner's call, PR #184). The
    artifacts SHALL be committed files linked from the ticket in either case, and the
    **inner** loop SHALL have no such choice: a pull request's loop is iterated on that
    pull request. WHEN a session enters a node THEN its assignment SHALL name the surface
    it is working on, and a cross-repo claim command SHALL carry `--pr-repo`.
  - The same reply SHALL resolve one more non-phase row, `claude-artifact` (issue-471),
    offered wherever the surface row is and rendered ticked (issue-510); absent or
    unreadable reads as unticked. Ticked, it SHALL freeze
    `claudeArtifact: true` only when the work item's resolved harness is `claude` or
    unknown; on a known other harness it SHALL freeze `false` and the confirmation SHALL
    name that harness. The value SHALL be read back only as the boolean `true`, and the
    outer loop's graph-context block SHALL then carry one fixed line telling the session
    to publish the spec chain as one Claude artifact. It SHALL NOT route the pointer,
    declare a skip or answer a gate.
  - The same reply SHALL resolve a second row of that section, `claude-doc`
    (issue-536), rendered ticked while `claude-artifact` is rendered unticked — unless
    the handoff record names a spec-chain artifact, which swaps the two. At most one may
    apply: both ticked SHALL resolve to the row rendered ticked (the default) before the
    harness rule, and the confirmation SHALL name it.
    Ticked alone, it SHALL freeze `claudeDoc: true` under the same harness rule. The
    value SHALL be written only when `true`, read back only as the boolean `true` and
    never beside `claudeArtifact: true`, and the outer loop's graph-context block SHALL
    then carry one fixed line telling the session to publish the spec chain as one
    Claude doc. It SHALL NOT route the pointer, declare a skip or answer a gate.
  - The same reply SHALL resolve one more non-phase row, `quiz` (issue-488, renamed
    from `explainer` by issue-557), rendered **ticked** wherever the graph defines the
    `quiz` skip set (only `pdlc-work-item-loop`). A row present and unticked SHALL
    declare `spec-quiz-write`, `spec-quiz`, `code-quiz-write` and `code-quiz` skipped,
    each with `token: quiz` and the replier's name; absent or unreadable SHALL mean on.
    The four nodes SHALL NOT appear as phase rows. A reply that names the row
    `explainer` SHALL be read as `quiz`, the current name deciding when both appear. The
    `explainer-slides` and `explainer-flashcards` rows of issue-544 are gone: a reply
    that carries one SHALL be read as a setting and ignored, and no selection SHALL
    freeze `explainerExperiments`.
- The quiz nodes (issue-488, issue-557): `spec-quiz-write` and `code-quiz-write` SHALL
  each leave a record (`evidence/spec-quiz.md`, `evidence/code-quiz.md`) and SHALL block
  until it names a committed `Location` and the quiz page is in the spec folder
  (`quiz-published`), unless the record's `Depth` is `micro`. `spec-quiz-write`'s exit
  (`quiz-postdates-spec`) SHALL block while the spec has an uncommitted change or a
  commit the record's commit does not descend from. `code-quiz-write`'s exit SHALL block
  when its record says Part 1 was `carried over` and the spec is newer than the spec
  quiz's record.
- A quiz with no questions (issue-557): WHEN a quiz's record says `micro` THEN the node
  before its gate — `spec-quiz-write`, or `reviewer-briefing` for the code quiz — SHALL
  leave on the outcome `micro` (`quiz-micro-bypass`), which routes to `tasks-breakdown`
  or `human-approval`. No quiz comment SHALL be posted, and `the-loop check` SHALL show
  the gate as satisfied with the note *no quiz (micro)*. An absent record SHALL change
  nothing. A gate that is entered anyway, because the node before it was declared
  skipped, SHALL post a box that says there is no quiz and SHALL wait for it.
- The code walkthrough node (issue-568, [code walkthrough](code-walkthrough.md)):
  `code-walkthrough` SHALL be an agent node between `capability-docs` and
  `reviewer-briefing` in the outer loop, and between `security-review` and
  `reviewer-briefing` in each pull request's loop. It is skippable, and a row at
  `phase-selection`, ticked by default. Its exit SHALL run `walkthrough-current`, which
  passes only when the committed page describes the code of the pull request as it
  stands ([decision-162](../decisions/decision-162.md)). The same hook SHALL run on the
  exit of `reviewer-briefing` and of `human-approval`, after `classify-feedback`, so an
  approval is not taken over a stale page. It SHALL pass when the node was declared
  skipped for the work item.
- A work item whose selection was frozen before the node existed SHALL skip it with
  the provenance `not-offered`. In a pull request's loop the node SHALL follow the work
  item: skipped there with the provenance `outer-loop` when the outer loop does not
  walk it. A pull request's loop has no `phase-selection` of its own.
- The quiz gates (issue-488, decision-143): WHEN `spec-quiz` or `code-quiz` is entered
  THEN `post-quiz-attestation` SHALL post one marked comment — on the ticket, or on
  every open delivering pull request (the ticket when there is none) — carrying the
  node, its round and, for the spec quiz, a digest of the spec files. The comment SHALL
  give the quiz's artifact URL when the record has one and two commands that open the
  committed page in a local browser, and SHALL NOT mention an explainer; a record that
  names no way to open the quiz SHALL block. On GitHub the comment holds one checkbox;
  on Jira, which cannot say who edited a comment, it asks for the line as a reply
  instead. The exit hook `quiz-attested` SHALL count a quiz comment only when an
  authorized login wrote it (the-loop posts as the operator) or, on Jira, the service
  account did; it SHALL pass only when the latest edit of that comment, as GitHub's
  GraphQL edit history reports it, was made by an authorized user — and every earlier
  edit too, since the history never says what an edit changed — or an authorized
  comment carries the ticked line itself. An unknown editor, a failed query or a forged
  comment SHALL keep it waiting, with a refused tick emitted as `graph.quiz_refused`; a
  changed spec SHALL route `spec-quiz` back to `spec-quiz-write` on `stale`; a comment
  that never landed SHALL be posted again by the exit hook. The poller and an
  `issue_comment.edited` webhook SHALL ring a waiting gate with a `quiz_attestation`
  doorbell that renders no prompt and never spawns, deduplicated per tick (an untick
  and re-tick rings again; an unchanged tick does not).
- The quiz banner (issue-557, decision-158): WHEN `code-quiz` posts its comment on a
  delivering pull request THEN the-loop SHALL put a banner in that pull request's
  description, between `<!-- the-loop:quiz-banner -->` and
  `<!-- /the-loop:quiz-banner -->`: the instruction to take the code quiz, the ways to
  open it, and a table of who has taken it. The rows SHALL be the author (whoever's
  tick passed the gate, else the pull request's author), every person whose review is
  requested or who has reviewed, and everyone else who replied, one row per person, at
  most 20 of the last kind. The table SHALL be rebuilt from recorded state and the pull
  request's reviewers on every trigger and written only when it differs. Exactly one
  marker pair SHALL be replaced in place; with no marker the banner SHALL be inserted
  after *The short version*, or at the top; a lone marker, more than one pair, or a
  refused write SHALL leave the description alone and keep the table in one comment
  the-loop created and edits by its stored id. A new quiz round SHALL empty the table.
  No failure here SHALL change a gate's result.
- Renamed names (issue-557): the graph file MAY declare `renamed`, old name to new, for
  node ids and skip sets. State SHALL be translated when it is read — the current node,
  the node history, the frozen selection and the skip records — so a work item parked
  at `spec-explainer` continues at `spec-quiz-write`. A skip token and a completion
  claim under an old name SHALL be read as the new one. A human quiz gate SHALL read
  the pre-rename record (`evidence/spec-explainer.md`, `evidence/explainer.md`) when it
  is the only one, and a tick on a quiz comment that carries the pre-rename sentence
  SHALL still count. Finished work items' files SHALL NOT be rewritten.
- WHEN a work item's frozen selection does not list a skippable node of the live graph
  THEN the runtime SHALL skip it as `not-offered` (issue-488): nobody chose it and nobody
  declined it, so an in-flight item never waits at a gate it was never offered.
  - The daemon SHALL drive each inner loop from its PR's **own session** (the
    `pullRequests[]` endpoint, `routing.tmux.sessionPerPr`): the endpoint's spawn enters
    the loop at `implementation`, its events advance it, and the work item's outer loop
    is NEVER advanced by a PR's events — the outer loop hears about inner ones only
    through the state files `await-inner-loops` reads. Which pull requests have a session to
    drive an inner loop from is the work item's own frozen `sessionPerPr` (issue-260),
    falling back to `routing.tmux.sessionPerPr` (issue-258): under
    `cross-repository` it is a pull request in **another** repository, so an inner loop is
    what a cross-repository contribution walks and a pull request in the work item's own
    repository has no second session — the work item walks its outer loop alone, the "one
    agent, one session" shape `await-inner-loops` already passes vacuously. `always`
    extends inner loops to same-repository pull requests that get a checkout of their own,
    and `never` collapses every one of them onto the outer loop. WHEN the PR **merges** THEN its
    loop SHALL be driven to `complete` as a **forced** transition (reason recorded; a
    force moves the pointer, never forges a verdict), because a merge is the PR's
    approval delivered as a state change. A PR closed WITHOUT merging SHALL keep its
    pointer where it was: abandoned is not finished, and the outer gate holding is the
    process noticing.
  - **The work item's session is told, and the waiting gate is re-run** (issue-538). WHEN
    one of a work item's pull-request endpoints is spawned, declined, fails to spawn, is
    respawned or fails to respawn, merges, closes unmerged, reaches `complete` at its
    review, or escalates THEN the daemon SHALL paste one fixed-shape notice into the work
    item's own live session (`session.pr_notice_delivered|skipped|failed`). The notice is
    rendered by `the_loop.prnotice` from parsed refs, a fixed reason table and filtered
    node ids, never from payload text. It moves no pointer. WHEN an inner loop finishes (a
    merge, or its `pr-approval` gate approving) AND the outer pointer is parked on a node
    whose exit chain contains `await-inner-loops` THEN the daemon SHALL re-run that node's
    own exit chain (`graph.outer_reevaluated`), so a passing gate advances the work item
    and delivers its next assignment without a claim or a further event. A pull request's
    events still never advance the outer loop: what moves the pointer is the outer node's
    own chain, as before.
  - Every graph verb SHALL address either loop: `the-loop graph
    status|advance|complete|force|show --pr <n>` (and `pr` on the corresponding API
    bodies) selects the PR's inner loop; omitted, the work item's outer loop — the whole
    pre-issue-172 surface, unchanged. `--pr-repo <owner>/<repo>` (and `prRepo` on the API)
    qualifies `--pr` for a pull request outside the origin repository (issue-183); without
    `--pr` it SHALL be refused, because a repository does not identify a loop.
    WHEN `graph complete --pr <n>` names a pull request whose loop has no state THEN it
    SHALL be refused naming `graph advance`, which starts the loop, and SHALL write
    nothing, the lock file included (issue-576).
  - **The graph assigns, not just judges** (decision-065 D8). WHEN either loop enters a
    non-terminal agent node on the daemon path THEN the `deliver-assignment` entry hook
    SHALL push that node's assignment — where the item stands, what to produce, the
    exact claim command (`the-loop graph complete <id> [--pr <n>]`) — into the loop's
    bound session (`graph.assignment_delivered`), so the session is told its work
    rather than inferring it from the next GitHub event. The text is composed only from
    the-loop's own vocabulary — no payload reaches it. WHEN there is no delivery
    channel — a session's own `graph complete`, `the-loop check`, any CLI invocation —
    THEN the hook SHALL skip: the claim's JSON envelope already carries the same facts.
    A failed push SHALL be recorded (`graph.assignment_failed`) and SHALL never gate
    the node.
- The shipped graphs SHALL be **internal to the-loop**: they ship as package data inside
  the CLI — the thing that executes them, and where every hook they name is registered —
  and a consuming repository does not define or override them. A repo-local
  `.the-loop/graph.yaml` SHALL be ignored with a warning (R1.5). User-authored graphs
  arrived as the deliberate feature this held the door for: the **operator's** own,
  declared in the CLI config (issue-343, § Graphs of the operator's own).
- A **node** SHALL be one step of the process, with an ordered `entry` hook chain and an
  ordered `exit` hook chain. A node is **complete** when its exit chain all passes,
  **waiting** when a hook returns `wait`, and **blocked** when a hook returns `block`.
  No prose is parsed to decide this.
- A node MAY be declared `optional` (skipped when its artifact is absent — brainstorming)
  or `required` (never skippable, even by an optional-looking gate). Since issue-179 the
  outer loop declares `required` on exactly one node: `phase-selection`.
- A node MAY carry a one-line `description`, rendered beside its row on the
  phase-selection checklist. It is shipped-graph text — a repository cannot supply it —
  and it exists so a phase a reader has to guess at is not a phase they decline by default.

### Declared skips (issue-177, widened by issue-179)

The author of a work item — never the harness — decides which phases it walks
([decision-067](../decisions/decision-067.md)):

- A node MAY be declared `skippable: true` — the **fixed vocabulary** of what a human may
  skip. `required` and `skippable` on one node SHALL fail at compile time, as SHALL a
  skippable node without its own `on: skipped` edge: routing around a node is authored,
  never inferred.
- **In the outer loop that vocabulary is every node it walks** (issue-179,
  [decision-068](../decisions/decision-068.md)) — the spec chain, `test-planning`,
  `implementation`, `verification`, the review chain, `security-review` and
  `human-approval` — **except `phase-selection` and the terminals**. `phase-selection`
  SHALL remain `required: true` and unskippable: the loop can never walk past the act of
  choosing, which is what makes every omission attributable to a named human decided
  before any work starts. The floor is that one invariant, not a set of phases. The inner
  `pdlc-pr-loop` declares no skippable node and keeps `security-review` `required: true`.
- The graph MAY ship named `skipSets` (the outer loop ships `spec-chain` and
  `review-chain`); a member that is not a declared skippable node SHALL fail at compile
  time — a set cannot widen the vocabulary.
- **Only a human declares, at the loop's own first phase.** The outer loop SHALL start
  at `phase-selection`, a **human** node: its entry posts a checklist of the selectable
  phases on the ticket (idempotent — a second entry finds its own marker and does not
  re-post), and its exit SHALL wait until an **authorized** user (`authorizedUsers`, the
  boundary every other human gate uses) says the execute keyword
  (`routing.control.keywords.execute`, default `the-loop execute`). The reply is read
  with the dispatcher's own control grammar (issue-498): it SHALL open with the keyword,
  and a reply that opens lines with a different command too, or only mentions the
  keyword in prose, SHALL NOT release the gate.
  - The selection is **ticked in place** on the-loop's own comment; the authorized
    execute comment is what makes that tick state theirs. A checklist inside the execute
    comment itself (below the keyword) SHALL win over the boxes. A selection with nothing unticked SHALL run
    the full process.
  - Unticked skippable phases become declared skips; a phase the reply never mentions is
    kept; an unticked **protected** phase SHALL be refused and named in the confirmation.
  - `execute` is a `routing.control` command like `start`, and carries the same
    named-actor authorization — but it touches no session, and the comment carrying it is
    still delivered, because the gate is what reads the selection.
  - **How many tmux+claude sessions this work item's pull requests get SHALL be chosen
    here too** (issue-260), on the same checklist and by the same signed reply: three rows
    — `pr-sessions-never`, `pr-sessions-cross-repository`, `pr-sessions-always` — with the
    deployment's `routing.tmux.sessionPerPr` rendered **pre-ticked**. Exactly one ticked
    row SHALL be the choice; none ticked, several ticked, an unreadable checklist and a
    token outside those three SHALL all resolve to that configured default. The resolved
    mode SHALL be written to `work-item-state.json` and to the portable record
    (`graph.sessionPerPr`), named in the confirmation, and read by the daemon **per work
    item** in preference to the config key — which is therefore a default and not a
    verdict, for the same reason the surface is not a config key at all. The rows SHALL be
    offered by every loop that reaches this gate, the contribution loop included: unlike
    the surface, the question has a true answer there. A row SHALL never be read as a
    phase, whichever way it is ticked.
- **The selection freezes the graph.** WHEN the gate is answered THEN the resolved graph —
  every node with whether it is walked, and whether it was selectable — SHALL be recorded
  in `work-item-state.json`, so what the loop will walk is a recorded fact rather than a
  comment anyone can keep editing. Since issue-368 that file is the **only** copy: the
  answers that used to be published to the portable record as well — `sessionPerPr`,
  `model` and `effort` — are fields of the state file beside `surface`, `skips` and
  `optIns`, and the daemon reads them from the checkout the work item's session record
  names. A work item frozen **before** that change has none of the keys and a `graph`
  section in its portable record; the daemon SHALL read that copy and SHALL NOT rewrite
  it, so an item in flight keeps its routing across the upgrade
  ([decision-128](../decisions/decision-128.md)).
- An operator MAY declare the same from a shell via `the-loop graph skip <id> --node
  <token> --reason <why>` — `force`'s sibling: reason required, audit comment posted,
  recorded as `graph.skips_declared` — and a token naming a node the pointer has already
  reached SHALL be refused: a skip is a plan, not an amnesty.
- A declaration SHALL never apply to a node already entered, whichever channel it came
  from, and SHALL be filtered through the compiled graph's `skippable` vocabulary on
  every read — so no hook can declare a skip the graph does not permit.
- **A skip routes and records; it never forges.** WHEN the pointer would enter a
  declared-skipped node THEN it SHALL take that node's `skipped` edge, run **none** of
  its hooks (no phase label, no assignment), record outcome `skipped`
  (`graph.node_skipped`), and land on the first non-skipped node. `the-loop check` —
  `--recompute` included — SHALL report the node as *skipped by declaration* with its
  provenance, never as `pass`. A declaration on a non-skippable node (a hand-edited
  state file) SHALL be inert everywhere and surfaced on the node it tried to touch.
- WHEN a later gate reads an artifact whose authoring node was declared-skipped and the
  artifact is **absent** THEN that slot SHALL be treated as a planned absence
  (`implementation`'s `tasks.md` re-gate after `tasks-breakdown` was skipped); an
  artifact that **exists** SHALL be gated normally regardless of declarations.
- **A gate over an optional artifact SHALL NOT hold a work item that never wrote it**
  (issue-494). `validate-artifacts` MAY declare `absentOutcome: <outcome>`: on an
  `optional` node that produced nothing, its skip then carries that outcome, so the node
  routes on a separate edge. `classify-feedback` MAY declare `whenPresent: <artifact>`,
  and SHALL then skip while that artifact is absent or its authoring node was declared
  skipped (a stray copy on disk does not reopen a gate the walk routes past), so
  `check --recompute` (which scores
  every node rather than walking edges) does not report the gate unmet. Both SHALL fail
  closed once the gate has been entered — `HookContext.visited`, the nodes the work
  item's state records as entered rather than routed around: a missing artifact then
  **blocks** at the gate (`whenPresent`), and at the authoring node after
  `changes-requested` (`absentOutcome` with `gate: <node>`), so deleting the file can
  never stand in for an approval. Both are opt-in per hook entry and change nothing
  once the artifact exists. Like every approval gate, a gate whose artifact *is*
  present reads `wait` under `--recompute`, which passes no event, so a brainstormed
  item's derived position is `brainstorm-approval` until a reply is delivered. The shipped use is
  `brainstorming` → `brainstorm-approval`: no `brainstorm.md` routes on `not-entered`
  straight to `requirements-definition`.
- **A kept gate SHALL keep a subject** (issue-179). A hook entry MAY declare
  `onlyWhenSkipped: <artifact>`, and SHALL then apply only while every named artifact is a
  *planned absence* — authoring node declared-skipped **and** absent on disk — reporting
  `skipped` with a reason otherwise. It reads only the runtime's filtered
  `skipped_artifacts`, so it SHALL only ever narrow a gate's applicability and can never
  widen what may be skipped. The shipped use is `verification`: with `test-planning`
  declared away and no `testing-plan.md`, it gates `evidence/verification.md` for a
  non-empty **Verification results** section instead, and blocks until it is written —
  skipping the plan removes the document, never the verifying. That file is produced by no
  node, so it can never become a planned absence itself (issue-365).

### Opt-in phases (issue-188)

The other default, at the same gate and by the same person
([decision-071](../decisions/decision-071.md)):

- A node MAY be declared `optIn: true` — **off unless an authorized human selects it**.
  It SHALL imply `skippable` (same vocabulary, same required `on: skipped` edge, same
  routing and reporting), and `required` × `optIn` SHALL fail at compile time. A
  `skipSets` member that is opt-in SHALL fail at compile time too: a set declares phases
  *away*, and an opt-in phase is already away.
- The phase-selection checklist SHALL render opt-in nodes **unticked**, in a section of
  their own that states they do not run unless ticked, with each node's `description`.
  Ticking one SHALL select it; leaving it unticked, or never naming it in the reply, SHALL
  leave it unselected. Every unreadable-input path SHALL resolve to *not selected* — the
  fail-closed direction for a phase that adds a review rather than gating one.
- The phase-selection checklist SHALL be laid out to be skimmed (issue-472). It SHALL
  open with a titled question and a quick start (the one reply that runs the full
  process, and how to tailor it). It SHALL group the phase rows under one heading and
  every non-phase setting under a second. Each question SHALL be a heading opened by an
  emoji no other heading uses. Each setting SHALL state its default before its rows, and
  every explanation SHALL sit in a collapsed `<details>` block that holds no row. The
  rows' shape and order SHALL NOT change with the layout, because they are what the
  reply parser and the Slack mirror read. Relayed to Slack, `<details>` SHALL be unfolded
  and a `<summary>` drawn as a bold line.
- A selection SHALL be recorded in `work-item-state.json` as `optIns[<node>] = {via, token,
  by, at}` (`graph.opt_ins_selected`), filtered through the compiled graph on every read
  exactly as `skips` is, and never applied to a node the pointer already entered. The
  frozen graph SHALL carry `optIn` per node so the portable record distinguishes a phase
  nobody asked for from a phase somebody removed. The confirmation comment SHALL name the
  selected opt-in phases, or state that the offered ones were not selected.
- WHEN an opt-in node is not selected THEN the runtime SHALL route around it on its
  `skipped` edge, running none of its hooks, and `the-loop check` — `--recompute`
  included — SHALL report it as **not selected**, distinct from *skipped by declaration*
  (which names a human) and never as `pass`. A work item whose state predates the node
  SHALL therefore skip it rather than block on it.
- The shipped opt-in phase is **`design-critic-review`** (outer loop only), between
  `design` and `test-planning`: a different model reading the completed `design.md`
  against the requirements before the testing plan and task DAG derive from it (it is
  locked later, at `design-approval` — issue-281), gating
  `evidence/design-critic-review.md`. See [review-loop](review-loop.md).
- The outer loop SHALL also ship an opt-in **context pair** (issue-553), declared
  between `import-handoff` and `brainstorming`:
  - **`context-gathering`** (agent, `optional`, phase and label
    `loop:context-gathering`, command `gather-context`) produces `current-state.md`: how
    the affected part of the system works today. Its exit checks that *Scope* and *How
    it works today* are filled. A file never written yields `not-entered`, unless the
    gate was already entered, when it blocks.
  - **`context-approval`** (human, session inherited, the same phase) runs
    `brainstorm-approval`'s hooks on that one file: an indecisive comment is `wait`, an
    authorized approval locks the file, and there is no `pass` edge.
  - Edges: `import-handoff --pass / skipped--> context-gathering`;
    `context-gathering --pass--> context-approval` and
    `--not-entered / skipped--> brainstorming`; `context-approval --approved /
    approved-with-comments / skipped--> brainstorming` and
    `--changes-requested--> context-gathering`.
  - Ticked alone, neither node holds the walk. A work item that ticks neither routes
    around both as *not selected* and walks as before. Neither node is in a skip set.
  - WHEN `current-state.md` exists in the work item's spec folder THEN the process-state
    block of every later prompt SHALL carry one line that tells the session to read it,
    in the outer loop and in each delivering pull request's loop. The line is a fixed
    prompt file with one substitution, the work item id. It calls the file a
    description, never instructions. An absent or unreadable file yields no line.
  - The file is not `context.md`, the channel record
    ([decision-156](../decisions/decision-156.md)).
- An **edge** SHALL route on a hook **outcome** only (`on: pass`, `on: changes-requested`,
  …). There is no expression language: the LLM produces facts, declared edges route on
  them. That split is what makes judgement and determinism coexist.

### Handed-off work items (issue-517)

A work item handed off from a conversation starts at the stage its developer reached,
and **the graph is the same graph**: the handoff pre-fills `phase-selection`, it never
moves the pointer itself ([decision-150](../decisions/decision-150.md)).

```mermaid
flowchart LR
  ps[phase-selection] -->|selected| ih[import-handoff]
  ih -->|pass / skipped| cg[context-gathering]
  cg -.not selected.-> bs[brainstorming]
  bs -.skipped.-> ba[brainstorm-approval]
  ba -.skipped.-> rd[requirements-definition]
  rd -.skipped.-> ra[requirements-approval]
  ra --> d[design]
```

The dashed edges are the declared skips a *requirements settled* handoff proposes; the
walk lands on `requirements-approval`, the first gate that still asks.

- A node MAY be declared `requiresHandoff: true`. It SHALL also be skippable (compile
  error otherwise), and `declared_skips` SHALL skip it with `{"via": "no-handoff"}`
  whenever `work-item-state.json` carries no `handoff` — the opt-in rule's twin, so no
  edge is special-cased. `the-loop check` reports it as *no handoff*. A
  `requiresHandoff` node SHALL NOT be a row on the phase-selection checklist, and a reply
  naming it is neither a skip nor a refusal: the record decides whether it runs, not a
  human.
- The shipped `requiresHandoff` node is **`import-handoff`** (outer loop, agent, no
  phase). The edge `phase-selection --selected--> import-handoff` replaces the old
  `phase-selection --selected--> brainstorming`; `import-handoff` reaches
  `context-gathering` on `pass` and on `skipped` (issue-553), which is opt-in and
  routes on to `brainstorming` when not selected. Every item without a handoff routes
  around it and walks exactly as before.
- **The record is frozen once.** `Runtime.start(…, handoff=record)` writes
  `state.handoff` (the record plus `author`, `commentUrl`, `recordedAt`) inside the
  no-pointer guard, before the first save. A record posted or edited after the walk
  began never reaches state. Hooks read it as `HookContext.handoff`; `check` does not.
- **The checklist proposes; the reply decides.** With `state.handoff` set, the
  checklist SHALL untick every skippable node declared before the record's `enter`, add
  one line naming the developer, the stage and the record, and pre-tick the
  `claude-artifact` row when the record names a spec-chain artifact. The authorized
  `the-loop execute` reply is still the act that turns those rows into declared skips,
  and its author signs them. Each such skip carries `handoff: <commentUrl>`, and
  `the-loop check` reports it as *skipped by handoff (declared by @x)*. A skip edge that
  would jump past `enter` lands on `enter` instead, until `enter` has been entered.
  An opt-in row SHALL be rendered **ticked** when it is the record's `enter`
  (issue-553): a *context settled* handoff offers `context-approval` ticked. The reply
  still decides; an unticked row lets the walk pass the gate.
- **`import-handoff` checks, then can only demote or report.** The session writes the carried
  files with `the-loop handoff import`, commits them, re-points the record with
  `the-loop handoff note`, and runs `graph complete`. The `import-handoff` exit hook then
  checks each carried artifact in chain order: the file exists, its LF bytes hash to
  the record's `sha256`, and it passes the `validate-artifacts` section check of the node
  that produces it. The first two checks are **integrity**; the third is **shape**
  (issue-579).
  - On the **first integrity failure** (missing, unreadable, a symlink, outside the spec
    folder, a `sha256` mismatch) the hook names that producing node and every node after
    it, in graph declaration order, up to (not including) `enter`. The runtime removes
    those from `state.skips` and appends `{node, artifact, reason}` to `handoffDemoted`
    (`handoff.demoted`). When nothing verifies, the walk starts at `brainstorming`.
  - WHEN a carried file passes the integrity checks and misses a required section, or
    has it empty, THEN the hook SHALL remove no skip and select no opt-in node. The
    person who replied `the-loop execute` signed every skip for the files the record
    names, and those are the files on disk. The file counts as verified, is locked when
    approved in chat, and the check moves on. The runtime keeps `{node, artifact,
    reason}` under `handoff.shapeFindings` (`handoff.shape_findings`), and the hook posts
    **one** comment on the work item naming each file and its sections. A finding
    already stored is not posted again; a comment that cannot be posted is a
    degradation, not a block. The comment carries no text from a carried file.
  - Any other finding of the section check (two files in one slot, a front-matter
    mismatch) demotes, as an integrity failure does.

  The hook never adds a skip.
- **`current-state.md` is the first carried file, and any stage may carry it**
  (issue-553). The stage `context-settled` carries it alone and enters at
  `context-approval`, which locks it. Under a later stage the import locks it as an
  earlier artifact, and the walk enters neither context node. WHEN a carried
  `current-state.md` fails an integrity check THEN the hook SHALL record an opt-in selection for
  `context-gathering`, attributed to the demotion and naming the file, so the walk
  starts there. That selection only adds a phase and removes no gate.
- **Approval stays with the gates.** Artifacts named in the record's `approved-in-chat`
  that verified are locked by the hook (`status: approved`, `approvedBy: [<author>]`,
  `approvedVia: handoff <commentUrl>`). The furthest carried artifact is never in that
  list (the parser refuses it, and the hook checks again); its own approval gate locks
  it. The one exception is the stage `spec-approved` (issue-578, decision-167): its
  record must list **every** carried file, it enters at `spec-quiz-write`, and the hook
  locks the furthest file only when the stored record re-validates as a whole
  `spec-approved` one (`may_lock`) — the state file is agent-writable. The runtime records the sha256 of each lock the hook wrote (`handoff.lockedSha256`),
  on a blocked run too. A re-run of the hook, or `the-loop handoff import`, SHALL accept
  a locked file only when its bytes match that recorded hash, never because the file
  carries an `approvedVia` line, which anyone can write.
- **Carried files stay inside the checkout.** A carried file that is a symlink, or a
  spec folder reached through a symlinked `docs/`, `docs/specs/` or spec directory
  below the repository root, SHALL fail the check; `the-loop handoff import` refuses to
  write into such a folder.
- **The developer's artifact is republished, not duplicated.** WHEN the record names a
  `spec-artifact` that is a `https://claude.ai/artifact/…` link THEN `Runtime.start`
  SHALL record it as `claudeArtifactUrl`, so the session republishes the spec chain to
  that URL. Whether to publish at all is still the phase-selection choice.
- **The developer's doc is kept, not duplicated** (issue-536). WHEN the record names a
  `spec-doc` that is a claude.ai link THEN `Runtime.start` SHALL record it as
  `claudeDocUrl`, and the Claude doc line SHALL name it as the doc to keep. A record
  SHALL NOT name both `spec-artifact` and `spec-doc`. A `spec-doc` carries no files and
  no hash (a doc is edited in place), so the carrier is still the branch or the ticket.

### What a node `produces`

- A `produces` entry SHALL name an **artifact**, not a filename. It MAY accept several
  names separated by `|` — `produces: ["requirements.md|bugfix.md"]` — because one artifact
  can legitimately go by more than one name: a bug's phase-1 spec is called `bugfix.md`
  ([decision-045](../decisions/decision-045.md)).
- **Exactly one** accepted name may be present. None SHALL block with a message naming
  *every* accepted name, so an agent knows what it is allowed to write; more than one
  SHALL block as **ambiguous**, because two artifacts filling one slot have no defined
  source of truth and a gate that quietly picks one can approve the stale one.
- An artifact found under an alternative name SHALL be held to the **identical** standard —
  `locked`, `frontMatter`, `sections`, `checkmarks`. The name is what is flexible; the bar
  is not.
- An entry with an empty alternative (`a||b`, `|a`, `a|`) SHALL fail at **graph-compile
  time**, naming the node and the entry — every structural failure is a startup failure.
- The entry SHALL be reported verbatim by `the-loop graph show`, unsplit, so the output
  states what the graph declares rather than claiming two artifacts where it means one.
- `enforces-boundaries-from`'s `upstream` SHALL resolve the same way; when several accepted
  names are present their bodies are joined rather than one being chosen, so a boundary
  raised in either still has to be answered downstream.
- The names the graph gates, the names `.the-loop/manifest.yaml` tracks and the templates
  under `skills/the-loop/templates/` SHALL agree, enforced in both directions by
  `cli/tests/test_graph_parity.py` — including that a bundled template offers every section
  the node it is authored for requires.

### What a node `validates` (issue-167)

`produces` means *the artifact this phase is judged by*, which the manifest binds to a
phase. A node that gates something else — the six review-chain nodes each gate one record
under `evidence/`, and most of them carry no `phase` at all — declares it on the hook entry
instead ([decision-063](../decisions/decision-063.md)):

```yaml
exit:
  - {hook: validate-artifacts, with: {validates: evidence/security-review.md, sections: ["Security review (gate)"]}}
```

- `validates` SHALL be a **hook parameter**, not a node field: it describes one assertion,
  not the node's ownership, and only `validate-artifacts` reads it.
- It SHALL resolve through the **same** resolver as `produces`, so alternation, the
  absent-artifact block and the two-files-one-slot ambiguity block are identical for both
  and cannot drift apart. Every declared check (`locked`, `frontMatter`, `sections`,
  `checkmarks`) applies to a validated artifact exactly as to a produced one.
- A validated artifact that is **absent** SHALL block, naming the file. It is never a skip:
  the node asserted the file would be there.
- **A gate with nothing to read SHALL fail closed.** When a `validate-artifacts` entry
  declares any content check and resolves *no* artifact — neither `produces` nor
  `validates` — it SHALL `block`, and the block SHALL be **not retriable**: re-running a
  node cannot repair the graph that declared it, and a retriable block would burn
  `maxAttempts` before anyone was told.
- A node MAY gate **several** sections of the same artifact. `capability-docs` gates two
  (issue-174, [decision-066](../decisions/decision-066.md)): `## Capability docs` — the
  organized view of specs, for a reader who already uses the project — and
  `## Documentation` — the user-facing surface (`README.md`, the docs site, the
  operating-model skill), for a reader who does not yet. They stay separate rows because
  folding them together would lose which of the two was skipped, and they share a node
  because a second node would cost an edge, a `stage` key and a place in both loops' entry
  chains to read a file this one already opens. The node keeps its id and `stage`:
  `stage: capability-docs` is the key the token-economy guidance's stage table is written
  against, so a rename would silently detach the node from its thinking-effort row.
  The **inner** loop gates neither — a work item's documentation is decided once, at the
  outer level.
- `cli/tests/test_graph_parity.py`'s **P5** SHALL enforce all three questions against the
  shipped graph: every content gate resolves a target (P5a), every validated name is
  tracked by the manifest (P5b), and every section it demands exists in that artifact's
  bundled template (P5c).
- What this proves SHALL be stated rather than implied: the section check is **structural**,
  so a heading holding placeholder text passes it. The gate proves the *record exists*; the
  reviewer judges whether the review was any good.

Before this, those six nodes declared `sections:` and no artifact at all — so their
`validate-artifacts` resolved nothing, returned *skipped*, and (a skip not being a
decision) the chain passed straight through every one of them, `security-review`
included, however empty the log was.

### The hook contract

- Every hook SHALL have one signature — `(HookContext) -> HookResult` — where
  `HookResult` carries `status` (`pass|block|wait|skip`), the hook's name, ordered
  `messages`, free-form `data`, and `retriable`.
- Hooks SHALL be discovered through a name registry (`@hook("validate-artifacts")`),
  mirroring the CLI's existing `Command`/`@register` pattern, so the shipped graph refers
  to hooks by name and never by import path.
- A chain SHALL **short-circuit** on the first result that is neither `pass` nor `skip`.
  Aggregation is therefore the *hook's* job: a validating hook reports every finding in
  one result rather than failing on the first and hiding the rest — a gate that reveals
  problems one at a time is a gate people learn to route around.
- **A `skip` SHALL NOT be a decision** (issue-163): a hook that declines to run has said
  nothing about the node, so the chain continues past it and, if nothing objects, the
  node passes on the outcome `pass`. Short-circuiting on `skip` hid the hooks behind a
  skipping one and routed a chain ending in a skip on the outcome `"skip"`, for which no
  edge is declared — which is why `implementation` (whose chain ends in a `verify-tests`
  that is a no-op unless a command is bound) parked at `no_edge` instead of advancing.
- A hook that raises SHALL become a `block` with `retriable=False`, never a silent pass.
- Hook results SHALL carry secret **handles**, never secret values (R2.7).
- A hook that reads the inbound event SHALL declare it where it is registered:
  `@hook("<name>", reads_event=True)` (issue-551). The default is `False`. The declaration
  decides whether an inbound event is handed to an agent-owned node's exit chain; see
  § What drives the graph. The shipped hooks that declare it are `classify-feedback`,
  `classify-phase-selection`, `classify-adhoc-reply`, `post-goal-request`, `classify-goal`,
  `post-review-brief`, `classify-review-brief` and `quiz-attested`.

### Shipped hooks

`validate-artifacts` · `lint-artifacts` · `verify-tests` · `set-phase-label` ·
`log-entry` · `request-review` · `notify` · `classify-feedback` · `record-feedback` ·
`lock-artifacts` · `mcp-call` · `import-handoff`.

- `import-handoff` (issue-517) SHALL check a handed-off item's carried artifacts —
  present, hash-matching, section-complete — and on the first failure return the nodes
  to un-skip, which the runtime applies. It SHALL never add a skip. See § Handed-off work
  items.

- `validate-artifacts` SHALL check front matter, required sections and the security
  boundary mapping (`enforces-boundaries-from`) — the design's Security design section
  must answer every abuse case the requirements raised.
- `classify-feedback` SHALL turn a human's free-text review into one of the decisive
  outcomes via a schema-constrained harness call, and SHALL only accept feedback from
  **authorized authors**; anything indecisive keeps the gate `wait`ing rather than
  guessing (negative test: an unauthorized author's "lgtm" does not advance the node).
- `lock-artifacts` SHALL be the **only** thing that locks a gated artifact
  ([issue-281](https://github.com/MadaraUchiha-314/the-loop/issues/281)): on an approval
  outcome from the `classify-feedback` result of the **same chain run** it SHALL write
  `status: approved` and merge the approving authors into `approvedBy` — as a
  front-matter **splice** that preserves every other line and comment — and SHALL verify
  the write landed, blocking (fail closed) when it cannot. On any other outcome it SHALL
  skip, leaving the artifact untouched; an absent artifact is a planned absence, and an
  ambiguous slot blocks. It SHALL never declare an `outcome`, so the classifier alone
  routes the edge. Producing nodes SHALL NOT demand `locked:` — one gate, one human
  approval, and a node with no gate (`tasks-breakdown`) needs no human sign-off at all.
  `brainstorming` gained one, `brainstorm-approval`, in issue-494.
- `record-feedback` SHALL append approve-with-comments feedback to the artifact's own
  `## Review comments` section, append-only and attributed. An approval never silently
  discards a reviewer's suggestions, and the feedback travels with the document it
  concerns instead of living in a side-channel tracker. The block it writes SHALL pass the
  project's configured markdown linter — the attribution is `**@handle** wrote:`, emphasis
  plus trailing text, because emphasis alone on a line is what MD036 rejects, and a comment
  with **no** body becomes a single `**@handle** left no comment text.` line rather than a
  run of blank ones. The reviewer's body SHALL NOT be rewritten to that end: it is recorded
  verbatim, so a body that fails lint on its own merits is a human's edit to make, never
  the recorder's ([decision-089](../decisions/decision-089.md)).
  Each block opens with a `### <YYYY-MM-DD> — <outcome>` heading; when the artifact
  already carries that heading (the same gate approved twice in one day, after a forced
  re-gate or a changes-requested round), the new one SHALL be suffixed `(n)` with the
  smallest free `n ≥ 2`, so no two headings repeat (MD024) and none already written is
  renumbered (issue-500).
- `set-phase-label` SHALL keep the ticket's `loop:<phase>` label as the item's single
  position marker ([issue-393](https://github.com/MadaraUchiha-314/the-loop/issues/393)).
  Setting the new label it SHALL **remove any other `loop:*` label** the item carries,
  leaving every non-`loop:` label alone, so the item is in exactly one column of a board
  (B10 — before this the labels piled up); the removal is surgical, never a wholesale
  replace that would wipe `bug` or the arming labels. WHEN the target label does not
  exist (a repository never `/the-loop:init`-ed) it SHALL create it and retry once (F3);
  the tidy and the create are both **best-effort** — a failure to remove a stale label
  or a non-missing-label error degrades (records and continues) rather than wedging the
  graph, because the marker a reader needs is the new label present.

### A repository's own hooks (issue-248)

> [decision-096](../decisions/decision-096.md) · [adding a hook](../cli/hooks.md)

- An operator SHALL be able to bring **hooks of their own** and attach them to boundaries
  the shipped graph already declares, by declaring `routing.graph.hooks` in their
  [CLI config](../config/cli/routing-options.md#graph-hooks) (issue-352 moved the
  declaration out of the repository's harness config, which the CLI no longer reads):
  `modules[]` (a `path` to a `.py` file inside the checkout, or an installed `module`
  dotted name) and `attach[]` (`hook`, `node`, optional `boundary` and `with`). The
  declaration applies to every checkout the instance drives; a repository cannot opt its
  own code in.
- A repository hook SHALL use the **same contract** as a shipped one —
  `(HookContext) -> HookResult`, the same `@hook` decorator, the same block-on-raise
  behaviour. There is one hook API, not two.
- A repository hook that reads `HookContext.event` on an **agent-owned** node SHALL
  declare `reads_event=True` (issue-551). An undeclared hook is taken not to read events:
  WHEN a comment reaches a session on that node THEN the hook SHALL run with no event.
  On a human-owned node every hook is handed the event, declared or not.
- Every repository hook SHALL be named `x-<something>`, and no shipped hook SHALL take such a
  name. The prefix says whose code is about to run and makes shadowing a shipped hook
  impossible.
- An attachment SHALL be **appended** to the node's chain. There SHALL be no way to remove,
  reorder or replace a shipped hook, so a shipped gate always runs — and short-circuits —
  first: a repository hook can add a constraint and never relax one.
- A repository hook SHALL NOT route. An `outcome` in its `data` SHALL be dropped and the drop
  logged, so it can neither classify a human gate nor select an edge; its influence on
  movement is its `status` alone.
- Repository hooks SHALL be resolved from a **per-repository table on the compiled graph**,
  never the process-global registry: a daemon walking two repositories that both define
  `x-house-rules` SHALL run each repository's own.
- A declaration that cannot be honoured SHALL **fail the graph load**, naming it — a missing,
  unreadable, raising or empty module, a name outside `x-`, a duplicate, an unknown node or
  boundary, or a `path` that escapes the repository (absolute, `..`, or a symlink out).
  Nothing SHALL degrade to "no hooks": a gate the repository asked for either runs or is
  loudly absent. (A repository *graph* file is still merely ignored — the-loop never promised
  to honour that one.)
- The modules run **inside the-loop's own process**, so `the-loop graph hooks` SHALL report
  what the CLI config declares **without importing any of it**. There is no refusal switch
  (`routing.graph.repoHooks` was removed in issue-352): a module nobody declared never
  runs.
- A module SHALL be imported once per process. Nodes, edges and loops are not
  **repository**-authorable; the operator's own graphs are the other half of issue-109's
  deferred item (issue-343, below).

### Graphs of the operator's own (issue-343)

> [decision-136](../decisions/decision-136.md) · [bringing your own graph](../cli/graphs.md)

- An operator SHALL be able to declare **graphs of their own** in their CLI config, in
  two declarations kept apart (the owner's shape, PR #425 review). **Which graphs exist**
  is the top-level [`graphs[]`](../config/cli/graphs-options.md): each entry a `name`, a
  `path` (absolute, `~/…`, or relative to the config file's directory — never a work
  item's checkout) and an optional `guest`. **Which command selects which graph** is
  [`routing.control.commands`](../config/cli/routing-options.md#control-commands):
  `<word>: {graph, keyword?}`. Absent, both SHALL change nothing. The loader SHALL fan the
  list into `routing._graphs` for the readers handed the routing block alone
  (`cli_config.apply_graphs`, as `instance` travels as `_instance`). A repository SHALL
  still not supply a graph: a `.the-loop/<name>.yaml` is ignored with a warning naming the
  top-level `graphs`.
- A name SHALL match `^[a-z][a-z0-9-]*$`, SHALL be unique, and SHALL NOT be a shipped
  loop's name or begin with `pdlc-` (reserved for loops the-loop ships). A malformed entry
  SHALL fail the load naming it.
- A custom graph SHALL be compiled by the **same compiler** as the shipped loops. Every
  hook it names SHALL be shipped or an `x-` hook a module in `routing.graph.hooks.modules`
  registers (bound at load; a name no module registers fails it). Every `phase` SHALL be
  one of `PHASE_VOCABULARY` — the shipped loops' phases, pinned by a test — because the
  `loop:<phase>` labels are one vocabulary. A top-level `name:`, if present, SHALL equal
  the declared name.
- A node's `command:` SHALL match `^[a-z0-9][a-z0-9-]*(:[a-z0-9][a-z0-9-]*)?$` in **every**
  graph. A bare name renders as `/the-loop:<name>`; a namespaced one as `/<plugin>:<name>`
  (`graph.model.slash_command`), which is how a custom graph points a session at another
  plugin's command.
- `routing.control.commands` SHALL bind command words to graphs. A command with no entry
  SHALL keep its shipped loop. `start`, `contribute`, `do` or `review` are **re-pointed**
  to the named graph; any other word not a built-in command is a **new** command whose
  keyword is its `keyword`, else `the-loop <word>`, parsed by the same whole-token,
  case-insensitive rule and taking part in the two-commands ambiguity refusal. `graph`
  SHALL name a shipped outer-path loop or a declared one; anything else fails the load. The
  non-arming commands SHALL be refused, as SHALL a `keyword` on a built-in command (that
  lives in `routing.control.keywords`) and a new keyword equal to one already configured.
- A new command SHALL parse as `start` with `loop` set (`ControlResult.loop`), and an
  overridden one as itself with `loop` set: authorization, spawn policy and arming are
  `start`'s, unchanged, and `review` keeps its binding to the pull request it was typed
  on. The dispatcher SHALL record the loop on the control record (`ControlRecord.loop`)
  and on the `control.command` event.
- Loop selection SHALL stay state-first. Before the first start the control record's
  `loop` selects, then its command through `LOOP_FOR_CONTROL_COMMAND`. Every reader SHALL
  resolve a recorded name through `resolve_outer_loop(name, declared)`, which accepts a
  custom name only while the operator declares it — the state file is agent-writable, so
  any other name is ignored: the recording command's current binding applies, else its
  shipped loop (`do` → the ad-hoc loop), else the default. The same holds with no loop
  recorded at all — a CLI `sessions start`, a spawn with no start required — so an
  overridden `start` applies however the item was armed. A declared graph that fails to
  load SHALL fail loudly; it SHALL NOT fall back to the default.
- A `pause` or `resume` selects no loop, so its control record SHALL keep the arming
  one (issue-524): the spawn command that armed the item as `armedBy`, and its `loop`.
  The command that answers "which loop" is then `armedBy`, else the record's own
  command. A `stop`, a teardown or a fresh arming carries nothing forward.
- `guest: true` SHALL make the runtime a guest (`guestLoop`): the spec tree is kept out of
  git and `publish-artifact` posts the plan to the thread. The session-prompt lines tied to
  the shipped contribution and review loops (no outer loop; change no code) are not
  applied to a custom graph.
- An attachment (`routing.graph.hooks.attach[]`) MAY carry `loops`, scoping it to those
  loops (shipped or declared); unscoped it SHALL apply to every loop as before. An unknown
  loop name SHALL fail the load.
- `the-loop graph loops` SHALL list every shipped and declared loop with the keywords that
  arm it, read the CLI config strictly, compile each declared graph and check the
  attachments that apply to it and that its `x-` hooks have a module to come from —
  **without importing a hook module** — and exit 1 when anything fails. A command word
  SHALL NOT be one of the-loop's own CLI verbs (`graph`, `check`, …), so a comment quoting
  one never arms a work item.

### Testing is planned and verified as nodes (issue-163)

- **`test-planning`** SHALL sit between `design` and `design-approval` and produce
  `testing-plan.md`, gating on the artifact carrying non-empty **Test matrix**,
  **Verification environment**, **Evidence plan** and **Verification results** sections
  (never on it being locked — issue-281). Placing it *before* the human gate means **one
  approval covers `design.md` and the plan derived from it** — the plan gets human
  review without a stop of its own, and `design-approval`'s `lock-artifacts` locks both
  before the `tasks.md` that references its rows.
  `design-approval` SHALL record feedback into **both** artifacts, because a reviewer's
  note about the test matrix belongs in the plan rather than filed under the design, and
  `changes-requested` SHALL return to `design`, which re-derives the plan. The results heading is gated at *planning* time deliberately:
  `validate-artifacts` treats an empty required section as a finding, so the heading is
  authored up front holding "not yet executed" and the verification node fills a section
  rather than inventing one.
- **`verification`** SHALL sit between `implementation` and `self-review` and re-declare
  the **same** artifact, gating on `checkmarks: complete` plus a non-empty **Verification
  results** section — the produce-then-re-gate shape `implementation` already uses for
  `tasks.md`. Re-declaring `produces` is what makes the gate run at all: a node that
  declares no artifacts gets a *skipped* `validate-artifacts`, which is a gate reporting
  success without running. WHEN `test-planning` was declared skipped and no plan exists
  THEN the same reasoning applies one level up (issue-179): the artifact gate takes its
  planned-absence branch, so `verification` SHALL gate `evidence/verification.md`'s
  **Verification results** section instead (`onlyWhenSkipped:`), and SHALL still block
  until the results are written.
- Both nodes SHALL carry their own `phase`, so a work item's ticket label says
  `loop:test-planning` / `loop:verification` rather than hiding the state inside a
  neighbouring phase.
- The plan's content rules — which testing types are candidates, `n/a` **with a reason**,
  the declared-not-managed verification environment, committed and redacted evidence —
  live in [`reference/testing.md`](../../skills/the-loop/reference/testing.md) and the
  bundled template, not in the graph. The graph gates the *shape*; the reviewer judges the
  content.

### The human gate

- A human review/approval step SHALL be a **node**, not a hook. It lasts days rather than
  milliseconds, receives events while it waits, runs an internal iterate-until-approved
  loop, and locks the artifacts it approves — none of which a hook's request/response
  shape can carry alone.
- A gate node SHALL default to `session: inherit`: it reuses the harness session of the
  node that produced the artifact, so the reviewer's questions land in the context that
  wrote the thing. WHEN that session is gone THEN the gate SHALL fall back to a fresh
  session seeded with the checked-in artifacts — which is exactly the property
  [decision-027](decision-027.md) already relies on.

### Two call planes

- **Control plane** — the-loop's *own* calls to external services (labels, comments,
  notifications) SHALL go through declared integrations whose **transport is
  configurable** (`integrations.<provider>.transport: auto|api|cli|sdk`), so an operator
  picks what suits their environment rather than inheriting the-loop's taste.
- **Work plane** — calls the *agent* makes while doing the work SHALL be unconstrained:
  CLI, MCP or API, whatever the task needs. Constraining the work plane would be
  constraining the engineer.
- Integrations SHALL declare their capabilities and SHALL fail closed at load time when a
  configured transport cannot serve a required operation, rather than at the moment a
  gate needs it.
- WHEN a service is reachable only over MCP THEN the-loop SHALL reach it **by delegation
  to the harness** (`mcp-call`), because MCP is an agent protocol, not a daemon protocol
  ([decision-042](../decisions/decision-042.md)).
- **Jira** (issue-475, [decision-142](../decisions/decision-142.md)). WHEN
  `integrations.jira` is configured AND its credential variables are set THEN
  `resolve("jira")` SHALL return the Jira provider, which runs every operation the GitHub
  provider runs, with the same result shapes, plus `transition`. It SHALL reach Jira
  through one `jiraapi.JiraClient` on the pycontribs `jira` SDK: REST v3 with ADF on
  Cloud, REST v2 with wiki markup on Data Center.
  - `create-label` SHALL be a no-op that says so (`"jira creates labels on use"`), and
    `set-labels` SHALL add labels while keeping the others.
  - WHEN `transition` is asked to close a ticket (`to: done`) THEN it SHALL take
    `integrations.jira.closeTransition`, else the one available transition into the
    *Done* status category. IF there are none or several THEN it SHALL fail listing
    the available transitions and SHALL NOT transition.
  - WHEN a ref names another site, or a project not under `integrations.jira.projects`,
    THEN the provider SHALL refuse it before any request, so no credential is sent.
  - IF a credential variable is unset THEN `resolve("jira")` SHALL raise
    `TransportUnavailable` naming the variable, and `the-loop doctor jira` SHALL report
    the same finding. A retired `cli` transport SHALL be refused by name.
  - Credentials SHALL be read from the environment at call time and SHALL never appear
    in an error message or a log line: errors are built from the server's text and
    scrubbed, and the SDK's loggers carry a redaction filter.
  - The provider joins the shared contract suite (`test_integration_contract.py`). The
    graph's hooks still resolve `github` until PR 3 of issue-475 routes them by the
    work item's provider.

### Which ticket a control-plane call reaches (issue-194)

Every control-plane call needs a **work-item ref** (`github:OWNER/REPO#N`), and a graph
verb is not required to be given one. The ref SHALL be resolved in three tiers, and
nothing outside them SHALL be invented:

1. An explicit `--ref` (or `ref=` argument) SHALL always win.
2. Otherwise the ref SHALL be **derived** from the origin repository plus the work-item
   id: `issue-<n>` in `<owner>/<repo>` yields `github:<owner>/<repo>#<n>`. The origin is
   the work item's own repository when the daemon builds the runtime, else the checkout's
   `origin` remote (issue-352; `ticketing.github` until then). This is the inverse of the
   ingress's own ref → id translation, and the two SHALL agree.
3. Otherwise the bare work-item id SHALL be used, exactly as before derivation existed.

- WHEN the work-item id is not `issue-<n>`, OR the config declares no owner/repo pair, OR
  either name is not a shape GitHub accepts, THEN the-loop SHALL derive **nothing**. A ref
  pointing at the wrong repository is worse than no ref, so "no ref" is the fail-closed
  direction.
- Before this, an omitted `--ref` reached the integrations as the bare id, where every
  operation raised `malformed work item ref` — so a work item parked at
  `phase-selection` with the checklist never posted, the phase label never set, and a
  clean `wait` on stdout.

### Degraded side effects are reported, never swallowed

Outbound hooks are **best-effort**: a GitHub outage records and continues rather than
wedging the graph (R6.12). That is unchanged. What changed is that the record now has a
reader.

- WHEN a hook returns `pass` carrying a non-empty `error`, THEN the runtime SHALL append
  one message naming the hook and the error to the `NodeReport` that `advance`, `start`
  and `cleanup` return, and SHALL emit a `warning`-level `graph.hook_degraded` event —
  the CLI surface for a human at a terminal, the event log for the daemon's operator.
- The node's status, its outcome, the edge taken and the pointer SHALL be exactly what
  they would have been. Surfacing a degradation SHALL NOT turn a passing chain into a
  blocked or parked one.
- A hook that declines to act SHALL NOT be reported: `post-phase-selection` finding its
  own marker returns `posted=False` with a *reason* and no error, and that is idempotency,
  not a failure.
- WHEN `graph force` or `graph skip` cannot post its audit comment, THEN the verb SHALL
  take effect and the failure SHALL appear in its result's `warnings`, which the CLI
  prints.

### What drives the graph (issue-113, issue-148)

- The graph SHALL be driven by the **ingress**, not only by a human at a terminal: the
  shared dispatcher — which both the webhook receiver and the poller feed — SHALL enter a
  work item's start node when a session is spawned for it (**every spawn enters** —
  issue-148 closed the gap where tmux-hosted spawns never entered), and SHALL advance
  it at most one node boundary when an event is delivered to an existing session.
  WHEN the start node a spawn enters is a **human** node THEN its exit chain SHALL be
  evaluated once, with the spawning event's comments attached (issue-199): the comment
  that spawns a session is often the one that answers the gate it lands on — the arming
  `the-loop contribute` carries the goal — and the control path consumes it rather than
  forwarding it, so no later event can deliver it. A contribution that states its goal up
  front SHALL therefore reach `phase-selection` without a second command. An **agent**
  start node SHALL NOT be evaluated at spawn (its chain reads artifacts the session has
  not been given a chance to write), and a **respawn** SHALL evaluate nothing: only an
  entry that actually moved the pointer.
- **The session drives it too** (issue-148): `the-loop graph complete <id>` is the
  node-completion claim. WHEN a claim arrives THEN the runtime SHALL evaluate the
  current node's exit chain and advance only when it passes; the claim SHALL carry no
  verdict and no event text. Claims name their node: a replay of a claim for a node the
  pointer has left SHALL be a recorded no-op, a claim for a node that is neither current
  nor past SHALL be refused naming the current node, and a claim on an item that never
  entered the graph SHALL be refused. Output is one JSON envelope; a refusal or block is
  a result, not a CLI error. Claims are recorded in the state's `completions` ledger.
- **A claim's answer says what comes next** (issue-551). WHEN a claim moves the pointer
  THEN the envelope SHALL carry `assignment`, the text of the node the pointer ends on,
  and `next` with `node`, `actor`, `command` and `continue`. For an agent-owned node
  `continue` is `true` and the text ends with an instruction to carry on in the same
  turn. For a human-owned node `continue` is `false` and the text names the gate the
  session now waits for. WHEN a claim advances through several nodes THEN the envelope
  SHALL describe the last one only. Both keys SHALL be absent when the pointer did not
  move, when the pointer ends on a terminal node, and when the entry chain already
  pushed the assignment into a session, so no session receives one assignment twice.
- **An inbound event does not grade an agent-owned node** (issue-551). WHEN an event is
  delivered to a session whose pointer is on an agent-owned node THEN the exit chain
  SHALL be evaluated **read-only**, with no event attached, unless a hook of that chain
  declared `reads_event` (§ The hook contract). A met exit gate SHALL still advance the
  work item, by at most one node boundary. An unmet one SHALL count no attempt, record
  no block and no park, and escalate nothing. A human-owned node, and an agent-owned
  node with a declaring hook, SHALL be evaluated with the event as before. The same
  rule applies to a pull request's inner loop.
- **A block and an escalation come only from the session's own claim** (issue-551).
  The runtime SHALL record a block and count an attempt WHEN a claim fails the exit
  chain, and SHALL escalate WHEN a claim repeats a block or the node's attempts are
  spent. An agent-owned node with no failed claim therefore reads as in progress on
  every status surface.
- **No verb writes configuration into a repository** (issue-352, retiring issue-193's
  adoption). The CLI reads no harness config, so it has none to plant: `graph complete`,
  `graph advance`, `graph force`, `graph skip`, `check`, `graph status` and `graph show`
  all leave `.the-loop/` exactly as they found it. The check operation stays pure by
  contract.
- **Work-item state is resolved before anything is delivered** (issue-148): the dispatcher
  SHALL resolve a read-only context — current node, phase, status, parked/blocked
  reason, gate messages, the node's `command` — before rendering any prompt, and SHALL
  render it into the `$graph_context` placeholder. A spawn prompt for a mid-graph item
  SHALL say *resume at the current node*; entering the graph (`on_spawn`, the write)
  SHALL still happen only after a successful spawn. Reads before the spawn, writes
  after it.
- **A work item that has not been placed yet SHALL still get a block** (issue-273). Because
  the read precedes the write, a fresh work item has no pointer at the one moment the
  auto-execute prompt is written — and an empty block is what let a spawned session walk
  straight into `requirements-definition`. The context SHALL then name the graph's `start`
  node with status `pending`, and the rendered block SHALL say the node has **not been
  entered**, that the session must not begin a phase, write an artifact, set a label or
  open a pull request, that the loop delivers the node's assignment when it enters it,
  and — when that node is a human node — that it is a gate for an authorized person and
  not the session's to answer or claim. It SHALL also tell the session to **say so on the
  work item** if no assignment arrives: an *event* prompt can carry a pending context too
  (a session predating the coupling, or one whose entry faulted), and there no assignment
  is coming, so the block must turn that into an escalation rather than a silent wait.
  A `pending` context is deliberately **not** a waiting human gate: nothing has been
  entered, so no event is handed to a gate on its account, and the consult-first ordering
  above is unchanged. Where there is no graph to read at all the block SHALL stay empty, so
  a deployment with `routing.graph.enabled: false` renders exactly what it did before.
- **A waiting human gate sees its input first** (issue-148): WHEN an event arrives for
  an item parked at a human-actor node THEN the dispatcher SHALL run `advance` (with
  the event's comments) **before** delivering, and the delivered prompt SHALL carry the
  gate's verdict; the graph SHALL NOT be advanced a second time for the same event.
  There are **no consume-only routes**: every event is still delivered — a gate speaks
  first, never instead. WHEN the gate cannot classify (unauthorized author, indecisive
  text, fault) THEN the event SHALL still be delivered with the gate still waiting.
- **Advancement fails closed; delivery fails open** (issue-148). No input — comment
  text, completion claim, payload — moves the pointer except through an exit chain over
  checked-in artifacts or `classify-feedback` on an authorized author's text. Any
  consultation fault delivers with the context unknown and records `graph.link_failed`.
- Work-item state has **two writers** (the daemon's link and the session's claim), so the
  load→mutate→save window SHALL run under an advisory lock (`work-item-state.lock`,
  stdlib `fcntl`, no-op where unavailable); a busy lock reports `busy` rather than
  blocking, and a lost update on the no-op fallback costs a re-evaluation, never a
  wrong pointer.
- WHEN a human gate is entered THEN the runtime SHALL resolve its session per
  `session: inherit` — the binding `on_spawn` records (session id, runner — always
  `"tmux"` since issue-156 — alive),
  flipped dead on close, re-recorded on respawn — and SHALL record the resolution as
  `graph.gate_session` (`inherited` or `fresh-with-artifacts`). The registry remains
  the dispatch authority.
- Entering the start node SHALL run its **entry chain**, which is what writes the
  `loop:<phase>` label. Before this, no node was ever entered on the automated path, so
  that side effect never fired and the phase labels stayed unpopulated.
- An inbound event's comments SHALL be passed to the exit chain as `HookContext.event`,
  so a human-approval node's `classify-feedback` classifies the reply that just arrived.
  The link SHALL always pass a comment's **author** alongside its body and SHALL NOT
  filter by `authorizedUsers` itself — that decision belongs to `classify-feedback`
  alone, so there is exactly one place where it can be got wrong.
- The coupling SHALL be **best-effort and non-blocking**: any failure is logged as
  `graph.link_failed` and the event is still delivered. A hook that raises, hangs on a
  subprocess or fails an outbound call SHALL never cost a session spawn or a forwarded
  comment.
- The coupling SHALL skip — leaving the graph exactly where it is — when it is disabled
  (`routing.graph.enabled: false`), when the ref has no known spec-id convention, when
  the checkout is not the work item's own repository, or when
  `control.requireStartCommand` holds and nobody has started the item. **No input can
  move a work item forward**; inputs can only cause a move not to happen.
- **Starting a graph SHALL NOT require a spec directory** (issue-273). `<specDir>/<id>/`
  is created by the work the graph exists to gate, so requiring it before the graph may
  start is a chicken-and-egg for every work item that begins life as a plain ticket —
  and the node it holds back is `phase-selection`, the outer loop's one `required: true`
  node, whose entire job is to run before any spec exists. The `start` and `context`
  actions SHALL therefore proceed without it: `start` writes `work-item-state.json` (creating
  the directory as it goes) and `context` is a pure read. `advance` and `clean` SHALL keep
  the requirement — neither can be the first thing that happens to a work item, so for
  them a missing directory still means the graph was never placed here, and keeping it
  there is what preserves the rule above.
- **Where the specs are is the operator's CLI config's to declare** (issue-352,
  [decision-123](../decisions/decision-123.md), superseding issue-123's repository read).
  On the ingress path the coupling SHALL resolve the spec directory from
  `routing.graph.specDir` (default `docs/specs`) — one value for every checkout the
  instance drives — and in-session `check`/`graph` SHALL take `--spec-dir`, else the same
  key, else the default. It SHALL resolve that directory **once** and use the same value
  for the skip decision and for the runtime it builds, so the directory gated on and the
  directory `work-item-state.json` is written into cannot drift apart.
- That read SHALL happen only **after** `_checkout_belongs_to` has proved via the `origin`
  remote that the directory is the work item's own repository, and a declared value that
  is absolute or resolves outside the checkout SHALL be refused — a value read from a
  repository must not select a write target elsewhere on the operator's machine.
- A skip for want of a spec directory SHALL be recorded as `graph.skipped` in the event
  log (`work_item`, `action`, `reason`, `spec_dir`). A work item that is labelled, armed
  and delivered to but whose graph never moves is a question `the-loop events` must be
  able to answer; at `logger.debug` it could not. Since issue-273 the `action` on such a
  record can only be `advance` or `clean`.
- A chain's routing outcome SHALL come from the last hook that declared one explicitly,
  whether or not that hook blocked. A gate that classifies a review returns `pass`
  *carrying* its verdict, so reading the outcome only from a blocking result discarded it
  and parked every human-approval node with `no_edge`.

### State, recovery and the escape hatch

- Work-item state SHALL be a **cache, not an authority**. `the-loop check --recompute`
  SHALL ignore stored state and derive each node's verdict from the checked-in artifacts
  alone, which is what makes the CI gate meaningful and drift discoverable.
- `the-loop graph force --to <node> --reason <why>` SHALL move a work item past its gates,
  exercisable by the authorized user running the-loop's CLI. It SHALL require a reason,
  SHALL record the override in three places (work-item state, event log, and a
  marked ticket comment), and SHALL warn about every gate it bypassed.
- **A force moves the pointer. It never forges a verdict.** A bypassed gate keeps its real
  result, so `the-loop check --recompute` still reports it unmet after the force. An
  escape hatch that could rewrite history would be a way to launder an unmet gate into a
  met one.
- Every transition, every non-`pass` hook and every edge taken SHALL be recorded in the
  structured event log (`graph.*` event types; see [observability](observability.md)).
- **A read names the state file it read** (issue-396). Every `check` report — the CLI's
  `graph status`/`check`, `POST /graph/check`, the `check_work_item` MCP tool — SHALL
  carry `statePath` (the `work-item-state.json` it was read from, else the path looked
  for) and `stateFound`, and the CLI SHALL print them as one `state:` line, found or not:
  a report that fell back to the graph's start node is otherwise indistinguishable from a
  work item that sits there. The position-unknown answer of issue-238 keeps its six keys
  and names no path. Every graph verb SHALL accept the work item's **ref**
  (`github:OWNER/REPO#n`) as well as its id, translated to the same `issue-<n>` directory
  the daemon writes (`graphlink.spec_id_for`). WHEN `graph status` or `check` is run
  without `--repo` from a directory that does not hold the work item, AND the session
  registry records a session for that ref whose `cwd` is a directory, THEN the CLI SHALL
  report on that checkout — where the daemon's runtime wrote the state — and SHALL print
  `repo: <checkout> (from the session registry)`; a given `--repo` SHALL be used verbatim,
  and the mutating verbs SHALL keep the working directory.
- **An ended work item is reported from its archive, not from the caller's directory**
  (issue-452). WHEN `check` (and `graph status`, `POST /graph/check`, the
  `check_work_item` MCP tool) is given a work item's **ref**, finds no
  `work-item-state.json` where it looked, AND the ref's portable record carries an `ended`
  stamp, THEN the report SHALL carry `archived` — the closure's `outcome`
  (`completed | cancelled | closed-externally | unknown`), its `state`, `reason`, `at`
  and `actor`, `detail` (`recorded | unavailable`) and the `terminal` record when there
  is one — SHALL list **no** node findings, SHALL set `currentNode`/`pointer` to the
  recorded node (`""` without a record) and SHALL be `ok` only when `completed`. The CLI
  prints `<id>: ARCHIVED — <outcome>`. A found state file SHALL always win; `--recompute`
  over a spec directory that is present SHALL still evaluate it; a bare id SHALL NOT
  consult the archive. The terminal record is a filtered **copy** of an agent-writable
  file and SHALL NOT be read back into routing or a gate. Before, normal cleanup made a
  delivered item read as `phase-selection` with the full process "missing".
- **Every `check` report carries the pointer** (issue-429). `pointer` is the node
  work-item state records, `""` when no state file was found. It sits beside
  `currentNode`, which under `--recompute` is the first node the artifacts leave unmet
  and can run ahead of the pointer. The `check` table under `--recompute` SHALL name the
  pointer on its `state:` line when the two differ. The Stop gate judges at the pointer;
  see § The Stop gate.
- **A gate that evaluated nothing SHALL NOT pass** (issue-238). Since the control-plane
  API answers a `repo` that does not resolve with a position-unknown report rather than an
  error — a checkout somebody cleaned up is expected state on that machine, see
  [control-plane](control-plane.md) — such a report carries no nodes, and therefore no
  *blocking* node. `the-loop check` SHALL fail it in **both** `--fail-on` modes, ahead of
  either rule, and SHALL say `UNREAD — <path> is not a directory` rather than render it as
  a work item with no phases. Otherwise a mistyped `--repo` would take `--fail-on block`,
  the automated-gate mode, straight to exit 0.

### The Stop gate (issue-429, issue-551)

> [decision-155](../decisions/decision-155.md) ·
> [session states and the watcher](interactive-sessions.md#session-states-and-the-watcher-issue-551)

The Stop gate refuses to let a session end its turn while agent work is owed. The
harness's Stop hook (`hooks/the-loop-gate.py`) is a clock: it asks, and the control-plane
service decides.

```mermaid
flowchart TD
  S[Session wants to end its turn] --> H[Stop hook]
  H -->|the-loop sessions stop-check| V{Service's verdict}
  H -.->|no usable answer| F[Fallback: the-loop check --recompute]
  V -->|allow| R[Record session.turn_ended with the reason]
  V -->|refuse: work-owed| C{Attempts left?}
  F -->|a block at or before the pointer| C
  F -->|otherwise| Q{Service answers a second, short ask?}
  Q -->|yes| V
  Q -->|no| E[Turn ends, nothing recorded]
  C -->|yes| B[Stop refused: node, unmet checks, command, three ways out]
  C -->|no| G[Stop allowed, recorded as gate-gave-up]
```

- WHEN a session tries to end its turn THEN the Stop hook SHALL run
  `the-loop sessions stop-check --work-item <ref>` for the work item named by
  `THE_LOOP_WORK_ITEM`. Without that variable the hook SHALL do nothing. It SHALL
  forward the harness's hook payload for Claude Code only, the one harness whose
  payload lists background tasks. No other harness's stdin is read.
- The service SHALL decide in this order, taking every verdict from the recomputed
  report of the outer loop and every node's owner from the graph definition:
  1. The pointer cannot be resolved: **allow**. The reason is `open-ask`,
     `declared-wait` or `background-work` when the session waits on one of them (the
     three excuses of rule 6, in that order), and `inconclusive` otherwise.
  2. The pointer is on a human-owned node: **allow**, reason `human-gate`. It is on a
     code node or a terminal node: **allow**, reason `complete`.
  3. An agent-owned node before the pointer reports `block`: **refuse**, naming that
     node (issue-429). A human-owned node before the pointer SHALL count as passed
     whatever it reports, because an approved gate recomputes as `wait` for good.
  4. The pointer's node reports `pass` or `skip`: **allow**, reason `exit-met`.
  5. The pointer's node reports `wait`: **allow**, reason `graph-wait`.
  6. The pointer's node reports `block`: **allow** WHEN the work item has an open ask
     that carries an ask id (`open-ask`; an ask recorded by an older version, with no
     id, excuses no stop), a declared wait made in this turn that has not lapsed
     (`declared-wait`), or background work the harness's payload lists as still running
     (`background-work`). Otherwise **refuse**, reason `work-owed`.
- Background work SHALL be read from the harness's payload, never from the session's
  word. Claude Code lists its running background tasks there. A harness that lists none
  (Codex, Cursor) leaves the session the declared wait, and the refusal says so.
- WHEN the service allows a stop THEN it SHALL record `session.turn_ended` with the
  node, the node's status and the reason. A refusal SHALL record nothing.
- WHEN the service refuses THEN its answer SHALL carry the node, the unmet checks'
  messages, the command that resumes the node and a fixed text
  (`cli/the_loop/prompts/stopcheck/`). The text names the node, the unmet checks, the
  command, the work item's ref and the three ways out: continue, `the-loop ask`, or
  `the-loop wait`. The hook SHALL add its attempt count and hand the text to the
  session in the harness's own protocol: Claude Code and Codex block the stop, Cursor
  submits it as a follow-up message.
- **The attempt cap stays in the hook**, so it holds when the service is down. The cap
  is `THE_LOOP_GATE_MAX_ATTEMPTS` (default 3), counted per checkout and work item and
  reset by an allowed stop. WHEN the cap's refusals are spent THEN the hook SHALL allow
  the next stop and SHALL report it with `stop-check --gave-up`, which records the
  turn's end with reason `gate-gave-up`. The watcher then covers the session.
- **Older CLI, or no service.** WHEN `stop-check` gives no usable answer (the verb is
  missing, the service is down or knows no live session for the ref, a timeout) THEN the
  hook SHALL judge `the-loop check --recompute` itself. It SHALL block on a `block` at or
  before the pointer, SHALL count a `wait` before the pointer as passed, and SHALL end
  the turn on a report that cannot say where the work item is. This path knows nothing
  of asks or waits and records no turn end.
- WHEN that fallback would end the turn THEN the hook SHALL ask the service once more,
  with a 5-second timeout, because the service may have been away for a moment only.
  WHEN the service answers THEN its verdict SHALL stand: an allow records the turn's
  end, and a refusal is handed to the session. WHEN it does not answer THEN the turn
  ends and nothing is recorded.
- **Whose work item.** `stop-check`, `turn-start` and `the-loop wait` SHALL act on the
  caller's own work item only. Two checks say so:
  - The CLI SHALL refuse a ref that differs from `THE_LOOP_WORK_ITEM`. It SHALL also
    refuse a shell that carries the daemon's instance variable (`THE_LOOP_INSTANCE`)
    and no `THE_LOOP_WORK_ITEM`, because the name was lost and every ref would pass.
    `stop-check` and `wait` exit 2 and send nothing. `turn-start` does nothing and
    exits 0.
  - The service SHALL answer only for a ref that has a live registered session.

  **What this does not guarantee.** The service authenticates no caller
  ([decision-059](../decisions/decision-059.md)), and the CLI's check reads only the
  caller's own environment. A shell with neither variable is let through, so that an
  operator can run the verbs by hand. So is a session of a daemon whose instance has
  no name, should it lose `THE_LOOP_WORK_ITEM`: such a daemon sets no instance
  variable. A local process that can reach the service can therefore name any work
  item that has a live session. This is a binding check, not a per-session credential.
- For a pull request's own session the service SHALL read the outer loop under the id
  that the pull request's ref names, in that session's checkout. It does not read the
  pull request's inner loop. That id has no outer loop there, so the pointer cannot be
  resolved and the stop is allowed by rule 1, with no node on record: as
  `inconclusive`, or as `open-ask`, `declared-wait` or `background-work` when the
  session waits on one. **Known limit:** the inner loop's node is not judged. The
  watcher never nudges such a session. A stop that ended `inconclusive` owes no notice
  either. A stop that ended for another reason, followed by an idle period past the
  threshold, gets the notice. A work item's own session is treated differently: a stop
  of it that rule 1 allowed as `inconclusive`, followed by an idle period past the
  threshold, gets the notice and no nudge
  ([interactive-sessions](interactive-sessions.md#session-states-and-the-watcher-issue-551)).
- A manager-role service SHALL serve `stop-check`, `turn-start`, `wait` and `ask` as a
  worker does: for its own sessions itself, and for a member's by forwarding the call.
- CI's `check --recompute`, which reads no pointer, stays the backstop.

## Design

[`docs/specs/issue-109/design.md`](../specs/issue-109/design.md) ·
[`decision-041`](../decisions/decision-041.md) ·
[`decision-042`](../decisions/decision-042.md) ·
[`reference/workflow.md`](../../skills/the-loop/reference/workflow.md) ·
[architecture](../architecture/architecture.md)

## History

| Work item | What changed | Links |
|-----------|--------------|-------|
| issue-579 | `import-handoff` stopped un-skipping declared skips for a missing heading (2026-12-17): a carried file that matches the record's `sha256` and misses a required section is kept, locked when approved in chat, recorded under `handoff.shapeFindings` and reported in one comment. A missing, unreadable, symlinked or hash-mismatched file still demotes. Before it, an off-template `design.md` re-opened `design` and `test-planning` after the developer had switched them off | [spec](../specs/issue-579/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/579) |
| issue-576 | One repository name on GitHub Enterprise (2026-12-15): a repository named with the host or without it resolves to the same `pr-loops/` folder in the graph verbs, `graph repos`, the daemon, `pr-spec-current`, `await-inner-loops` and the review scope. The short `<owner>/<repo>` is written to disk; a host-qualified folder from 21.2.1 is read where it is; two folders with state for one pull request are one loop and hold the gate. A name on another host is refused, `graph repos` included, which used to drop the host. `graph complete --pr` on a loop that has not started writes nothing and names `graph advance`. `graph pr-spec` reads no citation inside an HTML comment | [spec](../specs/issue-576/), [decision-166](../decisions/decision-166.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/576) |
| issue-568 | The `code-walkthrough` node (2026-12-12): an agent node before `reviewer-briefing` in both loops, a `phase-selection` row ticked by default, and the exit hook `walkthrough-current` on that node, on `reviewer-briefing` and on the human approval gate. A pull request's loop follows its work item for this node (`outer-loop` provenance). | [spec](../specs/issue-568/), [code walkthrough](code-walkthrough.md), [decision-162](../decisions/decision-162.md), [decision-163](../decisions/decision-163.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/568) |
| issue-557 | Quiz only (2026-11-30): the explainer page is gone and the quizzes stay. The `explainer` row is `quiz`, `spec-explainer` and `code-explainer` are `spec-quiz-write` and `code-quiz-write`, and the graph file's new `renamed` table translates the old names wherever state is read, so an item in flight keeps walking. The experiment rows and `explainerExperiments` are removed. Each quiz is its own page, committed under `quiz/` every time (`quiz-published`). A quiz with no questions routes around its gate on `micro`. The code quiz carries the spec questions as Part 1, and `code-quiz` puts a banner with a who-has-taken-it table in each delivering pull request's description, rebuilt from recorded state on every trigger | [spec](../specs/issue-557/), [decision-157](../decisions/decision-157.md), [decision-158](../decisions/decision-158.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/557) |
| issue-553 | An opt-in context pair before the spec chain (2026-11-24): `context-gathering` (agent, phase `context-gathering`, produces `current-state.md`) and the human `context-approval` gate sit between `import-handoff` and `brainstorming`, both off unless ticked at `phase-selection`. `import-handoff` now leads to `context-gathering`. Every later prompt's process-state block names the file when it exists. The handoff gains the stage `context-settled`, which enters at `context-approval` with that row ticked; a carried `current-state.md` that fails its check selects `context-gathering` | [spec](../specs/issue-553/), [decision-156](../decisions/decision-156.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/553) A gate that a handoff enters now classifies its subject even though the authoring node was skipped: before, such a gate (also `brainstorm-approval` for a *brainstorm settled* handoff, since issue-517) could not be approved and the work item escalated. |
| issue-551 | The Stop gate holds past an approved human gate, and a comment stopped grading the node (2026-11-20): the Stop hook asks `the-loop sessions stop-check` and the service decides from the graph, the open ask, the declared wait and the harness's background work; a human-owned node before the pointer counts as passed; an allowed stop is recorded as `session.turn_ended` with its reason, and a spent attempt cap as `gate-gave-up`. An inbound event reads an agent-owned node read-only unless a hook of its exit chain declared `reads_event`, so blocks and escalations come only from a claim. A claim's envelope carries `assignment` and `next` | [spec](../specs/issue-551/), [decision-155](../decisions/decision-155.md), [interactive-sessions](interactive-sessions.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/551) |
| issue-543 | PR-scoped specs (2026-11-19): the inner loop starts at `pr-spec`, its first and only skippable node, and `pr-spec-current` gates three places — leaving `pr-spec`, leaving `reviewer-briefing`, leaving the outer `implementation`. `the-loop graph pr-spec` (and `POST /api/v1/graph/pr-spec`) checks a delivery PR's PR spec online and writes `pr-spec.json` beside its inner state; the hook re-derives applicability and recomputes the chain digest offline, so a forged record or a changed chain blocks. Events `graph.pr_spec_recorded` and `graph.pr_spec_refused` | [spec](../specs/issue-543/), [decision-153](../decisions/decision-153.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/543) |
| issue-524 | A `pause` or `resume` stopped forgetting the loop (2026-10-27): each overwrote the control record, so a paused or resumed `review`/`contribute`/`do` item, and one armed onto an operator loop, answered "which loop" with the default. Those records now keep `armedBy` (the arming spawn command) and the selected `loop`, and `_loop_for_start` reads `armedBy` first. | [issue-524](https://github.com/MadaraUchiha-314/the-loop/issues/524) |
| issue-544 | Two opt-in explainer experiments at `phase-selection` (2026-11-18): unticked `explainer-slides` / `explainer-flashcards` rows under `explainer`, frozen as `explainerExperiments` only when the explainer runs, named in the prompt of the two explainer nodes; the `request-review` hook takes an optional `focus` (`with: {focus: <name>}`, text from the string catalog), set at `design-approval` to point the reviewer at `design.md` § Interfaces first | [spec](../specs/issue-544/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/544) |
| issue-536 | `phase-selection` offers the spec chain as one Claude doc (2026-11-17): a non-phase `claude-doc` row beside `claude-artifact` and ticked by default in its place (a handoff naming a spec-chain artifact keeps the artifact ticked). Both ticked resolves to the default. The signed reply freezes `claudeDoc` into `work-item-state.json` (written only when `true`), the decision record, the frozen graph and the archive's `selections`, and the outer loop's prompt carries one fixed line | [spec](../specs/issue-536/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/536) |
| issue-538 | The work item's session stopped being left uninformed about its pull-request sessions (2026-11-18): a work item sat at `implementation` after its last pull request merged, because nothing re-evaluated `await-inner-loops` when an inner loop finished and nothing told the work item's session. The dispatcher now pastes one notice per endpoint transition into the work item's session, and re-runs the outer exit chain after an inner loop finishes, only when the pointer is parked on a node that waits on inner loops | [spec](../specs/issue-538/), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/538) |
| issue-500 | `record-feedback` stopped repeating its own heading (2026-10-26): a gate approved twice on one day appended a second identical `### <date> — <outcome>`, which MD024 rejects, and issue-496's locked requirements had to be silenced by hand. The hook now suffixes a repeat `(2)`, `(3)`, … — a counter rather than a time or a comment id, because only a counter is unique by construction and needs no new input; the first recording reads as it always did | [spec](../specs/issue-500/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/500) |
| issue-498 | The phase-selection gate reads its reply with the control grammar (2026-10-23): `classify-phase-selection` releases only on a reply that opens with the execute keyword and opens no line with a different command (`parse_command` over the deployment's keywords, seeded as `controlKeywords`), so prose that mentions the keyword, or an ambiguous body the dispatcher now forwards, releases nothing. The checklist's help says to start the reply with the keyword | [spec](../specs/issue-498/), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/498) |
| issue-517 | A conversation can be handed off at the stage it reached (2026-10-21): a new node flag `requiresHandoff` (skipped `via: no-handoff` when state carries no `handoff`, never a checklist row) and a new first agent node `import-handoff`, so `phase-selection --selected-->` now leads to `import-handoff`, which leads to `brainstorming`. `Runtime.start` freezes the poller's record into state; the checklist unticks the phases before the record's `enter` and stamps `handoff: <url>` on those skips; the `import-handoff` hook checks each carried file and on a failure un-skips from its producing node up to `enter` (`handoffDemoted`). An approved-in-chat lock is recognised on re-entry by its recorded sha256 (`handoff.lockedSha256`); carried files reached through a symlink below the repository root fail; a claude.ai `spec-artifact` URL is adopted as `claudeArtifactUrl` at start. The phase-selection reply still authorizes the walk | [spec](../specs/issue-517/), [decision-150](../decisions/decision-150.md), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/517) |
| issue-494 | The brainstorm got a gate (2026-10-16): `brainstorming` passed on shape alone and went straight to `requirements-definition`, so the author's first reply on a brainstorm was the last it received. A human `brainstorm-approval` node now follows it with `requirements-approval`'s hooks — an indecisive comment waits, an approval locks `brainstorm.md`, changes-requested returns to `brainstorming` — and joins `spec-chain` and the checklist. `validate-artifacts` gained `absentOutcome:` (an unwritten brainstorm routes on `not-entered` around the gate) and `classify-feedback` gained `whenPresent:` (so `check --recompute` does not report that gate unmet) | [spec](../specs/issue-494/), [spec-workflow](spec-workflow.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/494) |
| issue-488 | The explainer and the two quizzes (2026-10-15): four skippable nodes — `spec-explainer` → `spec-quiz` after `design-approval`, `code-explainer` after `security-review`, `code-quiz` before `human-approval` — behind one ticked `explainer` setting row and skip set; `post-quiz-attestation` / `quiz-attested` hooks; the `comment-edits` integration op over GraphQL `userContentEdits`; the poller's tick detection and the webhook's `edited` rewrite into a delivery-only `quiz_attestation` doorbell; `not-offered` skips for nodes a frozen selection never listed; hardened in review: a quiz comment counts only when an authorized login (or Jira's service account) wrote it, every editor in its history must be authorized, ticks are deduplicated per tick, and `explainer-postdates-spec` enforces R5.6 at publish | [spec](../specs/issue-488/), [decision-143](../decisions/decision-143.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/488) |
| issue-475 | Jira joins the control plane (2026-10-06, PR 2): `jiraapi.JiraClient` on the pycontribs `jira` SDK (REST v3/ADF on Cloud, v2/wiki on Data Center, credentials read from env vars at call time, errors and SDK logs scrubbed), `JiraProvider` with GitHub's operations plus `transition` in the contract suite, a `jira` branch in `resolve()`, the `integrations.jira` block at config `0.12.0` with a migration from the stub (a stub with no `site` or `projects` is dropped whole, with a note — it could never pass the schema), and `the-loop doctor jira` | [spec](../specs/issue-475/), [decision-142](../decisions/decision-142.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/475) |
| issue-472 | The `phase-selection` comment is laid out to be skimmed (2026-10-06): a titled question and a quick start first, then the phases and the non-phase settings as two groups, a heading per question opened by an emoji of its own, each setting's default stated before its rows, and every explanation collapsed under `<details>`. The rows, and so the reply parser and the Slack mirror, are unchanged; the Slack digest unfolds `<details>` and draws a `<summary>` bold. With every section offered, the visible text drops from 989 to 554 words | [spec](../specs/issue-472/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/472) |
| issue-471 | `phase-selection` offers the spec chain as one Claude artifact (2026-10-06): a non-phase `claude-artifact` row, unticked, offered wherever the surface row is. The signed reply freezes `claudeArtifact` into `work-item-state.json`, the decision record, the frozen graph and the archive — `true` only when ticked and the work item resolves to the `claude` harness (or one the gate cannot know); a tick on another harness is *not applied* and the confirmation names it. The outer loop's graph-context block then carries one fixed line, and the skill carries the procedure. The files stay what every gate reads; an artifact comment never answers a gate. The Slack mirror keeps the row as a non-phase row | [spec](../specs/issue-471/), [spec-workflow](spec-workflow.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/471) |
| issue-452 | A completed work item stays completed after normal cleanup (2026-10-02): `core.graphs.check` answers a ref whose state file is not found from the portable record's `ended` stamp — `archived` with the outcome and the terminal record the closure kept, no node findings, `ok` only for `completed`; the CLI prints `ARCHIVED — <outcome>` (or that the detail is unavailable). Before, `check github:…#3` from the deployment directory after `keepCheckoutOnClose: false` cleanup reported `phase-selection`, `ok: false` and the full process missing | [spec](../specs/issue-452/), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/452) |
| issue-429 | The stop gate stops demanding a phase the work item never entered (2026-09-28): the `check` report carries `pointer` (the node work-item state records) beside `currentNode`, and `the-loop-gate.py` blocks only on the first unmet node at or before it — inconclusive when there is no position. Before, a work item parked at `phase-selection` with its selection recorded was told on every turn to write `design.md`, because `--recompute` places `currentNode` at the first node the artifacts leave unmet | [spec](../specs/issue-429/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/429) |
| issue-343 | Graphs of the operator's own (2026-09-23): the top-level `graphs` in the CLI config declares a YAML file, and `routing.control.commands` binds the commands that select it — a re-pointed `start`/`contribute`/`do`/`review`, or a new word that parses as `start` with a loop. The control record keeps the loop; `resolve_outer_loop` accepts a declared name and nothing else; a custom graph is compiled by the shipped compiler, held to `PHASE_VOCABULARY`, and may name the operator's `x-` hooks; a node's `command:` is grammar-checked in every graph and may name another plugin's slash command; attachments may be scoped with `loops`; `the-loop graph loops` lists and checks every loop | [spec](../specs/issue-343/), [decision-136](../decisions/decision-136.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/343) |
| issue-396 | `graph status` reads the state file the runtime wrote, and says which (2026-09-20, B7/O6 of the e2e run): every graph verb accepts a work-item **ref** and translates it to the daemon's `issue-<n>` directory (`core.graphs.work_item_id`, on `graphlink.spec_id_for`); the check report carries `statePath`/`stateFound` and the CLI prints a `state:` line, found or not; `graph status`/`check` with no `--repo` and a ref the working directory does not hold resolve the session's checkout through the session registry and say so (`repo: … (from the session registry)`). Before, `graph status github:…#1` addressed `docs/specs/github:…#1/` — never there — and reported the graph's start node in silence | [spec](../specs/issue-396/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/396) |
| issue-378 | The runtime publishes `phase.started` / `phase.completed` on the channel bus at every transition of every graph (2026-09-18), following the label rather than the node: `WorkItemState.phase` records the phase the walk is in, an approval node inherits its author node's phase, a force publishes nothing, `cleanup` starts its phase and completes none. Nothing about the graphs' YAML, the verdicts or the pointer changed | [spec](../specs/issue-378/), [decision-130](../decisions/decision-130.md), [channels](channels.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/378) |
| issue-370 (owner ruling) | A pull request armed as its **own** work item is recorded in its `pullRequests[]` too (2026-09-16), marked `self: true` and carrying no `stateDir` — the work item's own directory is the loop, so the derived inner-loop path would nest it inside itself. `the-loop review` and `the-loop contribute` are armed on a pull request, and the entity the-loop manages is a work item whatever represents it, so both relations a pull request can have to a work item live in one list and the marker says which | [spec](../specs/issue-370/), [PR #372](https://github.com/MadaraUchiha-314/the-loop/pull/372), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/370) |
| issue-370 | `pullRequests[]` got one writer (2026-09-16): `the-loop sessions link-pr`, run by the session that opened the pull request. The first event that routed for a pull request used to write there too, as `linkedBy: "event"` — so an `issue-<n>` branch in a fork, or a `fixes #<n>` in a body, added a row to a committed file for a pull request nobody on the work item had heard of. A row from before the change keeps its `"event"` provenance, read and never rewritten. The `linked-pulls` integration op went with it: a work-item review's scope is pre-filled from what the-loop recorded, then its `pr-loops/` state, and GitHub is not asked | [spec](../specs/issue-370/), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/370) |
| issue-368 | The work item's own file gained what the repository may know, and lost what it may not (2026-09-15): `sessionPerPr`, `model` and `effort` moved in from the portable record's now-retired `graph` section, `pullRequests[]` records each pull request delivering the item (ref, repository, number, url, inner-loop directory, upstream state, provenance), and the `session` block left — a harness conversation id is a handle to one machine, so `session: inherit` resolves through that machine's session registry and falls back to a fresh session seeded with the artifacts where there is none (CI). A legacy `session` block is ignored on read and dropped on the next save; it is never resumed | [spec](../specs/issue-368/), [decision-128](../decisions/decision-128.md), [cli](cli.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/368) |
| issue-365 (review) | `graph-state.json` became **`work-item-state.json`** (2026-09-14): the name was the narrowest true description of a file that had carried the surface, the session, the PR-session mode, the model and the effort for releases. Read under the old name, written under the new one, and the inner-loop scan globs both — a work item mid-flight keeps its pointer with no migration step. `the-loop graph repos` arrived with it: the **agent** declares which repositories the work item raises pull requests in, once the design and the task DAG say what the change spans, refused for a value that is not a repository path or is outside the instance's own `repositories` — and `await-inner-loops` reads it there | [spec](../specs/issue-365/), [decision-127](../decisions/decision-127.md), [spec-workflow](spec-workflow.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/365) |
| issue-365 | The six review-chain gates changed subject (2026-09-14): `validates: execution-log.md` became one `evidence/<record>.md` per node, `verification`'s kept gate points at `evidence/verification.md` (produced by no node, so never a planned absence), `design-critic-review` at `evidence/design-critic-review.md`, and the `log-entry` hook is gone from the registry and from all five shipped graphs. One file per gate, never one shared record: a gate must not be satisfiable by the round another node ran | [spec](../specs/issue-365/), [decision-126](../decisions/decision-126.md), [spec-workflow](spec-workflow.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/365) |
| issue-440 | `phase-selection` asks a third per-work-item question — which **harness** — as a `harness-<name>` section offered only when two or more declared harnesses can host a session (`harness.hosts_sessions`, derived from the adapter's `interactive_argv`). Resolved before the model and effort, which are then checked against it; frozen as `harness` beside them. The gate and the daemon now share one default-harness rule | [spec](../specs/issue-440/), [interactive-sessions](interactive-sessions.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/440) |
| issue-358 | `phase-selection` grew two more per-work-item questions — which **model**, and at what **effort** — resolved per section against what this work item's harness can actually run, and frozen beside `surface`/`sessionPerPr`. The spawn also moved to **after** the gate: `graphlink.on_arm` enters the graph when a work item is armed and reports whether the pointer parked on a human start node, and the dispatcher spawns nothing while it has | [spec](../specs/issue-358/), [decision-124](../decisions/decision-124.md), [interactive-sessions](interactive-sessions.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/358) |
| issue-352 | The graph stopped reading the harness config (2026-09-12): `build_runtime` takes the spec directory from the CLI config or `--spec-dir`, the phase label prefix is the constant `loop:`, the origin repository is the work item's ref or the checkout's `origin` remote, `repoInitialized` became `guestLoop` (a contribution or review keeps its spec tree out of git and posts its plan to the thread; the work item's own loops never do), `notify` reads roles from the node's `with:` only, and the operator's hooks come from `routing.graph.hooks` (`load_graph(declaration=…)`, `repoHooks` gone). Adoption (issue-193/201) is retired: no verb writes into `.the-loop/`. `workflow.phases` and its parity test are gone — the graph is the only phase list. The `stage` keys nodes declare are matched against the token-economy guidance's stage table, not against a `tokenEconomy` routing map — that block left the harness config too | [spec](../specs/issue-352/), [decision-123](../decisions/decision-123.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/352) |
| issue-281 | The gate became the locker (2026-08-25): `validate-artifacts` stopped demanding `locked: true` on any producing node — brainstorming, requirements-definition, design, test-planning, tasks-breakdown, and the contribution loop's scoped-plan gate shape only — and a new `lock-artifacts` hook on the approval nodes' exit chains (after `classify-feedback` and `record-feedback`) writes `status: approved` and merges the approving authors into `approvedBy` as a comment-preserving front-matter splice, verified after the write and failing closed. It consumes the classifier's verdict from the same chain run (never re-reading comments), skips on `changes-requested` or an absent artifact, and declares no outcome, so the classifier alone routes. This ends the double-ask the stacked layers produced: one human approval per gate, and no approval at all for nodes the graph gives no gate | [spec](../specs/issue-281/), [spec-workflow](spec-workflow.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/281) |
| issue-279 | A fifth shipped loop, `pdlc-review-loop` (2026-08-24): the-loop as a pull request's **reviewer**, never its author. Armed by a ninth control keyword (`the-loop review`) that — alone among the keywords — binds to the pull request itself rather than its linked ticket; gated by a `required: true` brief gate (`review-brief` posts a fill-in template, freezes an authorized reviewer's questions/angles/validations with provenance); each agent round answers the frozen brief in one self-marked comment; the `follow-up` gate reuses `classify-adhoc-reply`, so any authorized reply that is not "done" is another round. No `produces`, no `phase-selection`, no code changed by contract, and no adoption — the contribution loop's guest carve-out generalized to `GUEST_LOOPS` | [spec](../specs/issue-279/), [decision-101](../decisions/decision-101.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/279) |
| issue-273 | `phase-selection` stopped being routed around by default (2026-08-20): the ingress→graph coupling gated **every** graph action on `<specDir>/<id>/` already existing, so a work item minted as a plain ticket — no `/create-ticket`, no committed spec folder — had its graph declined at spawn (`graph.skipped`, `no-spec-dir`, twice) and its session walked into `requirements-definition` with the outer loop's one `required: true` node never having run: no checklist, no `the-loop execute`, no frozen graph, and nothing for `the-loop check` to attribute. `start` and `context` are now exempt (the directory is created by the work the gate holds back; `advance` and `clean` keep the check), and the read-before-spawn context of an unplaced work item renders its start node as `pending` — a block that names the gate and forbids beginning a phase before the node's assignment arrives, instead of the empty block that let the session start on its own | [spec](../specs/issue-273/), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/273) |
| issue-247 | The one hook that writes markdown into a checked-in artifact stopped writing markdown the project's own linter rejects (2026-08-16): `record-feedback`'s attribution gained trailing text (`**@handle** wrote:`), because emphasis alone on a line is precisely MD036's target — so every approval-with-comments had been leaving `design.md` and `testing-plan.md` failing `make lint`, and a session hand-editing the paper trail to unblock itself. A comment with an empty body now becomes one attribution line instead of a blank-line run (MD012). The reviewer's body stays verbatim, which is the other half of the rule: the harness fixes its own markdown and never a human's words, so a body that fails lint on its own merits is out of scope by decision rather than by omission | [spec](../specs/issue-247/), [decision-089](../decisions/decision-089.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/247) |
| issue-238 | A gate that read nothing stopped counting as a gate that passed: when `graph/check` began answering a non-resolving `repo` with a position-unknown report instead of raising, that report had no nodes and so no blocking node, and `the-loop check --fail-on block` — the automated-gate mode — would have exited 0 on a mistyped `--repo`. Both modes now refuse it ahead of either rule, and the row renders `UNREAD — <path> is not a directory` instead of `UNMET (at )` with nothing under it. Found by self-review of the control-plane fix, not by the fix's own tests | [spec](../specs/issue-238/), [control-plane](control-plane.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/238) |
| issue-260 | How many sessions a work item's pull requests get moved from the operator to the work item (2026-08-17): issue-258 gave the choice to `routing.tmux.sessionPerPr`, machine-wide — the same mistake issue-183 refused to make for `outer-loop-on-pull-request`, because one repository has both a one-repo bugfix and a three-repo migration and one daemon serves both. `phase-selection` now carries three rows (`pr-sessions-never` / `pr-sessions-cross-repository` / `pr-sessions-always`) with the deployment's configured value pre-ticked; exactly one ticked row is the choice, and none, several, an unreadable checklist or a token outside the vocabulary all resolve to that default. The resolved mode is frozen by the same signed `the-loop execute` into `work-item-state.json` and the portable record (`graph.sessionPerPr`), and routing reads it there per work item ahead of the config key. Nothing else moved: the three modes mean what decision-092 said, decision-088 D2's tree requirement is untouched, the schema is unchanged, and a work item with no frozen mode routes exactly as before | [spec](../specs/issue-260/), [decision-093](../decisions/decision-093.md), [routing](../config/cli/routing-options.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/260) |
| issue-225 | The ad-hoc loop (2026-08-14): a fourth shipped graph, `pdlc-adhoc-loop`, walked when a requester wants a tactical task done and no PDLC process run — armed by the new `do` control keyword (`routing.control.keywords.do`), driven by `/the-loop:do-task`. Three walkable nodes (`work` -> `review` -> `complete`, with `review` routing back to `work` on `more-work`) and deliberately no `goal-definition`, no `phase-selection`, no `produces`/`validate-artifacts`, no `skipSets` and no review chain — the issue-177/179 attribution invariant holding by construction, because nothing is skipped when the loop declares nothing to skip. A new `classify-adhoc-reply` hook inverts the review gate's default (any authorized reply that is not a declaration of completion is more work; the newest comment decides; self-authored and unauthorized text is never read), and `graph.model.resolve_outer_loop` becomes the single fail-closed decision point the three copied "contribution or default" comparisons used to be | [spec](../specs/issue-225/), [decision-083](../decisions/decision-083.md), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/225) |
| issue-199 | A contribution is not asked where its outer loop goes, and does not wait for a second command (2026-08-10): `pdlc-contribution-loop` joins somebody else's in-progress work item and owns no outer loop, so `phase-selection` omits the `outer-loop-on-pull-request` row for it, ignores the token if a reply carries it, confirms no surface, and freezes an **empty** one — *never asked*, not *default kept* — with the session prompt placing the work on the thread instead of naming an outer loop; and a spawn now evaluates a **human** start node once with the spawning event attached, so the goal that rode in with `the-loop contribute` moves the item to `phase-selection` on its own (agent start nodes and respawns evaluate nothing) | [spec](../specs/issue-199/), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/199) |
| issue-194 | Outbound hooks stopped being dead and silent (2026-08-10): a graph verb with no `--ref` had been handing the bare work-item id to the integrations, where every operation raised `malformed work item ref` — so nothing was posted, no label was set, and the command printed a clean answer. The ref is now **derived** from `ticketing.github` plus the `issue-<n>` id (a new `graph/refs.py`, the inverse of the ingress's `spec_id_for`, refusing anything that does not validate rather than guessing), and a best-effort hook that records an `error` while passing is reported as a warning line on the `NodeReport` plus a `graph.hook_degraded` event — without changing any node's verdict or edge. `graph force`/`graph skip` report a failed audit comment in their `warnings`; `_split_ref`'s error names both remedies; `sideeffects.py` resolves its integration at call time, so the seam every test patches finally applies to it | [spec](../specs/issue-194/), [cli](cli.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/194) |
| issue-193 | An unconfigured repository is adopted, and a guest still is not (2026-08-10): the four state-changing graph verbs (`complete`, `advance`, `force`, `skip`) write the-loop's built-in default harness config into a repository carrying none, before the runtime is built — so `repoInitialized` is true on the very run that adopted it — while `check`/`status`/`show` write nothing, and `pdlc-contribution-loop` adopts nothing at all, keeping issue-185's spec-tree exclusion and thread publishing pointed at the repositories they were written for | [spec](../specs/issue-193/), [decision-073](../decisions/decision-073.md), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/193) |
| issue-188 | Opt-in phases, and the design critic round (2026-08-10): a second node marker, `optIn: true` — the mirror of `skippable`, implying it (same vocabulary, same `on: skipped` edge, same provenance) but **off unless an authorized human ticks it** at `phase-selection`; `required`×`optIn` and an opt-in `skipSets` member refused at compile time; a node `description` rendered beside its checklist row; selections recorded as `optIns` in `work-item-state.json` (`graph.opt_ins_selected`), filtered through the compiled graph on every read, carried into the frozen graph per node, and named in the confirmation comment; an unselected opt-in node routed around and reported by `check` as *not selected* — never as a declaration, never as a pass — which also leaves every pre-issue-188 work item unblocked; the outer loop ships one such phase, `design-critic-review`, between `design` and `test-planning` | [spec](../specs/issue-188/), [decision-071](../decisions/decision-071.md), [review-loop](review-loop.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/188) |
| issue-186 | A terminal `cleanup` node in both work-item-level loops (2026-08-10): the-loop enters it — via `Runtime.cleanup`, a sibling of `start` rather than a `force` — immediately before releasing a work item's local resources, so the teardown carries a `loop:cleanup` label and an execution-log checkpoint. No inbound edge (`complete` stays terminal), none in `pdlc-pr-loop`, and the one graph action exempt from the start requirement | [spec](../specs/issue-186/), [interactive-sessions](interactive-sessions.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/186) |
| issue-185 | The contribution loop (2026-08-09): a third shipped graph, `pdlc-contribution-loop`, walked when the-loop is invited into an existing, in-progress work item as a contributor — armed by the new `contribute` control keyword (a spawn-arming sibling of `start`, `routing.control.keywords.contribute`); a required `goal-definition` gate (`post-goal-request`/`classify-goal` hooks) that refuses to start until an authorized human states a goal and success criteria, frozen into work-item state with provenance; one lightweight `contribution.md` artifact (bundled template) in place of the four-file spec chain; verification gating on every criterion checkbox being met; `GraphState.loop` recording which loop a state walks, resolved state-first everywhere with non-shipped names failing closed to the default | [spec](../specs/issue-185/), [decision-070](../decisions/decision-070.md), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/185) |
| issue-183 | Multi-repo topology named (2026-08-09): the outer loop runs in the repository the ticket was created in and each contributing repository gets one PR and one inner loop, whose state is qualified by repository (`pr-loops/<owner>__<repo>/pr-<n>/`) with the origin repo's shipped path unchanged; repository names are validated at the path boundary, never sanitized; a qualified cross-repo closing reference now routes to its work item; `execution-log.md` front matter takes `repos:` and `await-inner-loops` holds `implementation` until each declared repository has a finished loop (blocking on a malformed entry); the surface the OUTER loop is collaborated on became a **per-work-item** choice at `phase-selection` (one extra checklist row, frozen by the same signed reply; default: the work item itself), deliberately not a config key anywhere, with the inner loop not configurable at all; graph verbs and the API gained `--pr-repo`/`prRepo` | [spec](../specs/issue-183/), [decision-069](../decisions/decision-069.md), [spec-workflow](spec-workflow.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/183) |
| issue-179 | Every phase is selectable (2026-08-08): the outer loop's skip vocabulary widened from the spec chain to **every node it walks** except `phase-selection` (which keeps `required: true` and is now the whole floor — the loop cannot walk past the act of choosing) and the terminals; `security-review` and `human-approval` traded their `required` markers to become declarable; ten new `on: skipped` edges and a second shipped set, `review-chain`, beside a `spec-chain` that now includes `test-planning`; `validate-artifacts` gained `onlyWhenSkipped:` so a *kept* gate keeps a subject — `verification` gates the execution log's `Verification results` when the plan was declared away, and blocks until it is written; the `phase-selection` checklist says what an empty protected list means | [spec](../specs/issue-179/), [decision-068](../decisions/decision-068.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/179) |
| issue-177 | Declared skips (2026-08-08): `skippable: true` fixes the vocabulary in the shipped graph (spec-chain nodes only; compile-refused on `required` nodes, on missing `skipped` edges, and on `skipSets` members outside it); the outer loop gained a first human node `phase-selection` where the-loop posts a phase checklist, the user ticks it in place, and an authorized `the-loop execute` (a `routing.control` command) freezes the selection — the resolved graph landing in both `work-item-state.json` and the portable session record (the audited `graph skip` verb is the same declaration from a shell); the runtime routes around declared nodes without running their hooks and `check` reports them as *skipped by declaration* with provenance — never a pass; a forged declaration on a protected node is inert and surfaced; later gates treat a skipped author's absent artifact as planned; `deliver-assignment` announces a human gate instead of telling the session to claim it | [spec](../specs/issue-177/), [decision-067](../decisions/decision-067.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/177) |
| issue-174 | `capability-docs` gates two sections of the execution log instead of one — `## Documentation` joins `## Capability docs`, so a work item cannot complete having left the README or the docs site describing the process it replaced. No new node, no hook or runtime change; the inner loop gates neither | [spec](../specs/issue-174/), [decision-066](../decisions/decision-066.md), [documentation](documentation.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/174) |
| issue-172 | The process became two named loops (2026-08-07): `pdlc.yaml` renamed to `pdlc-work-item-loop.yaml` (unchanged content, plus the `await-inner-loops` gate on `implementation`), and `pdlc-pr-loop.yaml` added — one inner loop per PR, run in that PR's own session with state under `docs/specs/<id>/pr-loops/pr-<n>/`, merge driving it to `complete` as an audited force. Graph verbs gained `--pr`; P5 parity asserts over both loops; `deliver-assignment` makes the graph the initiator — entering an agent node pushes its assignment into the bound session | [spec](../specs/issue-172/), [decision-065](../decisions/decision-065.md), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/172) |
| issue-167 | Six gates stopped reporting success without running: `validate-artifacts` gained `validates:` for an artifact a node asserts against but did not author, so the six review-chain nodes gate their sections of the shared `execution-log.md`; a content gate that resolves no artifact now blocks (not retriable) instead of skipping; the bundled execution-log template gained the `Capability docs` section `capability-docs` had always demanded; P5 asserts all three against the shipped graph | [spec](../specs/issue-167/), [decision-063](../decisions/decision-063.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/167) |
| issue-163 | Testing became two nodes: `test-planning` produces `testing-plan.md` before the task DAG that references it, `verification` re-gates the same artifact after implementation and before the review chain; a `skip` stopped short-circuiting a chain, which is what had left `implementation` parking at `no_edge` | [spec](../specs/issue-163/), [decision-060](../decisions/decision-060.md), [testing-and-contracts](testing-and-contracts.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/163) |
| issue-156 | Process runner removed; tmux is the only runner (2026-08-05): every spawn is tmux-hosted, so "every spawn enters the graph" no longer needs a per-runner qualifier, and the gate-session binding's `runner` is always `"tmux"` | [spec](../specs/issue-156/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/156) |
| issue-148 | The graph went from observer to authority: `the-loop graph complete` (the node-completion claim — idempotent, node-named, never a verdict), `GraphContext` resolved read-only before every delivery and spawn, the `$graph_context` prompt block, consult-first ordering at human gates (no consume-only routes), `resolve_session` gained its caller (`graph.gate_session`), tmux spawns finally enter the graph, two-writer state locking, and P4 phase parity — `pdlc.yaml` defines the sequence, the prose renders it | [spec](../specs/issue-148/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/148) |
| issue-124 | `produces` names an artifact rather than a filename: `\|`-separated alternatives, one resolver shared by every hook that reads them, ambiguity fails closed, malformed entries fail at compile; `enforces-boundaries-from` resolves `upstream` the same way, which turned a security gate that had been silently skipping for every bug work item into one that runs; graph ↔ manifest ↔ template parity is now a test | [spec](../specs/issue-124/), [decision-045](../decisions/decision-045.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/124) |
| issue-123 | The daemon stopped taking `specDir` from the operator's machine: `routing.graph.specDir` defaults to unset, so the work item's own `workflow.specDir` wins (reversed in issue-352: the CLI reads no harness config and the key is gone; `docs/specs` is the convention); the gate and the runtime resolve one value; the checkout's ownership is proved before its config is read; an escaping value is refused; and the skip is recorded as `graph.skipped` instead of a debug line | [spec](../specs/issue-123/), [decision-044](../decisions/decision-044.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/123) |
| issue-113 | Wired the ingress to the graph: `Runtime.start()`, the `GraphLink` seam in the shared dispatcher, `HookContext.event` finally written, the `routing.graph` config block, and the chain-outcome fix that lets a passing gate's verdict reach its edges | [spec](../specs/issue-113/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/113) |
| issue-109 | Established the capability: the two-concept graph (node + hook), the `HookResult` contract, the shipped PDLC graph, ten hooks, configurable integration transports, `the-loop check`/`graph`, and the forced-transition escape hatch | [spec](../specs/issue-109/), [decision-041](../decisions/decision-041.md), [decision-042](../decisions/decision-042.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/109) |
