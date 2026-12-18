## v21.5.1 (2026-12-18)

### Fix

- **issue-579**: import-handoff keeps declared skips on a shape finding (#581)

## v21.5.0 (2026-12-18)

### Feat

- **issue-578**: Spec approved handoff stage skips every approval gate (#580)

## v21.4.0 (2026-12-16)

### Feat

- trigger release

## v21.3.1 (2026-12-16)

### Fix

- **issue-569**: serialise and harden the shared clone (#573)

## v21.3.0 (2026-12-16)

### Feat

- **issue-574**: link a scenario to a failure-mode register row (#575)

## v21.2.1 (2026-12-13)

### Fix

- **issue-570**: trust the repository root of a worktree spawn (#572)

## v21.2.0 (2026-12-13)

### Feat

- **issue-568**: spec chain for the code walkthrough (#571)

## v21.1.0 (2026-12-08)

### Feat

- trigger release

## v21.0.3 (2026-12-05)

### Fix

- **issue-564**: a respawn re-prepares a missing checkout instead of stalling at the trust prompt (#565)

## v21.0.2 (2026-12-05)

### Fix

- **issue-562**: post a pull request's events in its work item's declared room (#563)

## v21.0.1 (2026-12-04)

### Fix

- **issue-560**: a collaborator grant reaches every pull request bound to its work item (#561)

## v21.0.0 (2026-12-01)

### BREAKING CHANGE

- /the-loop:explain is now /the-loop:quiz; the explainer,
explainer-slides and explainer-flashcards rows are replaced by one quiz row
(explainer is still read as quiz); evidence/spec-explainer.md and
evidence/explainer.md are now evidence/spec-quiz.md and evidence/code-quiz.md.

### Feat

- **issue-557**: quiz only — standalone quizzes and a visible code quiz (#558)

## v20.19.1 (2026-11-24)

### Fix

- **issue-555**: channel records use asterisk emphasis so a recorded approval passes MD049 (#556)

## v20.19.0 (2026-11-24)

### Feat

- **issue-553**: spec chain — a context-gathering phase (#554)

## v20.18.0 (2026-11-21)

### Feat

- trigger release

## v20.17.0 (2026-11-20)

## v20.16.0 (2026-11-20)

### Feat

- **issue-543**: scoped spec per pull request of a multi-PR work item (#546)

## v20.15.0 (2026-11-19)

### Feat

- **issue-540**: prompts as Markdown files, application strings in one JSON catalog (#541)

## v20.14.0 (2026-11-18)

### Feat

- **issue-538**: tell the work item's session what happens to its pull-request sessions (#539)

## v20.13.0 (2026-11-17)

### Feat

- **issue-536**: publish the spec chain as a Claude doc (#537)

## v20.12.0 (2026-11-17)

### Feat

- **issue-533**: opt-in session credentials, never on argv (#535)

## v20.11.1 (2026-11-17)

### Fix

- **issue-532**: graph notifications on a gateway consumer post through the gateway first time (#534)

## v20.11.0 (2026-10-29)

### Feat

- **issue-529**: Slack kickoff offers Do or Start (#530)

## v20.10.3 (2026-10-27)

### Fix

- **issue-524**: the CI gate never tells a review session to heal a check (#527)

## v20.10.2 (2026-10-27)

### Fix

- **issue-500**: record-feedback suffixes a repeated review heading (#526)

## v20.10.1 (2026-10-23)

### Fix

- **issue-498**: a control keyword must open the comment; an ambiguous body is conversation (#523)

## v20.10.0 (2026-10-23)

### Feat

- **issue-519**: outbound Slack through the gateway, loud failure without it (#522)

## v20.9.0 (2026-10-22)

### Feat

- **issue-517**: hand a conversation to the-loop from any surface (#518)

## v20.8.0 (2026-10-21)

### Feat

- **issue-514**: split /init into /init, /init-cli and /init-gateway (#515)

## v20.7.0 (2026-10-20)

### Feat

- **issue-511**: de-clutter the control plane UI (#513)

## v20.6.0 (2026-10-20)

### Feat

- **issue-510**: pre-tick the phase-selection checklist's defaults (#512)

## v20.5.1 (2026-10-20)

### Fix

- **issue-507**: answer a Slack mention in the thread it came from (#508)

## v20.5.0 (2026-10-20)

### Feat

- **issue-505**: the gateway learns a work item's collaboration channel (#506)

## v20.4.0 (2026-10-20)

### Feat

- **issue-503**: read.mode: gateway — a gateway consumer that never opens Socket Mode (#504)

## v20.3.0 (2026-10-19)

### Feat

- **issue-496**: the-loop gateway — one ingress, many instances (#499)

## v20.2.1 (2026-10-17)

### Fix

- **issue-494**: gate the brainstorm on its author's approval (#495)

## v20.2.0 (2026-10-16)

### Feat

- **issue-490**: render mermaid diagrams on the docs site (#491)

## v20.1.0 (2026-10-15)

### Feat

- **issue-488**: explainer, spec quiz and code quiz (#489)

## v20.0.0 (2026-10-13)

### BREAKING CHANGE

- spawned sessions no longer receive any variable from
env.file. List non-secret names a session needs in env.sessionPassthrough.
`ask`, `comment`, `ticket` and `pr` in a daemon-spawned session now fail when
no service is running instead of running in-process. Panes spawned by an
earlier version keep the token in their argv (and in the tmux server's, when
one of those spawns started it) until relaunched: run
`the-loop sessions restart --all`, then `tmux kill-server` once no session
needs keeping, and rotate any token that was exposed.

### Feat

- **issue-482**: spawned sessions never receive a secret (#486)

## v19.28.0 (2026-10-07)

### Feat

- **issue-475**: Jira PR linkage, ticket verbs, /init onboarding and skill text (#480)
- **issue-475**: Jira ingress — JQL poller, webhook doorbell, Jira allow-list (#479)
- **issue-475**: Jira ledger, Jira channel, ADF/wiki format and Jira-safe labels (#478)
- **issue-475**: Jira control-plane integration (client, provider, config 0.12.0) (#477)
- **issue-475**: Jira as a first-class work-item source and update channel (#476)

## v19.27.0 (2026-10-06)

### Feat

- **issue-472**: lay the phase-selection comment out to be skimmed (#474)

## v19.26.0 (2026-10-06)

### Feat

- **issue-471**: offer the spec chain as one Claude artifact at phase-selection (#473)

## v19.25.0 (2026-10-06)

### Feat

- **issue-462**: CI monitoring and self-healing for a pull request's checks (#470)

## v19.24.0 (2026-10-06)

### Feat

- **issue-464**: create the Slack app from one click, named by its operator (#469)

## v19.23.0 (2026-10-06)

### Feat

- **issue-465**: `the-loop pr ready` takes a draft pull request out of draft (#468)

## v19.22.2 (2026-10-06)

### Fix

- **issue-466**: a linked pull request carries every arming label (#467)

## v19.22.1 (2026-10-03)

### Fix

- **release**: recover from the orphan v19.22.0 tag and push release refs atomically (#461)
- **issue-452**: a completed work item stays completed after normal cleanup (#459)

## v19.22.0 (2026-10-03)

### Feat

- **issue-453**: a parked work item is owned by the instance that accepted it (#457)

## v19.21.0 (2026-10-02)

### Feat

- **issue-451**: a default model per harness in cli-config.yaml (#456)

## v19.20.0 (2026-10-02)

### Feat

- **issue-449**: codex CLI harness — hosting adapter, trust pre-seed, critic one-shot (#450)

## v19.19.0 (2026-09-30)

### Feat

- **issue-447**: the coding harness reaches GitHub through the-loop's verbs, never through gh (#448)

## v19.18.0 (2026-09-30)

### Feat

- **issue-442**: the daemon reaches GitHub through PyGithub, never through `gh` (#446)

## v19.17.0 (2026-09-30)

### Feat

- **issue-440**: pick the harness at phase-selection beside model and effort (#445)

## v19.16.0 (2026-09-30)

### Feat

- print the-loop version on start and status

## v19.15.0 (2026-09-30)

### Feat

- **issue-374**: a manager instance — one control plane over many instances of the-loop (#436)

## v19.14.1 (2026-09-29)

### Fix

- **issue-433**: the hooks[] loader accepts the bare `on` key and never raises on its own refusal (#434)

## v19.14.0 (2026-09-29)

### Feat

- **issue-344**: lifecycle hooks — seven typed points a hook may change, local or over JSON-RPC (#432)

## v19.13.2 (2026-09-28)

### Fix

- **issue-426**: a work-item session is launched without Claude Code's question menu (#431)

## v19.13.1 (2026-09-28)

### Fix

- **issue-429**: the stop gate never demands a node the work item has not entered (#430)

## v19.13.0 (2026-09-28)

### Feat

- **issue-343**: an operator can bring their own graphs and bind commands to them (#425)

## v19.12.4 (2026-09-22)

### Fix

- **issue-422**: the suite stops writing into the checked-in `.the-loop/` (#424)

## v19.12.3 (2026-09-22)

### Fix

- **issue-409**: an event no channel took is queued, retried and counted (#423)

## v19.12.2 (2026-09-22)

### Fix

- **issue-412**: the spawn-argv tests stop reading the machine they run on, and `make test` runs CI's command (#421)

## v19.12.1 (2026-09-21)

### Fix

- **issue-419**: one Verbose switch over the whole trace, defaulting to quiet (#420)

## v19.12.0 (2026-09-21)

### Feat

- **issue-416**: multi-modal messages reach the session — the loop fetches and forwards, never parses (#418)

## v19.11.0 (2026-09-21)

### Feat

- **issue-415**: the onboarding covers what people install the-loop for (#417)

## v19.10.1 (2026-09-21)

### Fix

- **issue-413**: the listener finds a second Socket Mode consumer itself (#414)

## v19.10.0 (2026-09-21)

### Feat

- **issue-410**: running sessions can be rolled onto a refreshed environment (#411)

## v19.9.2 (2026-09-21)

### Fix

- **issue-407**: the release folds the refreshed uv.lock into the bump commit (#408)

## v19.9.1 (2026-09-21)

### Fix

- **issue-405**: the typed selection grammar reads the phases only, and the close path waits for the session's endgame (#406)

## v19.9.0 (2026-09-21)

### Feat

- **issue-398**: the Ensō logo — chosen, in ten colourways, and adopted across README, docs site, PyPI, dashboard and Slack (#403)

## v19.8.3 (2026-09-20)

### Fix

- **slack**: resolve the 2026-09-20 e2e Slack findings (N1-N3, O7, O9) (#402)

## v19.8.2 (2026-09-20)

### Fix

- **issue-396**: `graph status` reads the state file the runtime wrote, and says which (#401)

## v19.8.1 (2026-09-20)

### Fix

- **issue-395**: the hosted ingress set follows the config — `read.mode: off` stops the listener without a restart (#400)

## v19.8.0 (2026-09-20)

### Feat

- **issue-397**: confirm a room at its declaration, add `help public`, pin the first-line rule (#399)

## v19.7.0 (2026-09-20)

### Feat

- implement fixes and feature updates for better slack integration (#394)

## v19.6.1 (2026-09-19)

### Fix

- **issue-391**: shorten the two Slack shortcut names under the 24-character limit (#392)

## v19.6.0 (2026-09-19)

### Feat

- **issue-389**: a Slack room reaches the-loop only when addressed, and can hand it context, decisions and collaborators (#390)

## v19.5.0 (2026-09-18)

### Feat

- **issue-382**: the poll clocks are this machine's, not the repository's (#384)

## v19.4.0 (2026-09-18)

### Feat

- **issue-381**: a work item is armed by a set of labels, every one of which must be present (#383)

## v19.3.0 (2026-09-18)

### Feat

- **issue-378**: a work item's whole life is told to every channel, and Slack can begin one (#380)

## v19.2.1 (2026-09-18)

### Fix

- **issue-377**: every session is launched with the arguments the operator declared (#379)

## v19.2.0 (2026-09-17)

### Feat

- **issue-375**: a work item names the room it is worked in (#376)

## v19.1.0 (2026-09-16)

### Feat

- **issue-371**: every comment the-loop finishes with is acknowledged on the comment (#373)

## v19.0.0 (2026-09-16)

### Feat

- **issue-370**: a pull request is tracked because the-loop recorded it, never because GitHub guessed (#372)

## v18.0.0 (2026-09-15)

### Feat

- **issue-368**: one rule for where a work item's attributes live (#369)

## v17.1.0 (2026-09-15)

### Feat

- **issue-362**: a DM is a channel like any other — subscribe, diagnose, reconcile (#367)

## v17.0.0 (2026-09-14)

### BREAKING CHANGE

- the work-item artifact contract no longer includes
`execution-log.md`. Existing logs are left exactly where they are — they are the
operator's record of work already done, so `/the-loop:upgrade-the-loop` reports
them as no longer read and never deletes one. A work item in flight keeps
walking; its next gate blocks naming the `evidence/<file>.md` to write.
- the per-work-item state file is `work-item-state.json`. Anything
outside the-loop that read `graph-state.json` by name must follow; inside it, the
old name is still read and every reader goes through the constant.

### Feat

- **issue-365**: retire the execution log; each gate keeps one record under evidence/ (#366)

## v16.0.1 (2026-09-14)

### Fix

- **issue-360**: the cursor adapter's model flag is `--model`, the spelling cursor-agent parses (#361)

## v16.0.0 (2026-09-14)

### BREAKING CHANGE

- an armed work item no longer has a tmux session until its first
human gate is answered. It is followed with `the-loop check`; `sessions list`
shows nothing for it until it spawns.

### Feat

- **issue-358**: per-work-item model and effort choice, and spawning after the gate (#359)

## v15.0.0 (2026-09-12)

### BREAKING CHANGE

- `the-loop` ignores `.the-loop/harness-config.yaml`. Critics and
graph hooks must be declared in the CLI config (`critics[]`,
`routing.graph.hooks`); `routing.graph.repoHooks` is removed; `scenarios` and
`instructions` take their inputs as flags. Harness config 0.3.0, CLI config 0.9.0.
- a harness config carrying any of the nine blocks no longer validates;
run /the-loop:upgrade-the-loop. No value migrates anywhere.
- a harness config carrying repository, tooling, hooks, observability
or reviews no longer validates; run /the-loop:upgrade-the-loop. The review-round
policy is read from the CLI config's `reviews` (defaults 3/3/true/true when absent).
- a harness config carrying `workflow` no longer validates; run
/the-loop:upgrade-the-loop. Specs, capability docs and learnings are read from
docs/specs, docs/capabilities and docs/learnings only.

### Feat

- **issue-352**: the CLI stops reading harness-config.yaml; the file is the agent's alone (#353)

## v14.1.0 (2026-09-11)

### Feat

- **issue-349**: a Slack kickoff asks which repository, with the declared set as options (#351)

## v14.0.0 (2026-09-11)

### BREAKING CHANGE

- `polling.sources[].repos` is removed at config version 0.8.0.
`the-loop migrate-config` moves every github source's list up, adds
`channels.slack.kickoff.repo` to it, and leaves that key in place as the
channel's default target; an un-migrated config refuses to start, naming the key
and the command. An empty or unset `repositories` bounds nothing — 13.12.0's
behaviour for the receiver — and is warned about at start; failing closed there
would stop every webhook-only instance on upgrade (decision-121 D4).

### Feat

- **issue-348**: one top-level `repositories` bounds every ingress, and the webhook receiver gains the bound it never had (#350)

## v13.12.0 (2026-09-11)

### Feat

- **issue-341**: a Slack kickoff names its own repository, resolved against the repositories the-loop already polls (#347)

## v13.11.1 (2026-09-11)

### Fix

- **issue-339**: one configuration resolves to one state root, and health reports on what it hosts (#346)

## v13.11.0 (2026-09-11)

### Feat

- **issue-338**: long text reaches Slack as a structural digest — the ask first, choices numbered, code and traces as pointers, cut at a sentence — instead of a mid-sentence cut (#345)

## v13.10.0 (2026-09-11)

### Feat

- **issue-337**: Execute and Start buttons on the Slack messages that expect the keyword, the press outcome on the message, and a `channels status` that says how (#342)

## v13.9.0 (2026-09-10)

### Feat

- **issue-334**: drive the loop from Slack — a /the-loop slash command, the app manifest, and the Slack integration guide (#336)

## v13.8.0 (2026-09-09)

### Feat

- **issue-332**: a closed poll-only work item leaves the board by itself — ledger-only records are reconciled lazily (#335)

## v13.7.1 (2026-09-09)

### Fix

- **issue-331**: a poll source's bare OWNER/REPO is on the resolved GitHub host, so closure reconciliation owns what listing polled (#333)

## v13.7.0 (2026-09-09)

### Feat

- **closure**: record a closed work item as ended and demote it on the board (#330)

## v13.6.0 (2026-09-09)

### Feat

- **issue-327**: Control Plane UI 3.0 — the dashboard rebuilt on the prototype's design system (#328)

## v13.5.0 (2026-09-08)

### Feat

- **issue-325**: the Slack channel acknowledges an accepted reply with a reaction on the reply itself (#326)

## v13.4.0 (2026-09-08)

### Feat

- **issue-322**: an instance of the-loop is named and scoped to its own work items (#324)

## v13.3.1 (2026-09-08)

### Fix

- **issue-321**: a channel's gate answer is read through the dispatcher's coupling and never hidden from the gate (#323)

## v13.3.0 (2026-09-04)

### Feat

- **issue-318**: the CLI loads the env file the CLI config names, at start (#320)

## v13.2.0 (2026-09-03)

### Feat

- **issue-317**: the work item's channel conversation opens when the work item starts (#319)

## v13.1.1 (2026-09-02)

### Fix

- **issue-315**: one repository's failure is that repository's — the poller keeps polling the rest (#316)

## v13.1.0 (2026-09-02)

### Feat

- **issue-312**: the Slack thread is the work item's — one root, opened once, every event a reply (#314)

## v13.0.1 (2026-09-02)

### Fix

- **issue-311**: every link and every gh call names the GitHub it is on (#313)

## v13.0.0 (2026-09-02)

### BREAKING CHANGE

- CLI config version 0.7.0. Identity is declared once —
each routing.authorizedUsers entry is a person (a GitHub login, or a
mapping of channel name to id); channels.slack.authorizedUsers is removed
and channels.slack.events is renamed channels.slack.subscribe. A config
still declaring either is refused at load; `the-loop migrate-config`
moves both.

### Feat

- **issue-309**: one event bus, many channels, one ledger (#310)

## v12.1.0 (2026-09-01)

### Feat

- **issue-307**: work-item collaborators — input for one work item, never authority (#308)

## v12.0.0 (2026-08-26)

### BREAKING CHANGE

- the CLI config's top-level `collaborators` and `notifications`
blocks are removed (config version 0.5.0 → 0.6.0). A config still declaring
either is refused at load, naming the key and the fix; `the-loop migrate-config`
removes both and bumps the version, idempotently. `collaborators.yaml`'s
per-collaborator `notifications` sub-object is removed from the schema; a file
still carrying it fails validation with `channels.slack` and
`the-loop migrate-config` named in the message.

### Feat

- **issue-304**: one Slack surface, two identity allow-lists (#305)

## v11.6.1 (2026-08-26)

### Fix

- **issue-302**: draw a linked pull request once, under the item it delivers (#303)

## v11.6.0 (2026-08-26)

### Feat

- **ui**: nest each work item's pull requests under it in the sidebar (#301)

## v11.5.0 (2026-08-26)

### Feat

- **ui**: redesign the control plane on the Classical design system (#299)

## v11.4.0 (2026-08-25)

### Feat

- **control-plane**: implement the issue-283 UI audit — service fixes + three-pane redesign (#297)

## v11.3.1 (2026-08-25)

### Fix

- **issue-281**: approvals are owned by approval nodes — the gate locks (#282)

## v11.3.0 (2026-08-24)

### Feat

- **issue-279**: the review loop — first-class PR reviews (#280)

## v11.2.0 (2026-08-20)

### Feat

- **issue-277**: sessions that outlive every work item (#278)

## v11.1.3 (2026-08-20)

### Fix

- **issue-274**: the session that opens a pull request records what it delivers (#276)

## v11.1.2 (2026-08-20)

### Fix

- **issue-273**: start the graph before the spec folder exists (#275)

## v11.1.1 (2026-08-18)

### Fix

- **issue-270**: a refused delivery is settled, not pending (#272)

## v11.1.0 (2026-08-18)

### Feat

- **issue-248**: a repository may bring its own hooks to the process graph (#268)

## v11.0.1 (2026-08-18)

### Fix

- **issue-269**: a branch name must not invent a work item (#271)

## v11.0.0 (2026-08-17)

### BREAKING CHANGE

- integrations.slack is no longer a valid CLI-config
key; run the-loop migrate-config (or /the-loop:upgrade-the-loop) and
configure channels.slack instead.

### Feat

- **issue-245**: channels — back-and-forth user communication through a Slack bot (#267)

## v10.6.0 (2026-08-17)

### Feat

- **issue-260**: the work item chooses how many sessions its pull requests get (#261)

## v10.5.0 (2026-08-17)

### Feat

- **issue-258**: the operator chooses how many sessions a work item's pull requests get (#259)

## v10.4.1 (2026-08-16)

### Fix

- **issue-251**: the suite is swept — two tests waited on the attempt, not the outcome (#256)

## v10.4.0 (2026-08-16)

### Feat

- **issue-242**: the-loop diagnoses its own failures and files the bug itself (#257)

## v10.3.1 (2026-08-16)

### Fix

- **issue-247**: record-feedback writes markdown its own linter accepts (#255)

## v10.3.0 (2026-08-16)

### Feat

- **issue-239**: stream the-loop's service to the control plane (#244)

## v10.2.5 (2026-08-16)

### Fix

- **issue-253**: a work item's own pull request is the work item's session (#254)

## v10.2.4 (2026-08-16)

### Perf

- **issue-243**: a forwarded event carries the instruction, not GitHub's metadata (#252)

## v10.2.3 (2026-08-16)

### Fix

- **issue-240**: a read-only tmux observer must not block every delivery (#250)

## v10.2.2 (2026-08-16)

### Fix

- **issue-246**: the poller reads reviews and review threads, not just comments (#249)

## v10.2.1 (2026-08-16)

### Fix

- **issue-238**: a vanished checkout must not keep failing /graph/check (#241)

## v10.2.0 (2026-08-16)

### Feat

- **issue-230**: readable session streams, a sessions tree, and a chat bar in the control plane (#237)

## v10.1.0 (2026-08-15)

### Feat

- **issue-212**: a Python SDK that embeds the-loop into somebody else's service (#235)

## v10.0.0 (2026-08-15)

### BREAKING CHANGE

- the `the-loop poll` command (start/stop/status) is removed.
Use `the-loop start|stop|status` driven by polling.enabled, or
`python -m the_loop.daemon_entry poller [--once]` for the foreground/cron
form. No config migration required: keys were added, none removed.
- `the-loop gh-webhook` and `the-loop service` are removed
alongside `the-loop poll`. Use `the-loop start|stop|status|restart` driven
by the config's enabled flags, or `python -m the_loop.daemon_entry
<poller|gh-webhook>` for a foreground daemon.

### Feat

- **issue-228**: one lifecycle surface — `the-loop start|stop|status|restart` per config-enabled services (#229)

## v9.15.0 (2026-08-14)

### Feat

- **issue-225**: ad-hoc tasks run a fourth loop, not a stretched `contribute` (#227)

## v9.14.0 (2026-08-14)

### Feat

- **issue-224**: make the learnings directory configurable and default it into docs/ (#226)

## v9.13.0 (2026-08-14)

### Feat

- **issue-222**: make the CLI config editable from the Control Plane UI (#223)

## v9.12.0 (2026-08-14)

### Feat

- **issue-220**: ship the-loop's config schemas with the plugin, not with your repo (#221)

## v9.11.0 (2026-08-12)

### Feat

- **issue-209**: serve the harness's own JSONL over /api/v1 — GET /sessions/transcript (#218)

## v9.10.0 (2026-08-12)

### Feat

- **issue-208**: route agent questions through `the-loop ask` + POST /api/v1/sessions/reply (#216)

## v9.9.0 (2026-08-12)

### Feat

- **issue-211**: configurable CORS, defaulting to the published dashboard's origin (#214)

## v9.8.0 (2026-08-12)

### Feat

- **issue-207**: control-plane dashboard over `/api/v1` (#210)

## v9.7.1 (2026-08-11)

### Refactor

- **issue-205**: the poller's heartbeat carries no pid (#206)

## v9.7.0 (2026-08-10)

### Feat

- **issue-203**: an inline `url` for the Slack integration (#204)

## v9.6.3 (2026-08-10)

### Fix

- **issue-201**: adopt an unconfigured repository before the session is spawned (#202)

## v9.6.2 (2026-08-10)

### Fix

- **issue-197**: the item's author gates spawning, and nothing else (#198)

## v9.6.1 (2026-08-10)

### Fix

- **issue-199**: a contribution has no outer loop, and its arming comment answers its first gate (#200)

## v9.6.0 (2026-08-10)

### Feat

- **issue-193**: a default harness config for repositories that never adopted the-loop (#195)

## v9.5.1 (2026-08-10)

### Fix

- **issue-194**: derive the work-item ref, and stop swallowing outbound-hook failures (#196)

## v9.5.0 (2026-08-10)

### Feat

- **issue-191**: poll start runs as a proper daemon (#192)

## v9.4.0 (2026-08-10)

### Feat

- **issue-188**: an opt-in critic review of the locked design (#190)

## v9.3.0 (2026-08-10)

### Feat

- **issue-186**: clean up a work item's local resources when it ends (#189)

## v9.2.0 (2026-08-09)

### Feat

- **issue-185**: the contribution loop — join an existing work item with a goal and success criteria (#187)

## v9.1.0 (2026-08-09)

### Feat

- **issue-183**: the outer loop runs in the origin repo, and its surface is declared (#184)

## v9.0.0 (2026-08-08)

### BREAKING CHANGE

- `security-review` and `human-approval` are no longer
`required: true` in `pdlc-work-item-loop`. An authorized human may declare them
skipped at `phase-selection`, and `graph force` no longer emits its
bypasses-a-required-node warning for them. The inner `pdlc-pr-loop` is
unchanged.

### Feat

- **issue-179**: every phase is selectable — the floor moves from the graph to the human (#180)

## v8.1.0 (2026-08-08)

### Feat

- **issue-177**: declared skips — the loop asks which phases a work item needs (#178)

## v8.0.0 (2026-08-07)

### BREAKING CHANGE

- PR events now land in a PR-specific session by default
rather than the work item's; set routing.tmux.sessionPerPr: false for the
previous shape.

### Feat

- **issue-172**: one record per work item, one session per PR — and the PDLC as two loops (#173)

## v7.4.1 (2026-08-06)

### Fix

- **issue-167**: six review gates stopped reporting success without running (#170)

## v7.4.0 (2026-08-06)

### Feat

- **issue-165**: write the-loop's artifacts for a human reader (#168)

## v7.3.0 (2026-08-06)

### Feat

- **issue-163**: test and verification as nodes in the PDLC (#166)

## v7.2.0 (2026-08-06)

### Feat

- **issue-161**: control plane and API layer — core → API → clients (#162)

## v7.1.1 (2026-08-05)

### Fix

- **issue-159**: make stopping and restarting the poller invisible (#160)

## v7.1.0 (2026-08-05)

### Feat

- **issue-152**: `the-loop install` / `upgrade` — the CLI and the Claude Code plugin, at user or project scope (#153)

## v7.0.0 (2026-08-05)

### BREAKING CHANGE

- the routing.runner config key and the headless process
runner are gone; tmux is required for the daemon. Session records no longer
carry a runner field; sessions list drops the Runner column.

### Feat

- **issue-156**: remove the process runner — tmux is the only runner (#158)

## v6.2.1 (2026-08-05)

### Fix

- **issue-154**: record and post the tmux session name tmux actually gave the session (#155)

## v6.2.0 (2026-08-04)

### Feat

- **issue-148**: the graph runs the PDLC — completion claims, consult-first dispatch, session inheritance (#149)

## v6.1.1 (2026-08-04)

### Fix

- **cli**: never spawn over a live tmux session; resolve duplicate-session collisions (issue #146) (#147)

## v6.1.0 (2026-08-04)

### Feat

- **issue-143**: enable the-loop's own plugin before a spawned session starts (#145)

## v6.0.0 (2026-08-04)

### BREAKING CHANGE

- `webhooks.ghWebhook.routing` moved to the top-level `routing`
key. A CLI config still declaring the old path is refused rather than silently
ignored, because `routing.authorizedUsers` decides which GitHub logins may
drive the daemon. Run `/the-loop:upgrade-the-loop` (or `the-loop
migrate-config`) to move it; nothing inside the block changed.

### Feat

- **issue-142**: promote `routing` out from under `webhooks.ghWebhook` — it governs both ingresses (#144)

## v5.2.1 (2026-08-04)

### Fix

- **issue-136**: trust the spawn directory itself, not only its workspace root (#140)

## v5.2.0 (2026-08-04)

### Feat

- **issue-134**: tell a spawned session where its answers come from — CLI or the work item (#139)

## v5.1.0 (2026-08-04)

### Feat

- **issue-137**: reset the-loop CLI's state for a work item (#141)

## v5.0.0 (2026-08-04)

### BREAKING CHANGE

- an operator relying on the shipped default keywords (never
configured `keywords` explicitly) must now comment `the-loop start` (etc.)
instead of `the-loop:start-execution` (etc.). Pin the old value explicitly
in `webhooks.ghWebhook.routing.control.keywords` to keep the previous
comment phrase.

### Feat

- **issue-135**: change the default session-control keywords to a short command form (#138)

## v4.2.0 (2026-08-03)

### Feat

- **issue-132**: make a custom-instruction registration verifiable, and findable (#133)

## v4.1.0 (2026-08-01)

### Feat

- **issue-130**: index the portable directory, and give a ref a URL (and a host) (#131)

## v4.0.0 (2026-07-31)

### BREAKING CHANGE

- polling.stateFile is removed and the CLI refuses a config that
still declares it; run `the-loop migrate-config`. On-disk state is not moved —
the old locations are read until each work item is written forward.

### Fix

- **issue-128**: classify generated state as portable or local, and document it (#129)

## v3.0.3 (2026-07-31)

### Fix

- **issue-124**: a `produces` entry names an artifact, not a filename (#127)

## v3.0.2 (2026-07-31)

### Fix

- **issue-123**: honour the repository's own workflow.specDir on the daemon path (#126)

## v3.0.1 (2026-07-30)

### Fix

- **issue-119**: honour a control command that predates first sight (#120)

## v3.0.0 (2026-07-30)

### BREAKING CHANGE

- `reviews.critics[].command` is now the executable (argv[0]),
not a free-form invocation phrase; arguments belong in `args`. A value like
`"cursor-agent review"` is rejected with a diagnostic instead of being silently
mis-run.

### Feat

- **issue-108**: make the configured critic harness runnable (#115)

## v2.1.0 (2026-07-29)

### Feat

- **issue-113**: drive the process graph from the ingress (#114)

## v2.0.1 (2026-07-29)

### Fix

- **cli**: the session registry lists the files it wrote, not the whole directory (issue #111) (#112)

## v2.0.0 (2026-07-29)

### BREAKING CHANGE

- the CLI config now carries a `version` (0.2.0) and the three
`webhooks.ghWebhook.routing.{control,reactions,announce}.ghBinary` keys are
removed in favour of one `integrations.github.cli.binary`. A config still
declaring a removed key makes the CLI refuse to start rather than silently
ignore a value the operator set. `the-loop migrate-config` (and
`/the-loop:upgrade-the-loop`, which now shells out to it) performs the move.

### Feat

- **issue-109**: the PDLC as an executable graph of nodes with entry/exit hooks (#110)

## v1.0.0 (2026-07-26)

### BREAKING CHANGE

- with routing.control.requireStartCommand at its default true,
labelling a work item no longer starts a session on its own — comment
`the-loop:start-execution` or run `the-loop sessions start`. Set it to false to
keep the previous behaviour.

### Feat

- **cli**: authorized execution control (start/stop/pause/resume) + one state root (issue #106) (#107)

## v0.22.1 (2026-07-26)

### Fix

- **cli**: mark the daemon's own comments so the poller stops feeding them back (issue #104) (#105)

## v0.22.0 (2026-07-25)

### Feat

- **cli**: a PR closing ends only its own session — a work item may have several PRs (issue #101) (#102)

## v0.21.0 (2026-07-25)

### Feat

- **cli**: make PyYAML a required runtime dependency (issue #97) (#99)

## v0.20.0 (2026-07-25)

### Feat

- **cli**: pre-seed the harness config before spawning so sessions don't stall on the trust dialog (issue #90) (#92)

## v0.19.0 (2026-07-25)

### Feat

- **cli**: close the harness session when its work item is closed or merged (issue #94) (#96)

## v0.18.1 (2026-07-25)

### Fix

- **cli**: route an event on a PR to its linked issue first (issue #93) (#95)

## v0.18.0 (2026-07-25)

### Feat

- **cli**: resume the harness conversation when a dead tmux session is respawned (issue #89) (#91)

## v0.17.0 (2026-07-24)

### Feat

- **cli**: retain tmux sessions after completion + announce attach on the ticket (issue #86) (#87)

## v0.16.0 (2026-07-24)

### Feat

- **cli**: dispatch-lifecycle emoji reactions on the triggering entity (issue #84) (#85)

## v0.15.0 (2026-07-24)

### Feat

- **config**: single-source notification config in collaborators.yaml; rename plugin config to harness-config.yaml (#83)

## v0.14.2 (2026-07-24)

### Fix

- **cli**: bounded per-event retry policy + respawn dead tmux sessions (issue #80) (#81)

## v0.14.1 (2026-07-24)

### Fix

- **cli**: derive --version from package metadata (issue #78) (#79)

## v0.14.0 (2026-07-23)

### Feat

- **cli**: clone event repos into per-work-item git worktrees (issue #76) (#77)

## v0.13.0 (2026-07-23)

### Feat

- **config**: split CLI daemon config out of the per-repo plugin config (issue #63) (#69)

## v0.12.2 (2026-07-23)

### Fix

- **cli**: drop the-loop's own replies before they can re-enter the trigger loop (#68)

## v0.12.1 (2026-07-23)

### Fix

- **poll**: launch and stop ttyd for the web terminal (issue #65) (#67)

## v0.12.0 (2026-07-23)

### Feat

- **skill**: read user-provided custom instruction docs while working (issue #59) (#61)

## v0.11.0 (2026-07-23)

### Feat

- **release**: bump plugin manifests in lockstep with releases via commitizen (issue #46) (#55)

## v0.10.0 (2026-07-23)

### Feat

- **skill**: checkpoint-then-reset context-window management (issue #48) (#53)

## v0.9.0 (2026-07-23)

### Feat

- **workflow**: security as a first-class, gated concern across the phase gates (issue #47) (#54)

## v0.8.0 (2026-07-23)

### Feat

- **token-economy**: brainstorm + config-driven token-reduction levers (issue #37) (#41)

## v0.7.0 (2026-07-22)

### Feat

- **cli**: structured JSONL event log — end-to-end o11y of the CLI's actions (issue #50) (#52)

## v0.6.0 (2026-07-22)

### Feat

- **init**: guided, schema-driven config onboarding with sensible defaults (issue #49) (#51)

## v0.5.1 (2026-07-22)

### Fix

- **templates**: keep templates internal to the-loop instead of copying to every repo (issue #36) (#44)

## v0.5.0 (2026-07-22)

### Feat

- **cli**: poll — provider-agnostic pull ingress to spawn/route harness sessions (#34) (#45)

## v0.4.0 (2026-07-21)

### Feat

- **sessions**: tmux runner — attachable interactive harness sessions (issue #32) (#35)

## v0.3.1 (2026-07-07)

### Fix

- **init**: detect existing project tooling instead of hardcoded defaults (#1) (#31)

## v0.3.0 (2026-07-07)

### Feat

- **capabilities**: specs organization via living capability docs (issue #25) (#26)

## v0.2.1 (2026-07-06)

### Fix

- make first-release baseline tag local-only so release publishes (issue #21) (#24)

## v0.2.0 (2026-07-05)

### Feat

- publish CLI to PyPI as the-loopy-one via Trusted Publishing (issue #21) (#22)
- track UI/UX design artifacts in the design phase (issue #18) (#20)
- add optional brainstorm phase (root artifact) + /brainstorm command (issue #17) (#19)
- webhook→harness session routing — spec + implementation (issue #15) (#16)
- package the-loop as a Cursor plugin (shared skills/commands, rule-based reminder)
- Gherkin scenario docstrings on integration tests + contract-first API specs
- trigger mandatory user-education via a required PR-briefing gate
- adopt eight review-driven robustness features (issues #3-#10)
- expose granular per-phase commands (work-on is the superset)
- translate issue §5 user-interaction principles into artifacts

### Refactor

- keep the-loop's internal roadmap out of the published skill
- use commitizen for Conventional Commits instead of custom code
