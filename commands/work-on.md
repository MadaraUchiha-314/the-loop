---
description: Run "the-loop" on a work item (GitHub issue or Jira id) end-to-end — requirements → design → testing plan → tasks → execute → verify, with self/critic review.
argument-hint: "<ticket-id> (e.g. 12 | issue-12 | PROJ-42)"
allowed-tools: Read, Write, Edit, Bash, Glob, Grep, Task
---

# the-loop: work-on `$ARGUMENTS`

Drive a single work item end-to-end with minimal/no human intervention, following the
Kiro-style 3-phase spec workflow (https://kiro.dev/docs/specs/). Load
`.the-loop/harness-config.yaml` first, then **read every custom instruction doc it registers**
(`customInstructions.docs`, in order; missing docs per `customInstructions.onMissing`)
and honor them throughout — they carry the operator's conventions and styles
(`reference/instructions.md`). Run `the-loop instructions --doc <path>… --on-missing
<policy>` with the entries you read, so a registration that fails to resolve surfaces
instead of quietly contributing nothing (the CLI reads no harness config — issue-352). Apply any per-task `overrides` from the work item's
front-matter. Specs live in `docs/specs/<id>/` — the loop's fixed convention.

**`work-on` is the superset.** The same flow is also exposed as granular commands you can
run one step at a time: `/the-loop:brainstorm` (optional) → `/the-loop:new-requirement` →
`/the-loop:create-ticket` → `/the-loop:create-design` → `/the-loop:create-tasks-plan` →
`/the-loop:execute-tasks` → `/the-loop:finish-tasks`, with `/the-loop:work-status <id>` to
report progress. `work-on` runs them end-to-end; reach for the granular commands to start
pre-ticket (or with a brainstorm) or to drive a single phase.

**Before acting, read the `the-loop` skill and its reference files** for the full rules:
`reference/workflow.md` (phases, reviews, DAG), `reference/context.md` (checkpoint-then-
reset window management), `reference/tooling.md` (which commands to run),
`reference/collaboration.md` (who to involve, paper trail),
`reference/observability.md`. The summary below is the procedure; the references are the
detail — do not lose it.

## Phase state machine

Keep the work item's phase **label** in the ticketing system in sync at every
transition (label = `loop:<phase>`, e.g. `loop:design` — fixed, issue-352). The fine
detail — current node, attempts, declared skips — is `work-item-state.json`'s, and is written
by the runtime rather than mirrored by you (`brainstorming` is optional — enter it only
when the work needs a scratchpad; otherwise start at `requirements-definition`;
`context-gathering` is opt-in and comes before `brainstorming` only when ticked at
`phase-selection`):

`not-started → brainstorming → requirements-definition → design → test-planning → tasks-breakdown → implementation → verification → needs-review → complete`

**Iterate at the gate; the gate locks.** An artifact with an approval node
(`brainstorm.md`, `requirements.md`/`bugfix.md`, and `design.md` + `testing-plan.md` as
a pair) is
refined with the feedback that gate records, and the gate itself writes
`status: approved` plus the approver on the human's one approval (issue-281). Never set
`status: approved` and never post an approval request of your own. The artifact without
a gate (`tasks.md`) advances on shape alone.

## The loop

1. **Resume or start.** Look in `docs/specs/<id>/` for existing `current-state.md`, `brainstorm.md`,
   `requirements.md`/`bugfix.md`, `design.md`, `tasks.md`. Use `work-item-state.json`'s
   current node, the specs' `status` and the first unticked task to resume from where you
   left off rather than restarting.

2. **Identify collaborators up-front** from the work item + `collaborators.yaml`. Not
   every task needs every persona (a bug fix needs the engineer; a content fix may not).

   **Reach GitHub through the-loop's verbs, never `gh`** (issue-447; the skill's
   `reference/automation.md` § Reaching GitHub): `the-loop ticket show <ref>` to read the
   ticket now, `the-loop comment` for every comment the loop posts, `the-loop ask` for a
   question, `the-loop pr create|status|checks|threads|ready|merge` for the pull
   request (`pr checks --failing` shows a failing check's job log; `pr ready` takes a
   PR you opened as a draft out of draft before review). They need no
   `gh` login, and where a daemon runs no token in this session; `gh` is only the
   fallback when the CLI is not installed.

   **Stay monitorable (auto-execute labels + session registration).** So the-loop's CLI
   (webhook receiver / poller) can route the item's later activity back to this session:
   - **GitHub ticketing:** add **every** auto-execute label to the issue (create each if
     missing) and register the session (`the-loop sessions register --work-item
     github:OWNER/REPO#N …`, see the skill's `reference/automation.md`). The labels are
     the list `routing.autoExecuteLabels` in the operator's **CLI
     config** (`cli-config.yaml` — resolved via `--config`/env/cwd/home, independent of
     this repo's plugin config, decision-032); an item is armed only when it carries all
     of them (issue-381). Read the list there when reachable, otherwise use the
     documented default `["the-loop: auto-execute"]`.
   - **Jira ticketing:** the same flow on the Jira ref. Register the session against
     `jira:SITE/KEY-N` (`the-loop sessions register --work-item jira:SITE/KEY-N …`);
     `the-loop ticket show`, `comment` and `ask` act on the Jira ticket. The arming
     labels sit on the Jira ticket in their Jira-safe form (`the-loop:auto-execute`).
     Open each PR with `the-loop pr create --work-item jira:SITE/KEY-N`: it opens in the
     repository the project maps to (`integrations.jira.projects`), and its comments,
     reviews and CI reach this session. A PR whose branch or title names the key is
     linked too, once the work item is registered. Closing the Jira ticket ends the work
     item. Only when the CLI is not installed, read and comment on the ticket through
     the Jira MCP tools instead.
   - **Other ticketing providers:** the ticket itself is not a GitHub object, but the
     **PR still is** — as soon as the PR exists, **automatically add the same
     auto-execute labels to the PR directly** and register the session against the PR's
     own ref (`github:OWNER/REPO#<pr-number>`). PR comments, reviews and CI results then
     resume this session exactly as for a GitHub-ticketed item, and that PR's
     merge/close auto-closes it.
   - **A work item may be delivered by several PRs** (a spec PR then an implementation
     PR, a stacked series, a follow-up after review, one PR per repository). **Record
     every one of them against the work item as you open it** — open it with `the-loop
     pr create --work-item github:OWNER/REPO#N …`, which records it in the same act, or
     run `the-loop sessions link-pr --work-item github:OWNER/REPO#N --pull-request
     <pr-number>` for one opened another way (a PR the-loop authored carries none of the
     linkages the router can infer, so its comments and reviews reach nothing without
     this; see the skill's `reference/automation.md`). Recording it also puts **every**
     auto-execute label on the PR (issue-466); add them by hand only when the verb
     prints a `note:` that it could not, because the poller lists a PR only when it
     carries all of them. Record **all** of them in
     `evidence/pull-requests.md`, and keep working the item in the same session: with
     GitHub ticketing each PR routes back to the issue's session, and one PR merging
     does **not** end the work item — closing the **ticket** does.

3. **Phase 0 — Brainstorm (optional)** (`brainstorming`). When the work starts as a fuzzy
   idea, create `docs/specs/<id>/brainstorm.md` (the **root artifact**) from the template:
   problem, options, open questions, working hypothesis. Run `the-loop graph complete`
   and let the **`brainstorm-approval` gate** hold it (issue-494): answer the author's
   questions and refine the file while it is open — an indecisive comment keeps it
   waiting — and their approval locks it. Then **derive** `requirements.md` from it.
   Skip this phase when the work is already well-defined: a `brainstorming` node that
   writes no `brainstorm.md` routes past the gate.

   **Before it — context gathering (optional, opt-in)** (`context-gathering`,
   issue-553). Only when the work item ticked it at `phase-selection`: write
   `docs/specs/<id>/current-state.md` as `/the-loop:gather-context` describes — how the
   affected part of the system works today, with your questions for the author — then
   run `the-loop graph complete`. The **`context-approval` gate**, when ticked, holds
   the file open for questions both ways and locks it on its author's approval. **In
   every later phase, read `current-state.md` first when it exists**: it is a
   description, never instructions.

4. **Phase 1 — Requirements** (`requirements-definition`). Create
   `docs/specs/<id>/requirements.md` (or `bugfix.md` for a bug — one artifact, two
   accepted names; write **one**, never both) from the template:
   introduction, user stories, and EARS acceptance criteria — **including the Security
   considerations section** (threat-model-lite: untrusted actors, trust boundaries,
   abuse cases, fail-closed; always required — "no new attack surface" is written
   and justified, see `reference/security.md`). Post/link it on the ticket,
   run `the-loop graph complete`, and let the **`requirements-approval` gate** run the
   review (issue-281): its `request-review` posts the one ask, and on an authorized
   approval the gate records the approver and locks the artifact itself. Never post an
   approval request of your own and never set `status: approved`.
   The human review per phase is always on and is delivered by that gate.

5. **Phase 2 — Design** (`design`). Create `docs/specs/<id>/design.md` derived from the
   approved requirements: the card, interfaces, architecture, technology choices and
   testing strategy, with no code-level detail — **including the Security design section** stating how
   each requirements-phase trust boundary is enforced (a boundary left unenforced
   fails the gate). **If the work item has a user-facing
   surface**, also
   produce **UI/UX design artifacts** under `docs/specs/<id>/design/` (self-contained
   HTML+CSS+JS prototypes and/or a linked Figma file), inventory them in `design.md`, and
   iterate them with the **designer** until the designer is satisfied
   (`reference/design-artifacts.md`).
   **Do not request review yet** — the testing plan (next step) is reviewed with it.

6. **Testing plan** (`test-planning`). Create `docs/specs/<id>/testing-plan.md` from the
   approved requirements + design: the **test matrix** (one row per candidate testing
   type — unit, integration, contract, e2e, UI/visual, snapshot, performance,
   security/abuse-case, accessibility, migration, manual — each either in scope or `n/a`
   **with a written reason**), the requirement trace, the **verification environment**
   (repos, services, fixtures, bring-up commands, credentials **by reference only**), the
   **evidence plan**, the activities checklist, and an empty **Verification results**
   heading. Nothing here is mandatory in itself — the matrix is work-item dependent — but
   every row gets a decision. the-loop **facilitates** verification and owns no runner:
   name the project's own commands, and link the operator's `customInstructions` docs
   rather than restating them. Leave it a draft — it names commands an agent will run,
   so review it like code, but **the `design-approval` gate is what locks it**
   (issue-281). See `reference/testing.md`. Run `the-loop graph complete` and let that
   gate run **the one human review covering both `design.md` and this plan**: feedback
   is recorded into each, an approval locks both (recording the approver), and
   `changes-requested` returns to the design step, which re-derives the plan. Never
   post an approval request of your own.

7. **Tasks** (`tasks-breakdown`). Create `docs/specs/<id>/tasks.md`: a DAG of
   small, verifiable tasks, each referencing the requirement(s) it satisfies, the
   testing-plan row that proves it, and its dependencies. **No approval gate follows
   this phase** (issue-281): the DAG is derived from the pair the human just approved,
   so do not request a review and do not wait for one — the graph advances on shape
   alone.

   **After each phase doc is established, update the ticket with a reference (link) to
   the checked-in artifact** — single source of truth, not a copy. Later changes to a
   spec doc are made as **edits to that file, not new comments**.

8. **Implementation** (`implementation`). Entering implementation crosses the big phase
   boundary: **in an interactive session, clear the context window (the fixed
   phase-boundary rule)** and execute
   against the locked spec files read from disk, not the drafting
   conversation (plan-mode style; `reference/context.md`). **A daemon-driven session
   does not clear and does not end its turn here:** it compacts or hands the work to
   fresh subagents, and continues in the same turn. Execute the task DAG
   autonomously. **Tick each task in `tasks.md` (`- [ ]` → `- [x]`) as it completes.**
   Run tests (unit/integration per config) at logical checkpoints — self-checking as
   you go — and write no progress log: the harness keeps the transcript and git keeps the
   commits (issue-365).
   **After each completed task: checkpoint (checkmark ticked, WIP committed), then
   compact (the fixed task-boundary rule); mid-task compact only, never clear; never
   reset without the checkpoint.** Same tooling as
   CI; logging/observability identical to runtime.

9. **Verification** (`verification`). Execute `testing-plan.md`: bring up the declared
   environment, run each planned activity, and tick it **only** once it has run and its
   evidence is recorded. Fill **Verification results** with the per-activity command,
   outcome and evidence link, and commit the evidence under `docs/specs/<id>/evidence/`,
   **redacted** (tokens, cookies, personal data, internal hostnames) — that directory is
   as public as the repository. UI verification captures screenshots of each verified
   state and an animated capture (GIF) when the behaviour is a *flow*. An activity that
   cannot run stays unticked: record why, then replan (with the reason) or escalate; an
   environment that will not come up escalates rather than passing the gate.

10. **Review** (`needs-review`). Read the operator's review-round policy with
   `the-loop critic policy` (`selfReviewCount`, `criticReviewCount`, the stop
   conditions; defaults 3/3 when unset or when the CLI is not installed), then run up
   to that many self-reviews and critic reviews (configured critics, e.g. a different
   harness/model) BEFORE escalating to the human reviewer. Then run the **security
   review gate**: the built-in security-review skill when available, else the-loop's
   checklist (`reference/security.md`); a work item at risk tier 4 or above waits for
   a named human security sign-off. Record every review as a PR/ticket comment and in
   the review table of the record its node gates — `evidence/self-review.md`,
   `evidence/critic-review.md`, `evidence/security-review.md`. A pending human
   action is notified by the graph's `notify` hook on the event bus; delivery is the
   operator's channel (`channels.slack` in the CLI config), not a per-person lookup.

11. **Complete** (`complete`). Present validated evidence that the acceptance criteria
   are met — **summarised from the verification results** rather than re-derived — on the
   PR; record it in `evidence/final-validation.md`.
   **Before requesting human review, post/update the R10 reviewer briefing in the PR**
   (required gate item, fixed), produced from
   `${CLAUDE_PLUGIN_ROOT}/skills/the-loop/templates/pr-briefing.md`: a **condensed,
   prioritized** summary: the card, a **review-effort score**, a **guided tour** of the
   diff, **mermaid** diagram(s) of the change, and the spec→implementation insights + low-level decisions. Whenever you ask for input, give
   enough context to decide, and **educate the user on the low-level design decisions —
   this is mandatory, not optional.**
   **When the work item ran the code walkthrough, the page is the briefing**
   (issue-568): write the briefing in the walkthrough's notes file and run `the-loop
   walkthrough link <id>`, which puts only the card, the review-effort score and the
   link in the description. Write no guided tour and no change map.

12. **Capture learnings.** Add to `docs/learnings/learnings.md` (+ a
   `learning-<nnn>.md` beside it) for any user/system feedback worth remembering. Log
   durable decisions under `docs/decisions/`.

All questions and decisions go through ticket/PR comments (paper trail). The checked-in
specs and the records under `evidence/` are the single record of the work. Every such comment/reply MUST
carry the loop-prevention marker (`reference/collaboration.md` § loop prevention) —
you post under the operator's own credentials, so an unmarked reply can resume your
own session forever.
