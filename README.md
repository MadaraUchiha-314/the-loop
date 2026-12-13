<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/the-loop-logo-dark.svg">
    <img alt="the-loop — three brush circles, each left open where the hand lifted" src="docs/assets/the-loop-logo-light.svg" width="168">
  </picture>
</p>

# the-loop

**The loop for everything!** — an opinionated product-development lifecycle, shipped as an
**executable process graph** and a daemon that runs it. Nodes are the steps of the PDLC,
hooks are the checks and side effects at their boundaries, and declared edges route on hook
outcomes. Prose describes a process; here the graph *is* the process — so the phase label
on a ticket, the gate on an artifact and the assignment an agent receives all come from one
declaration rather than from someone remembering.

The `the-loop` CLI turns ticket and pull-request activity into agent sessions and drives
each of them through that graph. Claude Code, Cursor and Codex instruction surfaces are how an agent picks up
the operating model — one delivery surface, not the product.

**[Read the documentation](https://madarauchiha-314.github.io/the-loop/)** — everything
below in full: install, quickstart, the CLI command by command, every config option, and
the developer docs.

## Five loops

The PDLC is **five** graphs, all shipped inside the CLI as package data
([`cli/the_loop/graph/`](cli/the_loop/graph/)):

- **`pdlc-work-item-loop`** — the **outer** loop. One work item, from a fuzzy idea to a
  closed ticket.
- **`pdlc-pr-loop`** — the **inner** loop. One pull request delivering that work item,
  running in its own session, through the component-scoped subset: implementation →
  verification → the same review chain → the PR's own human gate.
- **`pdlc-contribution-loop`** — the **contribution** loop. the-loop invited *into* an
  existing, in-progress issue or PR as a contributor (comment `the-loop contribute`):
  it refuses to start until an authorized human states a **goal and success criteria**,
  plans in one lightweight `contribution.md` instead of the four-file spec chain, and
  its verification gate holds until every stated criterion is met.
- **`pdlc-adhoc-loop`** — the **ad-hoc** loop, and the smallest of them. A tactical task
  that runs **no PDLC process at all** (comment `the-loop do`, optionally with the
  instruction on the same line): `work → review → complete`, no spec chain, no
  phase-selection gate, no artifact gates, no review chain. The ticket is the
  instruction; any reply that is not a "we're done" is more work; the item ends when you
  say so or close it. Walkthrough:
  [quickstart § ad-hoc tasks](https://madarauchiha-314.github.io/the-loop/guide/quickstart#ad-hoc-tasks).
- **`pdlc-review-loop`** — the **review** loop. the-loop as a pull request's
  **reviewer**, never its author (comment `the-loop review` on the PR — or on the work
  item, for one review across every PR delivering it): it refuses to start until an
  authorized reviewer states a **brief** — the questions to answer, the angles to
  examine, the validations to run (the-loop posts the fill-in template if the arming
  comment didn't carry one; on a work item it also asks which PRs are in scope,
  pre-filled with the ones it detects) — then reviews round after round, follow-up
  after follow-up, until the reviewer says done. It changes **no code**: findings are
  comments on the thread, and a finding worth fixing becomes a new work item.

The first two meet at exactly **one seam**. The outer `implementation` node waits at
`await-inner-loops` until every inner loop that was started reaches `complete`; then
verification runs across all the PRs. A work item delivered by a single session starts no
inner loops and passes that gate vacuously.

**And they run in named places.** The outer loop runs in the repository the **ticket was
created in**, which is where the work item's one spec chain lives. A work item that needs
code in three repositories raises three pull requests — one per repository, each walking
its own inner loop — and none in the origin repository unless code lands there too.
Where the outer loop's artifacts are *iterated* is the work item's own choice, ticked at
`phase-selection` alongside the phases: the **work item** itself (the default, Jira-style)
or a **pull request** in that repository. No config key anywhere — one project has both a
one-repo bugfix and a three-repo migration. A pull request's own loop is never
configurable: it runs on its pull request.

![the-loop's two loops. A ticket is opened, then the spec chain — optional
brainstorm.md, requirements.md or bugfix.md, design.md, testing-plan.md, tasks.md — is
iterated with feedback at its human approval gate, which locks each artifact on the human's one approval. Below it the
outer pdlc-work-item-loop runs implementation, verification across all PRs, the review
chain (self, critic and security review, evidence, capability docs, reviewer briefing), a
human approval, then complete and learn. Below that the inner pdlc-pr-loop runs one per
pull request in its own session, column-aligned with the outer loop and starting at
implementation: implementation, verification of this component, self, critic and security
review with the reviewer briefing, the PR's human review, then complete. Two dashed arrows
join them — the outer implementation starts one inner loop per PR, and await-inner-loops
holds the work item there until every inner loop it started
reaches complete](docs/assets/the-loop-workflow.svg)

*Drawn with [Excalidraw](https://excalidraw.com). Both the
[SVG](docs/assets/the-loop-workflow.svg) (which embeds the scene) and the
[`.excalidraw` source](docs/assets/the-loop-workflow.excalidraw) can be dropped into
excalidraw.com to edit.*

The work item's position is tracked by a `loop:<phase>` label on the ticket, with the fine
detail — current node, attempts, declared skips — in its `work-item-state.json`:

```text
not-started → brainstorming (optional) → requirements-definition → design → test-planning
  → tasks-breakdown → implementation → verification → needs-review → complete
```

An opt-in `context-gathering` phase can come first: tick it at `phase-selection` and the
agent records how the affected code works today in `current-state.md`, for its author to
approve, before any spec is written.

## The artifact chain

A work item is a chain of documents, each **derived from the one before it**. An
artifact with a human approval gate is iterated with the feedback that gate records,
and the gate **locks** it (`status: approved`) on the human's one approval — only then
is the next one written. The one artifact with no gate (the task DAG) advances on
shape alone. They live in `docs/specs/<id>/`, in the
[Kiro](https://kiro.dev/docs/specs/) spirit:

| Artifact | What it settles |
|----------|-----------------|
| `current-state.md` *(opt-in)* | How the affected part of the system works **today**, with questions and answers. It describes; it proposes nothing. Every later phase reads it first |
| `brainstorm.md` *(optional)* | A scratchpad for a fuzzy idea: problem, options, open questions. Skip it when the work is already clear |
| `requirements.md` (or `bugfix.md`) | User stories and **EARS** acceptance criteria, plus a threat-model-lite **Security considerations** section |
| `design.md` | Architecture, components, data models, error handling, and a **Security design** section answering every abuse case above |
| `testing-plan.md` | **How the work item will be proved**: which kinds of testing apply and which are `n/a` *with a reason*, the verification environment, the evidence to capture. Written *before* the task DAG that references its rows, reviewed together with the design, and completed at the `verification` node — one file, written once as a plan and once as a record |
| `tasks.md` | A DAG of small, verifiable tasks; each names the requirement it satisfies and the testing-plan row that proves it |

Evidence is committed under `docs/specs/<id>/evidence/` — a link to a CI run that expires
is not evidence.

**Understanding is checked, not assumed** (issue-488, issue-557). Unless its author
unticks the `quiz` row, a work item gets a **spec quiz** before any code is generated and
a **code quiz** before review is requested. Each quiz is one self-contained page, committed
to the branch so anyone with access to the repository can open it. The author answers a
quiz with one tick on the-loop's comment, which counts only when GitHub names an authorized
user as the one who ticked it. The code quiz is for every reviewer too: it is announced at
the top of the pull request with a table of who has taken it, and a reviewer adds
themselves by replying `the-loop quiz-taken`, which gates nothing.

## The CLI

An extensible Python CLI (in [`cli/`](cli/), one runtime dependency) that both **drives**
the graph and lets you **inspect** it:

```bash
pip install the-loopy-one

the-loop start              # bring up every service the CLI config enables — the
                            # control-plane service (+ /mcp), the webhook receiver,
                            # the poller — each detached, each reported per service
the-loop status             # per-service liveness + the poller's last cycle (exit 0/1)
the-loop restart --with-upgrade  # bounce everything, upgrading the CLI in between
the-loop sessions list      # the work-item record: its session, and one endpoint per PR
the-loop standing say supervisor --text "what has not moved today?"
                            # the sessions the-loop keeps for ITSELF: no work item, no
                            # ticket to comment on — addressed by name, from here or Slack
the-loop events --follow    # the structured trail of every routing and dispatch decision
the-loop channels poll      # the Slack-bot channel, a peer on the event bus: read thread replies —
                            # each mirrored onto its work item, delivered to its session; long
                            # text reaches the phone as a digest (the ask first), never cut mid-sentence
the-loop channels listen    # …or over Socket Mode: replies, Approve / Execute / Do / Start buttons, and the /the-loop
                            # slash command (start a work item, a standing session, status,
                            # upgrade) — see docs/guide/slack.md for every mode of interaction

the-loop graph status <id|ref>        # where a work item sits in the outer loop, and which
                                      # work-item-state.json said so (a ref resolves the session's checkout)
the-loop graph status <id> --pr <n>   # …and where a PR sits in its inner loop
the-loop graph status <id> --pr <n> --pr-repo owner/repo   # …in another repository
the-loop graph complete <id>          # the node-completion claim: the graph verdicts, not the claim
the-loop check <work-item>            # evaluate every node against the artifacts (pure; CI-safe)
the-loop walkthrough build <id>       # the code walkthrough: one page of the changed declarations,
                                      # who uses them, what they call and their tests
```

The graph **assigns as well as judges**: entering a node pushes that node's assignment —
where the item stands, what to produce, the exact claim command — into the session bound to
that loop. A session's own claim gets the next node's assignment in its answer.

**A session never goes idle unnoticed** (issue-551). The Stop gate refuses to let a
session end its turn while agent work is owed. If a session goes idle anyway, a watcher
nudges it, and then tells a person once. A session can wait on CI with `the-loop wait`,
and can ask a question that takes a stated default at a deadline
(`the-loop ask --default … --after …`). See
[interactive sessions](https://madarauchiha-314.github.io/the-loop/capabilities/interactive-sessions).

Full reference: **[the-loop CLI](https://madarauchiha-314.github.io/the-loop/cli/)** ·
[installation](https://madarauchiha-314.github.io/the-loop/cli/installation) ·
[getting started](https://madarauchiha-314.github.io/the-loop/cli/getting-started) ·
[concepts](https://madarauchiha-314.github.io/the-loop/cli/concepts) ·
[every command](https://madarauchiha-314.github.io/the-loop/cli/commands/) ·
[every config option](https://madarauchiha-314.github.io/the-loop/config/).

## The SDK

The same package is importable, so the control plane can live **inside a Python service you
already run** rather than in a process of its own:

```python
from fastapi import Depends, FastAPI
from the_loop.sdk import TheLoop

loop = TheLoop(config_path="/etc/the-loop/cli-config.yaml")

app = FastAPI()
loop.mount(app, prefix="/the-loop", dependencies=[Depends(verify_caller)])
```

That mounts every `/api/v1` operation `the-loop start` serves — the *same* router, so the
embedded and standalone surfaces cannot drift — plus the MCP endpoint, under your prefix,
behind your auth and middleware, in your process. The capabilities are also callable with no
HTTP in the way (`loop.work_items.list()`, `loop.graph.check(repo, "issue-42")`), and
`loop.check_environment()` tells you at startup which external binaries your configuration
needs and whether they are there.

Full reference: **[the Python SDK](https://madarauchiha-314.github.io/the-loop/sdk/)** ·
[embedding in FastAPI](https://madarauchiha-314.github.io/the-loop/sdk/embedding) ·
[environment expectations](https://madarauchiha-314.github.io/the-loop/sdk/environment) ·
[API reference](https://madarauchiha-314.github.io/the-loop/sdk/reference).

## The agent plugins

The operating model reaches an agent as a plugin — the same `SKILL.md` across harnesses,
following the [Agent Skills](https://agentskills.io) standard. Installed from GitHub; no
bespoke marketplace.

```bash
the-loop install                       # the CLI's own installer, for Claude Code
```

```text
/plugin marketplace add MadaraUchiha-314/the-loop     # or, in a Claude Code session
/plugin install the-loop@the-loop
```

Cursor (≥ 2.5) resolves the plugin from `.cursor-plugin/` — `/add-plugin` with this
repository's URL. `/the-loop:work-on <ticket>` runs the whole loop; the granular commands
run it a step at a time.

Details: [installation](https://madarauchiha-314.github.io/the-loop/guide/installation) ·
[quickstart](https://madarauchiha-314.github.io/the-loop/guide/quickstart) ·
[command reference](https://madarauchiha-314.github.io/the-loop/reference/commands).

## What the loop insists on

Every work item has a ticket and a spec chain approved phase by phase. Reviews — self, then
critic, then security — run **before** a human is asked for anything, and a work item can
opt in to one more: a critic reading the **completed design** before anything is derived from
it. Tests come first,
evidence is committed, and every human decision leaves a paper trail on the ticket or PR.
Capability docs and the user-facing documentation, this README included, are updated **in
the same PR** as the change that made them wrong. Commits follow Conventional Commits, and
the same tooling runs locally and in CI.

The full list, and the reasoning behind each item, is in
[what is the-loop?](https://madarauchiha-314.github.io/the-loop/guide/what-is-the-loop) and
the [operating model](https://madarauchiha-314.github.io/the-loop/operating-model/) — whose
source of truth is the bundled skill, [`skills/the-loop/SKILL.md`](skills/the-loop/SKILL.md).

## Working on the-loop

the-loop dogfoods its own rules: the same checks run locally and in CI.

```bash
make install-dev             # ruff, pyright, pytest, pre-commit, jsonschema, pyyaml, the CLI
pre-commit install           # run the gates on every commit
make check                   # ruff (lint+format) · pyright · schema validation · pytest
pre-commit run --all-files   # exactly what CI runs
```

See [contributing](https://madarauchiha-314.github.io/the-loop/contributing) and
[`CLAUDE.md`](CLAUDE.md) — working in this repository means running the loop on it.

## Feedback

All feedback goes through GitHub issues on this repository. And — fittingly — the-loop uses
the-loop to improve itself.

## License

MIT — see [LICENSE](LICENSE).

## Codex

Install the official Codex CLI, then run `the-loop install codex --scope project`
to prepare the-loop's instructions, its Stop hook and its turn-start hook. Review and
trust both hooks with Codex `/hooks`. To make Codex the daemon's default:

```yaml
harnesses:
  - name: codex
    default: true
    args: [--sandbox, workspace-write]
```

Choose approval and sandbox flags for your environment. Codex supports work-item
hosting, resume by conversation id, critic reviews, MCP delegation, token usage,
and the Harness trace. See [Codex session behavior](docs/capabilities/interactive-sessions.md#codex-hosting-issue-449).
