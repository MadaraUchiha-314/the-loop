# Capabilities — the-loop

The **organized view of the specs** (issue-25): one living doc per capability, each the
single source of truth for that capability's *current* behaviour, with history rows
tracing every behaviour back to the raw specs (`docs/specs/<id>/`) and decisions that
produced it. Product-feature and architecture shaped capabilities are both valid; the
taxonomy evolves through PR-review feedback. Affected docs are updated **in the same
PR** as the work item that changes behaviour (a ready-to-ship gate item).

| Capability | What it covers |
|------------|----------------|
| [spec-workflow](spec-workflow.md) | The (brainstorm →) requirements → design → testing plan → tasks → implementation → verification loop, phase state machine, commands. |
| [process-graph](process-graph.md) | The same loop made executable: nodes, entry/exit hooks, declared edges, the human gate, the Stop gate, and the forced-transition escape hatch. |
| [lifecycle-hooks](lifecycle-hooks.md) | The operator's code at the moments a work item's delivery turns — start, session launch, wait, phase change, end — asked before the-loop acts; local or remote executors, declared in the CLI config. |
| [review-loop](review-loop.md) | Self and critic review rounds before a human: the procedure, and how a configured critic harness is actually invoked. |
| [capability-docs](capability-docs.md) | This layer itself: the organized view of specs and its fold-in gate. |
| [distribution](distribution.md) | Shipping the-loop as a Claude Code and Cursor plugin from one repo. |
| [cli](cli.md) | The `the-loop` Python CLI companion and its commands. |
| [control-plane](control-plane.md) | The core → API → clients layering: the HTTP API service, the service-routed CLI, the MCP endpoint, and the statically-hostable UI. |
| [sdk](sdk.md) | the-loop as a component of somebody else's Python service: the importable capability surface, the mountable router, and the environment contract. |
| [webhook-triggers](webhook-triggers.md) | GitHub webhook receiver and event → session routing. |
| [interactive-sessions](interactive-sessions.md) | tmux-hosted harness sessions humans can watch/steer live (local, SSH, browser), and the watcher that nudges an idle one and then tells a person. |
| [instances](instances.md) | Several instances of the-loop on one repository: a named, scoped CLI config, the address token, the locked instance — and a manager that serves the whole fleet through the same surface. |
| [standing-sessions](standing-sessions.md) | Named, long-lived sessions that belong to no work item — the ones the-loop keeps for itself, addressed by name on the control plane and in Slack. |
| [observability](observability.md) | Structured JSONL event log of the CLI's actions and the `events` query command. |
| [gateway](gateway.md) | One ingress process for many instances: the webhooks, one Slack Socket Mode connection per app and the pollers in one process that stores every event on its work item's subject before acknowledging and fans it out to each consuming instance's queue; instances pull their own queue; no instance auth in this release. |
| [channels](channels.md) | Every channel a peer on one event bus — subscribe, publish by grant, render natively — with GitHub as the ledger every event is recorded on. |
| [self-diagnosis](self-diagnosis.md) | the-loop filing redacted issues for its own failures: event-log detection, an isolated diagnosis agent, never-armed issue creation (opt-in, default off). |
| [testing-and-contracts](testing-and-contracts.md) | The testing plan and the verification node (test-type matrix, environment, committed evidence), Gherkin scenario docstrings, the queryable scenario view, contract-first APIs. |
| [design-artifacts](design-artifacts.md) | UI/UX design artifacts (Figma / HTML prototypes) in the design phase. |
| [release-publishing](release-publishing.md) | Automatic semantic releases and PyPI publishing of the CLI. |
| [documentation](documentation.md) | The docs site: its information architecture, the authored-not-generated rule, and the docs↔code parity test. |
| [token-economy](token-economy.md) | Token/cost-reduction guidance (thinking effort and verbosity by stage, disclosure, sub-agents, compaction, telemetry); advisory, never configured, never at the expense of rigor. |
| [writing-style](writing-style.md) | How the artifacts a human reads are written: the `the-loop:writing` skill, the document spine, the diagram-first rule and the formal-language carve-out. No length limits. |
| [code-walkthrough](code-walkthrough.md) | One page per work item that walks a reviewer through the changed code: the CLI extracts declarations, settings, callers, callees and tests and renders the page; an agent writes only the explanations. A node, a gate and a turn-end check keep it in step with the code, and it carries the reviewer briefing. |
| [prompts-and-strings](prompts-and-strings.md) | Every prompt sent to an agent as a Markdown file under `cli/the_loop/prompts/`; human-facing messages from one JSON string catalog (`strings/en.json`) with a locale fallback. |

Related views: [`docs/architecture/architecture.md`](../architecture/architecture.md)
(how it's built) · [`docs/decisions/decisions.md`](../decisions/decisions.md) (why) ·
[`docs/specs/`](../specs/) (per-work-item history).
