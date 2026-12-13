# Capability: interactive-sessions

> Daemon-spawned harness sessions humans can watch and steer live — hosted in tmux,
> attachable from a local terminal, SSH, or a browser.

## What it is

How every daemon-spawned session runs: each auto-executed work item is hosted as the
harness's **interactive TUI inside a named tmux session**, while events keep flowing
into the same conversation. tmux is the **only** runner — issue-156 removed the
headless one-shot `process` runner and the `routing.runner` choice with it (a config
still carrying the key is warned about and otherwise ignored).

## Current behaviour

- WHEN routing spawns a session THEN the harness TUI
  SHALL start detached in tmux session `loop-<work-item-slug>` with a **pre-assigned
  session id** (`claude --session-id <uuid>`), recorded in the registry as
  `tmuxTarget`; cursor-agent has no pre-assignable id, so spawns for
  it fail with a clear error (cursor remains usable as a critic harness only).
- WHEN a work item's Claude Code session is launched or relaunched in
  `routing.interaction.mode: work-item` THEN its argv SHALL end
  `… <harnesses[].args> --disallowedTools=AskUserQuestion <prompt>`, so the session
  cannot open a multiple-choice menu that blocks a pane nobody watches (issue-426). In
  `cli` mode the argv is unchanged. See [webhook-triggers](webhook-triggers.md) § the
  interaction mode.
- WHEN a tmux session name is derived for a work item THEN it SHALL be spelled the way
  **tmux** spells it: `.` and `:` are rewritten to `_`, because they are tmux's own
  target grammar (`session:window.pane`) and tmux rewrites them itself on creation
  (issue-154). The slug keeps its dots — it is also the registry *file* name — so a repo
  like `octo/foo.js`, or any work item on a non-default host, is affected; before this
  the-loop recorded, logged and **posted on the ticket** a name tmux had already renamed,
  so the published `tmux attach -t …` command answered `can't find pane: …`, every
  liveness probe read the live session as absent, and the respawn collided with it. A
  `tmuxTarget` read back from the registry is normalised the same way, so a record
  written before the fix addresses the session that exists — no migration, and nothing is
  renamed in tmux. A slug without `.`/`:` is unchanged. The rewrite is not injective:
  two work items whose slugs differ only in a `.`/`_` position share one name, which is
  tmux's own limitation (it cannot host both at once either) and is bounded by the rule
  below that a live occupant is never spawned over.
- WHEN an event concerns a **PR that is linked to a GitHub issue** THEN it SHALL be
  delivered into the tmux session of that **issue** (one tmux session per work item, not
  one per GitHub object), and a from-scratch spawn SHALL be keyed to the issue's slug —
  see [webhook-triggers](webhook-triggers.md) for how the linkage is resolved
  (issue-93, [decision-036](../decisions/decision-036.md)).
- WHEN a routed event matches a session THEN the rendered prompt SHALL be
  **bracketed-pasted** into the TUI and then submitted by a second, **unbracketed** paste
  of a carriage return (`load-buffer` → `paste-buffer -p` → `load-buffer` →
  `paste-buffer`), FIFO per session; a delivery that fails while the session is alive
  discards the delivery id so the next redelivery/poll retries.
- **A delivery SHALL issue no tmux command that resolves a client** (issue-240). The
  submit was `send-keys … Enter` until then, and `send-keys` resolves its *target client*
  from `-c` — or, with no `-c`, from the session's current client, never from `-t`. So an
  operator attached with `sessions attach --read-only` (`tmux attach -r`) became the
  target client, and tmux ≥ 3.7 refused every delivery with `client is read-only`: the
  documented safe way to observe a session silently destroyed its only input path.
  `paste-buffer` consults no client — it writes into the `-t` pane — so **observing a
  session, read-only or not, SHALL NOT affect what the daemon can deliver into it**.
- WHEN a delivery finds the target tmux session **gone** (crashed or killed, i.e.
  tmux answers that there is no such session) THEN the dispatcher SHALL **respawn**
  the harness on a fresh
  `loop-<slug>` session — reusing the recorded harness/cwd/tmux-target — and deliver
  the pending event as its boot prompt, re-registering the session (preserving the
  processed-delivery history) and emitting `session.respawned`; a respawn that cannot
  proceed (harness CLI missing, `tmux new-session` fails) fails the dispatch and
  releases for retry. This is what stops a redelivery loop into a session that no
  longer exists (issue-80).
- WHEN a tmux session is probed THEN the answer SHALL distinguish **live** (a pane is
  running), **dead** (retained, every pane exited), **absent** (tmux itself answered
  "no such session") and **unknown** — tmux did not answer at all, because the probe
  timed out on a busy/attached server, the call raised, or the binary is missing.
  An unknown answer SHALL NEVER be read as absence (issue-146): a delivery treats it
  as live and *attempts the paste*, failing transiently if the session really is gone,
  rather than respawning over a session that is still running. That conflation is what
  sent live sessions into the respawn path, where they collided with themselves.
- WHEN a spawn or respawn would create `loop-<slug>` AND a session already holds that
  name THEN the-loop SHALL decide by what holds it, never by killing blindly
  (issue-146). `loop-<slug>` is derived from the work item, so an occupant is almost
  always that work item's own agent — the exception being the `.`/`_` alias above, which
  this rule is what keeps harmless: a **live** occupant is NEVER killed or spawned
  over — on the respawn path the pending event is delivered into it and the averted
  respawn recorded as `session.respawn_averted` (the registry already points there, so
  nothing is re-registered); on the first-spawn path, where there is no registered
  session to deliver into, the spawn SHALL fail **loudly** with the operator's remedy
  (`tmux kill-session -t loop-<slug>`, or `the-loop sessions reset`) rather than
  destroy a running agent. A **dead** (retained) occupant SHALL be cleared and the
  clear **verified** — a `kill-session` that reports failure against a session that is
  nonetheless gone counts as cleared — before `new-session` runs. WHEN a dead occupant
  cannot be cleared THEN the dispatch SHALL be **skipped**: `dispatch.dropped` with
  `reason: session-occupied`, at error level, and the delivery id deliberately
  **kept** — releasing it is what made every later cycle re-run the identical
  collision. WHEN `tmux new-session` reports `duplicate session` anyway (the
  pre-flight probe went unanswered, or lost a race) THEN tmux's answer SHALL be
  treated as authoritative: re-decide from a fresh probe and spawn at most **once**
  more, never in a loop.
- WHEN a session is respawned AND `routing.tmux.resumeOnRespawn` is `true` (the
  default) THEN the respawned TUI SHALL **resume the recorded harness conversation**
  (`claude --resume <harnessSessionId>`, in the session's recorded cwd) rather than
  start a blank one, and the registry SHALL keep that same session id so repeated
  crashes converge on one conversation (`session.respawned` carries `resumed: true`).
  The respawn SHALL be verified live after `routing.tmux.resumeProbeSeconds`
  (default 2, `0` = check immediately) — `tmux new-session -d` succeeds the moment the
  pane forks, while a harness that cannot resume exits at once. WHEN the resume is
  opted out, unsupported by the harness (anything but Claude Code today — cursor-agent
  cannot be tmux-hosted at all), impossible (no recorded id, or one failing a
  conservative `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` check before it reaches an
  argv, so a flag can never masquerade as a session id) or unverified
  (tmux failed, or the pane came up dead) THEN the respawn SHALL fall back to a fresh
  conversation with a newly minted id, emitting `session.resume_failed` and
  `resumed: false` — never a silently-successful dispatch into a dead pane
  (issue-89).
- WHEN a session is respawned AND its recorded checkout is not an existing directory
  (`the-loop sessions cleanup` deleted it) THEN — after the harness adapter is found and
  before the lifecycle hook, trust seeding, the resume or the spawn — the dispatcher
  SHALL prepare the checkout again with the same workspace step a first spawn uses: for
  the repository of the session's **own** ref (never the event payload's), the same
  slug, and the event's pull-request head branch only when that event is in the same
  repository. It emits `workspace.prepared` with `respawn: true`, and the respawned
  session runs in, and records, the prepared directory. WHEN no workspace root is
  configured, no repository can be named, or the workspace step fails THEN nothing is
  started: the dispatcher emits `session.respawn_failed` (`reason`: `no-workspace` |
  `no-repository` | `workspace-failed`), posts **one** marked comment on the owning work
  item saying the checkout is gone and how to recover, tells the work item's session
  `respawn-failed` for a pull request's endpoint, and keeps the delivery claimed — a
  person's next event is the retry, so a failure never loops (issue-564).
- IF the working directory given to a tmux spawn or resume does not exist THEN the tmux
  runner SHALL fail the spawn, naming the directory, before running any tmux command —
  `new-session -c` would otherwise fall back to `$HOME` without an error, where the
  harness stops at its folder-trust prompt (issue-564).
- WHEN a tmux session is spawned THEN tmux's `remain-on-exit` SHALL be set on it
  (`routing.tmux.remainOnExit`, best-effort — an older tmux that rejects it only
  warns), so the pane and its scrollback survive the harness process exiting. A
  delivery therefore probes **liveness** (`has-session` **and** a non-dead pane), not
  mere existence: a retained-but-dead session takes the respawn path above instead of
  swallowing the event.
- WHEN a session is **paused** (issue-106 — the pause keyword, or
  `the-loop sessions pause`) THEN its tmux session SHALL be left exactly as it is:
  pausing suppresses *delivery*, it does not touch the hosted TUI, so the conversation
  is intact when the work item is resumed. Attaching to a paused session still works
  (and is still writable — a human at the terminal is not what a pause holds off).
- WHEN a work item is **reset** (issue-137 — `the-loop sessions reset`) AND it has a live
  session THEN that session SHALL be ended through the same close path above, so its tmux
  session is retained or killed by exactly the configured policy; the difference from a
  stop is what happens **after** — the registry record is deleted rather than left closed,
  so the retained tmux session is no longer reachable through
  `sessions attach --work-item` and is read back with `tmux attach -r -t loop-<slug>`
  directly, or cleaned up with `tmux kill-session`. A reset SHALL therefore always report
  that it ended a live session, and SHALL report a removed workspace checkout separately,
  because uncommitted work in it does not survive.
- WHEN a work item is **cleaned up** (issue-186 — the `the-loop cleanup` keyword,
  `the-loop sessions cleanup`, or a closure by an **authorized** user) THEN the tmux
  session of **every** endpoint on its record SHALL be killed — the work item's own and
  one per pull request delivering it, the harness inside each ended first with the same
  grace period a close uses, the work item's own session **last** — AND its workspace
  checkout SHALL be removed AND its machine-local registry record SHALL be deleted
  (`session.cleaned`). This is the one path that ignores
  `routing.tmux.keepSessionOnClose` and `routing.workspace.keepCheckoutOnClose`: those
  answer what should survive the end of the *work*, and cleanup is the operator saying
  they are done with all of it — so **uncommitted work in the checkout does not
  survive**. The **portable** record (`control`, `poll`, the roster, the channel binding)
  SHALL be kept, which is the whole difference from a reset, and no remote object SHALL
  be touched. A cleanup SHALL run with or without a live session and with or without a
  record — a checkout left behind by a crash is located from the work-item ref alone —
  and SHALL record `cleanup` as the item's last control command, so a torn-down item
  cannot re-spawn on the next event.
- WHEN a work item is closed AND the close event names an actor who is in
  `routing.authorizedUsers` THEN the cleanup above SHALL run after the session is
  closed; WHEN it names **no** actor, or one that is not authorized, THEN the session
  SHALL be closed exactly as before and the cleanup SHALL be **deferred**, recorded as
  `cleanup.deferred` with `reason: no-actor | unauthorized-actor` (issue-186). Fails
  closed on purpose: a close action need not carry the identity of whoever performed it,
  and destroying an operator's uncommitted work on an unattributable event is not a
  trade worth making — an authorized user's `the-loop cleanup` is the remedy, and it
  works on a closed work item exactly as on an open one.
- **A session at its endgame finishes before the close path ends it** (issue-405 P2).
  WHEN a work item ends by completion (`issue-closed` or `pr-merged`) AND its session is
  live with a running pane AND the work item's graph pointer stands on a **terminal**
  node whose exit is not yet recorded (`finish-tasks` in progress — the completion
  summary, the closing claim) THEN the closure SHALL be **held**, nothing torn down,
  recorded as `session.closing` (reason, node, grace); WHEN the session claims
  `the-loop graph complete <id>` (the terminal node's exit) OR
  `routing.tmux.finishGraceSeconds` (default 300) has elapsed THEN the closure SHALL run
  exactly as below, once, and `session.autoclosed` SHALL carry `waited_seconds` and
  `finished`. A pointer anywhere else (a wontfix mid-work), a dead pane, a graph that
  cannot be read or a grace of `0` closes at once; a reopen during the hold cancels it
  (`session.closing_cancelled`); a second close for a held item is a no-op, and the
  poller does not re-ask about it. Before this a merge's `Closes #N` closed the ticket
  and the close path ended the harness mid-summary. `session.autoclosed merged` SHALL be
  `true` when the closure is a merge or a pull request recorded on the work item merged.
- WHEN a work item ends — the registered item itself closed or merged (one of its
  *linked* PRs closing does not end it, issue-101), or `the-loop sessions stop` /
  `the-loop sessions close` run —
  THEN the registry session SHALL be closed AND the tmux session SHALL be
  **kept** so its transcript stays readable (`session.retained`);
  `routing.tmux.keepSessionOnClose: false` — or `sessions close --kill-tmux` — SHALL
  terminate it instead (best-effort when already gone). Retained sessions accumulate
  until killed, and a new spawn for the same work item reclaims the deterministic
  `loop-<slug>` name — but only when its harness has actually exited (the default
  `killHarnessOnClose: true` ensures that). A retained session whose harness is still
  running is never reclaimed silently: see the occupancy rules above (issue-146).
- WHEN a tmux session is **kept** on close AND `routing.tmux.killHarnessOnClose` is
  `true` (the default) THEN the harness process running in its pane SHALL be ended —
  `SIGTERM`, escalating to `SIGKILL` after `routing.tmux.harnessKillGraceSeconds`
  (default 5, `0` = immediately) — so a finished work item leaves a *record*, not a
  live TUI a stray keystroke, paste or `send-keys` could resume (issue-94).
  `remain-on-exit` SHALL be re-set first so the pane and its scrollback survive the
  process. Only pids tmux reports for **that session's own panes** are ever signalled —
  a recorded `tmuxTarget` that is not a `loop-<slug>` name is refused before any pane is
  listed, and a non-positive pid is never passed to `os.kill` — and the whole step is
  best-effort: a missing session, an already-dead pane, an exited
  process or a refused signal is logged (`session.harness_terminated`) and the close
  completes regardless. `killHarnessOnClose: false` keeps the pre-issue-94 behaviour
  (a retained session keeps its harness running).
- WHEN a start is accepted — every refusal passed, the spawn about to begin — THEN the
  dispatcher SHALL ask every configured [channel](channels.md) to open the work item's
  conversation (the Slack thread, root only) **before** the workspace checkout and the
  harness boot (issue-317, decision-107), so the thread exists the moment the work item
  starts rather than when its first event arrives. Best-effort: a channel failure is
  `channel.open_failed` and never affects the spawn; a dispatcher built without an opener
  opens nothing.
- WHEN a session is spawned THEN the-loop SHALL comment on the work item
  with the tmux session name and the `tmux attach -t loop-<slug>` command
  (`routing.announce`, default on), so the attach details reach the humans on the
  ticket. A **respawn** SHALL post nothing further — it reuses the same name, so the
  existing comment stays correct and a flapping session cannot bury the thread.
  Best-effort through the daemon's GitHub client under its token (issue-442): a failure
  never affects the dispatch, and a non-GitHub work item or a missing token is
  a no-op. The body is built only from registry fields — never from event payloads —
  and carries no filesystem paths, harness session ids or hostnames, and it SHALL carry
  the loop-prevention marker plus a visible attribution line
  (`the_loop.authz.mark_self_authored`) so neither trigger path feeds the announcement
  back into the session it announces (issue-104).
- `the-loop sessions list` SHALL show a `Tmux` column; `the-loop sessions
  attach --work-item <ref> [--read-only]` SHALL attach the caller's terminal to the
  session's tmux session — including one **retained after the work item closed**, which
  SHALL always be attached **read-only** (with a note) whether or not `--read-only` was
  passed — with a clear error for a genuinely absent session, and for a record with no
  `tmuxTarget` yet ("no tmux session recorded yet…" — see the lazy-healing rule below).
- WHEN the receiver (with routing enabled) or the poller runs THEN the native dependencies
  (`tmux`; `ttyd` if `routing.webTerminal.enabled`) SHALL be verified with
  per-platform install guidance — silent when satisfied. Both ingress paths drive
  the same `Dispatcher`/`TmuxRunner`, so the preflight and the web terminal below
  behave identically regardless of which one is running (issue-65).
- WHEN `routing.webTerminal.enabled` THEN whichever ingress is running (the receiver
  or the poller) SHALL serve a browser terminal via a ttyd child
  process bound to `127.0.0.1` by default (a shared `the-loop-hub` tmux session),
  stopped on shutdown; the-loop implements **no auth** — access control is
  environmental (localhost / VPN / hosting provider network).
- WHEN a session is spawned **or respawned** THEN — before **any** harness start,
  meaning both halves of a respawn (the conversation-resume attempt
  above as well as the fresh-conversation fallback) — the harness's own user config
  SHALL be pre-seeded so the session does not
  open on an interactive dialog (`routing.harnessTrust`, default on). For Claude Code
  that means writing **both** `hasTrustDialogAccepted` and
  `hasCompletedProjectOnboarding` on the **exact spawn directory**, under **every**
  `scope`, because the harness reads each of those keys from the exact project key on at
  least one path: the check that gates the dialog for a repo shipping
  `.claude/settings.json` grants does not walk ancestors, and neither does onboarding.
  `scope` decides only whether trust *additionally* widens — the default
  `workspace-root` writes a second `hasTrustDialogAccepted` entry on the workspace root,
  so the harness's ancestor walk covers checkouts the-loop never spawned into;
  `scope: directory` trusts the spawn directory alone (least privilege). A root that
  does not contain the spawn directory, or one as broad as `/` or the home directory, is
  dropped and only the spawn directory is trusted. Under **both** scopes the
  **repository root** of the spawn directory (its repository's main worktree, read from the
  checkout's `.git` entry without running git: the
  shared clone of a worktree, the top level for a subdirectory) also gets
  `hasTrustDialogAccepted` (issue-570): Claude Code reads that key, not the spawn
  directory's, to gate the dialog for a worktree. A repository root that is `/` or the
  home directory is refused with a warning, and when no repository root is found nothing
  extra is written; a plain clone is its own repository root. Trust is what lets a checkout's own
  `.claude/settings.json` pre-approve tool permissions and add directories, so
  pre-trusting a clone honours grants authored by anyone who can push to that repository
  — `enabled: false` is the opt-out. All honouring `CLAUDE_CONFIG_DIR`. And, **only**
  when this harness's
  launch arguments (`harnesses[].args`, else the deprecated `routing.harnessArgs`)
  already ask for bypass mode, recording the bypass-permissions disclaimer acceptance
  (`acceptBypassPermissions: auto`; `always`/`never` decide explicitly). Neither dialog is a permission rule, so no CLI flag —
  `--dangerously-skip-permissions` included — silences them. Writes touch only those
  keys, merge into what is already there, go through a temp file + atomic replace, are
  **skipped entirely** when the value is already correct, and are never applied to a
  file that does not parse as JSON. Applied changes emit `workspace.trusted` naming
  **every** directory that was trusted; a failure warns, emits `workspace.trust_failed`
  and still spawns. A directory that does not exist is never trusted and never
  reported as `workspace.trusted`: it emits `workspace.trust_failed` (issue-564). A harness with no such config surface (cursor-agent) is a silent
  no-op.
- WHEN a session is spawned or respawned THEN — in that same pre-spawn step, before any
  harness start — **the-loop's own plugin** SHALL be enabled in the harness's user
  settings file (`routing.harnessPlugins`, default on), because everything the session
  knows about the loop (the `the-loop` skill, the `/the-loop:*` commands, the
  SessionStart hook stating the operating rules) ships in the plugin and nothing else in
  the spawn path installs it. For Claude Code that means
  `extraKnownMarketplaces["the-loop"]` (from `marketplaceRepo`, default
  `MadaraUchiha-314/the-loop`) and `enabledPlugins["the-loop@the-loop"]: true` in
  `<config dir>/settings.json` — exactly what `/plugin marketplace add` +
  `/plugin install` write, honouring `CLAUDE_CONFIG_DIR`. A value that already exists is
  **never** changed: a marketplace of the operator's keeps pointing where it points, and
  an entry already set to `false` stays `false`. `marketplaceRepo` is validated as
  `owner/repo` and read only from the operator's own config, never from an event payload
  or a cloned repository. That settings file is **user-global**, so the plugin also loads
  in sessions the operator starts by hand — `enabled: false` is the opt-out. The step is
  independent of `harnessTrust` (either may be off without the other), shares its write
  discipline and its `workspace.trusted` / `workspace.trust_failed` events, and is a
  silent no-op for cursor-agent.
- A spawned session SHALL receive **no secret** (issue-482): its `-e` flags SHALL name only
  `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM`, `THE_LOOP_CLI_CONFIG` and the non-secret
  names `env.sessionPassthrough` admits — a credential name (any `*tokenEnv`/`*secretEnv`
  value, or a default such as `GH_TOKEN`) is refused there with a warning. Every other
  name [`env.file`](../config/cli/index.md) declares, and every credential name, SHALL be
  removed from the harness's environment (`env -u NAME …` before the harness, and the
  tmux client run without them), so a pane inherits none of them from a tmux server the
  daemon started. No credential value reaches any argv, including the argv a tmux server
  keeps as its name when a spawn starts it (issue-485).
- WHEN `env.sessionCredentials` names a credential (issue-533) THEN a session whose
  work item it admits SHALL hold it. The value comes from its `from` source, read at
  spawn. It is delivered through a per-spawn `0600` file under
  `<state.root>/local/session-credentials/`, which the pane reads and deletes before it
  `exec`s the harness. It SHALL NOT appear on any argv, in the tmux client's environment
  or in any tmux environment (global or session). Every entry's `name` and `from` stays
  removed from any pane it does not admit. Unset: today's boundary, unchanged. The
  `repositories` scope governs delivery only: sessions share a Unix user, so a
  concurrent session can read another's `/proc/<pid>/environ`. It is not isolation.
- WHEN a session sends the service text (ask, reply, comment, ticket or PR title/body,
  force/skip reason) THEN every configured session credential value SHALL be masked as
  `<redacted:session-credential>` before anything is posted or logged. The event log
  SHALL mask every value its process has handed over or resolved.
- WHEN a session is spawned THEN each passthrough value SHALL be read **at spawn time**
  (issue-410) — from `env.file` when it declares the name, else the daemon's
  environment — rather than inherited from the tmux server's long-frozen copy. A tmux
  below 3.2 (no `new-session -e`) keeps its existing single warning and is still
  stripped.
- WHEN a session-side verb (`ask`, `comment`, `ticket …`, `pr …`) runs in a session the
  daemon spawned AND no service answers THEN it SHALL fail with a message naming the
  service and how to start it, never run in-process (issue-482); `ask` is served at
  `POST /api/v1/sessions/ask`.
- WHEN an operator runs `the-loop sessions restart --all` (or names work items) THEN each
  **running** session SHALL be relaunched in place — `respawn-pane -k`, so the tmux
  session and window keep their identity and an attached client is not dropped (the
  pane's scrollback is cleared, as a fresh session's would be) — **resuming** its
  recorded conversation in its recorded working directory, on the session environment
  the config declares now (issue-482: the passthrough forwarded, every other name kept
  out — which is also how a pane an earlier version handed a token is cleared). A session
  that is not running is skipped rather than started, and one whose conversation cannot
  be resumed is left running rather than replaced with a blank one.
- WHEN a session has been relaunched THEN its new process's environment SHALL be read
  back and compared with the boundary: a session still on a retired value, or still
  holding a kept-out name, is **named, with
  the variables that differ**, and the command exits non-zero. A host that will not
  report a process's environment yields `unverified`, which does not fail the run.
  No environment **value** is ever printed — a variable is identified by name and by a
  truncated SHA-256 fingerprint.
- WHEN running sessions hold a forwarded value that differs, or a name a session must not
  hold (issue-482), THEN
  [`the-loop status`](../cli/commands/status.md) SHALL carry one line saying how many, and
  the command that fixes it — and nothing at all when they do not. It never moves the
  exit code: `status`'s contract is "every enabled *service* is running".
- A registry record SHALL carry no `runner` field (issue-156). A record with an empty
  `tmuxTarget` — one self-registered via `the-loop sessions register`, or written
  before issue-156, an old `runner: "process"` record included — SHALL be healed
  **lazily**: its next dispatched event takes the respawn path above, resuming the
  recorded conversation when possible and starting a fresh one otherwise. There is no
  migration tool, and pre-issue-156 registry files remain readable as they are.

### Session states and the watcher (issue-551)

> [decision-155](../decisions/decision-155.md) ·
> [the Stop gate](process-graph.md#the-stop-gate-issue-429-issue-551) ·
> [`routing.watchdog` and `routing.asks`](../config/cli/routing-options.md#idle-sessions-and-unanswered-questions)

A session never goes idle unnoticed. The session's harness records when each turn starts
and ends. One watcher in the control-plane service reads those records, nudges an idle
session, and tells a person when the nudges do not restart it.

#### Turn records

- A session's harness SHALL record each turn through two plugin hooks. The turn-start
  hook (`hooks/the-loop-turn-start.py`) runs `the-loop sessions turn-start`, which
  records `session.turn_started`. The Stop hook asks the Stop gate, which records
  `session.turn_ended` with the reason the stop was allowed.

  | Harness | Turn start | Turn end |
  |---|---|---|
  | Claude Code | `UserPromptSubmit` | `Stop` |
  | Codex | `UserPromptSubmit` | `Stop` |
  | Cursor | `beforeSubmitPrompt` | `stop` |

- For a Codex session the daemon hosts, the-loop SHALL install both hooks in
  `$CODEX_HOME/hooks.json`, beside each other. See § Codex hosting.
- The turn-start hook SHALL never block or delay a prompt. Every path exits 0. Claude
  Code and Codex get no output, and Cursor is answered `{"continue": true}`. A missing
  CLI, an unknown work item and a slow service are silent no-ops.
- Both hooks SHALL act only when `THE_LOOP_WORK_ITEM` is set. The service answers them
  only for a work item that has a live registered session. For any other work item the
  turn-start hook does nothing. The Stop hook does not stop there: it falls back to
  `the-loop check --recompute`, which still judges the work item and can refuse the
  stop. That path records nothing. See
  [process-graph](process-graph.md#the-stop-gate-issue-429-issue-551).

#### The states

Every status surface, the Stop gate and the watcher read one derivation of the event
log, so they cannot disagree about a session.

```mermaid
stateDiagram-v2
  [*] --> NotWatched: no turn record
  NotWatched --> Working: turn_started
  Working --> Waiting: turn_ended (human-gate, complete, graph-wait,<br/>open-ask, declared-wait, background-work)
  Working --> Idle: turn_ended (exit-met, inconclusive, gate-gave-up)
  Waiting --> Idle: the reason lapses (ask closed,<br/>wait over, background limit reached)
  Idle --> Stalled: idle threshold passes
  Stalled --> Stalled: nudge, then one notice
  Waiting --> Working: turn_started
  Idle --> Working: turn_started
  Stalled --> Working: turn_started (stall_ended)
```

- **Working**: the last turn record is a start.
- **Waiting**: the last turn ended for a reason that is still in effect.
  - `human-gate`, `complete` and `graph-wait` have no time limit.
  - `open-ask` lasts until every open ask that carries an ask id is closed. A session
    can have several asks open at once. A reply, or an authorized person's delivered
    comment or review, closes all of them. A default being taken closes the one ask it
    names. The status surfaces show this state as `asked`. An ask recorded by an older
    version, with no id, holds no wait, as it excuses no stop.
  - `declared-wait` lasts until the wait's stated end.
  - `background-work` lasts `routing.watchdog.maxWaitSeconds` from the turn's end.
- **Idle**: the turn ended and no reason is in effect. Idle starts at the moment the
  reason lapsed, not at the turn's end. A turn that ended with `exit-met`,
  `inconclusive` or `gate-gave-up` is idle from its end.
- **Stalled**: idle for `routing.watchdog.idleSeconds` or longer. One case never
  becomes a stall: a turn of a pull request's own session that ended `inconclusive`
  with no node on record. The Stop gate reads the outer loop, which has no position
  for a pull request's ref, so nothing says work is owed. That session stays idle, and
  the surfaces say that the-loop cannot tell where it stands. A work item's own session
  whose turn ended that way does become a stall: its state could not be read, which
  the session itself can cause by removing the file. The surfaces show it as stalled
  and say that the-loop cannot tell where the work item stands.
- WHEN the pointer moves after the last turn record, and no turn has started since,
  THEN the state SHALL follow the pointer. The session is idle at the new node from
  the moment of the move (reason `pointer-moved`), unless the graph parked that node
  for this visit. A parked node is waited on with no time limit:
  - reason `human-gate` when the node is a person's. The graph parks a human-owned
    node as it is entered, and records that park just before the move.
  - reason `graph-wait` when the node's exit reported a wait. The graph parks an
    agent's node that way too, so this park does not say that a person owns the node.

  A park belongs to one visit. WHEN the pointer moves to another node THEN the park
  SHALL be forgotten, so a later return to that node is idle and can be nudged.
- **Not watched**: the session has no turn record. Its harness hooks are not
  installed, so the watcher leaves it alone and every surface says `not watched`.

#### The watcher

- The watcher SHALL run as one thread of the control-plane service, on a fixed
  30-second tick, whichever ingress is on (webhook receiver, poller or gateway). It
  SHALL look at every live session in the registry, and at each pull request's own
  session beside it. A manager-role service runs it for its own sessions, as a worker
  does.
- The watcher SHALL read the config again on every tick. A change to `routing.watchdog`
  or `routing.asks` in the file takes effect on the next tick, with no restart.
- The watcher remembers an act only through its record in the event log. WHEN the event
  log is off, or the service writes to a file other than the one the watcher reads,
  THEN the cycle SHALL do nothing, and one warning in the service log SHALL say so.
  WHEN the record of one act cannot be written THEN that act SHALL NOT happen.
- Just before it performs an act, the watcher SHALL read that work item's records again
  and SHALL perform the act only if they still owe it; an act no longer owed is dropped,
  and the next tick decides afresh.
- WHEN a session is stalled THEN the watcher SHALL paste a nudge into it and record
  `session.nudged`. It SHALL nudge again each idle threshold after its last nudge, up
  to `routing.watchdog.maxNudges` nudges.
- `the-loop sessions stop-check` SHALL first check the code walkthrough of the checkout
  it is run in (issue-568, [decision-163](../decisions/decision-163.md)). WHEN a page
  there no longer matches the code THEN the verb SHALL rebuild it and answer `refuse`
  with `reason: "walkthrough-stale"`, until the explanations are written and the folder
  is committed. A work item with no walkthrough is not checked, and `--gave-up` skips
  the check.
- The nudge SHALL be a fixed text (`cli/the_loop/prompts/watchdog/`) with the idle
  minutes, the node, the command that resumes it, the work item's ref and the three
  ways out the Stop gate names. It SHALL carry no ticket text and no comment text.
  WHEN the turn ended with `exit-met` THEN the nudge SHALL tell the session to claim
  the node instead. WHEN the session's last default was taken while it could not be
  told THEN the nudge SHALL also carry that default, quoted in a fence as the
  session's own earlier words (see § Ask deadlines).
- WHEN the nudges are spent AND the session is still idle one threshold later THEN the
  watcher SHALL record `session.stalled` and publish it once. See
  [channels](channels.md) for the notice.
- **The nudges and the one notice are a budget of the node visit, not of the idle
  period.** A nudge starts a turn, so a session that answers each nudge with one empty
  turn would otherwise be nudged forever. The budget SHALL reset only on one of three
  records: the pointer moved, the dispatcher delivered an authorized person's comment
  or review (`session.ask_answered`, or a `dispatch.succeeded` that names an actor), or
  a `session.reply_sent` that names an `authorized_actor`. Only the inbound channel
  pipeline writes that field, for a member it checked against the allow-list. A reply
  made through `POST /api/v1/sessions/reply`, the MCP tool, the SDK or the CLI carries
  no such field, because the service authenticates no caller and a session can call
  the operation itself. Such a reply closes the open asks and resets nothing.
- Each nudge SHALL be recorded before it is pasted, and that record has no `delivered`
  field. WHEN the paste fails THEN a second `session.nudged` record SHALL follow, with
  the same `stall_id` and `nudge` and with `delivered: false`. The two records are one
  nudge of the budget.
- **Only a turn start ends a stall.** WHEN a session that was nudged or notified starts
  a turn THEN the watcher SHALL record `session.stall_ended` with how long the session
  was idle. An inbound event that is refused before delivery starts no turn, so it does
  not end the stall and does not reset the budget.
- The watcher SHALL NOT nudge a session that is working or waiting, or one that has no
  turn record. It SHALL send neither a nudge nor a notice to a session that is paused
  or has no tmux target on record, and none when the recorded node is a human-owned,
  code or terminal node.
- WHEN the stalled session's node cannot be resolved (no node is on record, or the
  graph does not have it) THEN the watcher SHALL send the notice with no nudge.
- WHEN the turn of a work item's own session ended `inconclusive` with no node on
  record AND the session is idle past the threshold THEN the watcher SHALL send the
  notice once per budget window, with no nudge. That notice SHALL say that the-loop
  cannot tell which step the session is at, and SHALL NOT say that work is owed.
- WHEN a nudge finds the session's tmux session gone THEN that one attempt SHALL be
  recorded as any failed nudge is, so it counts toward the budget, and the notice
  SHALL follow in the same cycle.
- A pull request's own session SHALL be judged on its own turn records. The watcher
  SHALL send it no nudge, because the node facts it reads are the outer loop's. The
  Stop gate cannot place such a session on a node, so its turns record no node.
  - WHEN such a turn ended `inconclusive` THEN the session SHALL never become a stall,
    and no notice is owed. This holds for a pull request's own session only.
  - WHEN such a turn ended for another reason (for example `open-ask`) and the session
    is then idle past the threshold THEN the watcher SHALL send the notice, and still
    no nudge.

  The ask deadlines and the end of a stall apply to it as to any session. **Known
  limit:** the node of a pull request's inner loop is not judged. A pull request's own
  session whose stop ended `inconclusive` with inner-loop work owed is not nudged, and
  no person is told.
- IF `routing.watchdog.enabled` is `false` THEN the watcher SHALL send no nudge and no
  notice. The Stop gate, the turn records, the end of a stall and the ask deadlines
  below SHALL still work.

#### Ask deadlines

- WHEN an open ask's deadline passes (`the-loop ask --default … --after …`) THEN the
  watcher SHALL tell the session to proceed with its default, record
  `session.ask_default_taken` and publish it. The message quotes the default inside a
  fence, as the session's own earlier words, and says that it is not an approval. No
  gate reads the record, so a default never answers a human gate.
- The ask SHALL close exactly once. The record is written before the session is told,
  and has no `delivered` field. WHEN the session cannot be told THEN the record SHALL
  still be written, with `delivered: false`: on the record itself for a session that is
  paused or has no tmux target, and on a second record for a paste that failed.
- WHEN the session could not be told THEN the published note SHALL say that the default
  applies and that the session has not been told. It SHALL NOT say that the session
  went ahead. The next nudge the watcher pastes into that session SHALL carry the
  "proceed with your default" text, once, and its record names the ask in
  `default_of`. A `session.reply_sent` or `session.ask_answered` record before that
  nudge cancels it.
- The default SHALL hold no character that does not print, except line breaks and
  tabs. `the-loop ask` drops the C0 and C1 control characters, DEL and the Unicode
  format characters (the bidirectional overrides and the zero-width characters among
  them) before it records the default, and a space that is not the ASCII one becomes a
  space. The watcher applies the same rule again to the text it pastes, so an ask
  recorded before this rule existed is covered. An escape sequence in a default could
  otherwise end the paste early. The declared wait's condition and the status lines
  use the same rule.
- A session MAY have several asks open at once, and at most one of them with a
  deadline. `the-loop ask --after` SHALL be refused while another ask with a deadline
  is open for the work item, and at a step where a default was already taken with
  nobody answering. An ask without `--after` is never refused for either reason. Each
  ask has its own id and its own reminder. A default being taken SHALL close the one
  ask it names.
- WHEN an authorized person's comment or review is delivered THEN the dispatcher SHALL
  record `session.ask_answered` for the work item and for each of its pull requests
  that the delivery belongs to and that has an open ask: the session's own work item,
  the conversation that received the event, and the issue or pull request the person
  wrote on. The record SHALL close **every** open ask of that ref and cancel their
  defaults. So an ask made with `--work-item` naming a pull request is closed by an
  answer on that pull request, and by one on its work item when both are in the same
  delivery. A person spoke, and a default taken over their words is the worse mistake.
- A comment the dispatcher refuses writes nothing, so an unauthorized reply never
  stops a default. An answer that arrives after the default was taken is delivered as
  any comment is.
- WHEN an ask with no deadline has been open for `routing.asks.reminderSeconds` THEN
  the watcher SHALL record `session.ask_reminded` and publish it, once per ask.
- A default without a readable deadline SHALL never be taken.
- WHEN the question reached nobody (the comment was not posted and no channel took it)
  THEN the ask SHALL be recorded without a deadline, its default SHALL never be taken,
  and the command's output SHALL say so.
- **One default per step.** WHEN a default was taken for a work item and neither the
  pointer has moved nor an authorized person's comment, review or channel reply has
  reached the session since (the records that reset the nudge budget) THEN
  `the-loop ask` SHALL refuse another ask that carries `--after`,
  and SHALL tell the session to ask without `--after` and wait for a person. An ask
  without `--after` SHALL always be accepted. Without this a session could go on with
  no person for as long as it kept asking.
- An ask recorded without an `ask_id` (asked by a version before this one) SHALL stay
  visible as an open question. It SHALL excuse no stop, its default SHALL never be
  taken and it SHALL get no reminder.
- `the-loop ask` SHALL refuse a `--default` longer than 600 characters and an `--after`
  longer than 7 days.

#### The declared wait

- A session that waits on something that is not a person SHALL say so with
  [`the-loop wait`](../cli/commands/wait.md)
  `--work-item <ref> --for <condition> --until <duration>`, which records
  `session.wait_declared`.
- A declared wait SHALL cover **one stop**: the stop that ends the turn it was made
  in. A later turn that still waits declares again.
- the-loop SHALL refuse a wait longer than `routing.watchdog.maxWaitSeconds`, a wait
  on a human-owned node, an empty condition or one over 200 characters, and a ref that
  is not the session's own. A refusal records nothing.
- The condition SHALL be recorded as one line of printable words: every run of
  whitespace and control characters becomes one space, because the status surfaces
  print it inside a line of a terminal.
- WHEN the wait ends THEN the session SHALL be idle from that moment.

#### Restarts

- The watcher SHALL keep no state of its own. Each tick it derives every session's
  state from the event log, and an act is owed only while the log holds no record of
  it. A restarted service therefore resumes every stall and every deadline, and
  repeats no nudge, notice, default or reminder.

### Ownership, the saved state and standing down (issue-566)

> [decision-160](../decisions/decision-160.md) ·
> [`checkpoint`](../cli/commands/checkpoint.md) ·
> [local ownership](../cli/state.md#local-ownership) · [instances](instances.md)

One instance works a work item at a time. One comment on the ticket says which, and
every instance checks it before it acts for the item.

```mermaid
stateDiagram-v2
    [*] --> Owner: first session start,<br/>or checkpoint resume
    Owner --> Saved: checkpoint save
    Saved --> Owner: checkpoint resume here
    Owner --> StoodDown: a check finds another owner
    Saved --> StoodDown: the check at daemon start<br/>finds another owner
    StoodDown --> Owner: checkpoint resume here
```

#### The ownership comment

- WHEN the first session of a work item starts THEN the instance SHALL create one
  **ownership comment** on the ticket, on GitHub or on Jira. The instance SHALL change
  that comment in place and SHALL NOT post a second one.
- The comment SHALL carry two invisible markers: the agent-comment marker, so that no
  instance reads it as an event, and `the-loop:ownership`, by which it is found. On Jira
  both take the bracketed form that the-loop's other markers take there.
- The comment SHALL state, as visible text with one field per line: `Owner` (an instance
  name), `State` (`working` or `saved`), `Changed` (UTC, to the second) and one
  `Checkout` line per checkout (`work item` or `PR #<n>`, the repository, the branch).
- A comment SHALL be an ownership comment only when its whole body is that form: the
  heading, the fields in order, the attribution and the two markers, and nothing else
  but trailing white space.
- A comment that carries the marker and is not the form SHALL be judged from its own
  text, the same way for every reader. WHEN it has the comment's skeleton (the heading on
  its first line and the ownership marker on a line of its own below it) THEN it is the
  ownership comment damaged, for example by a note typed between its fields or after its
  markers. WHEN no ownership comment is newer THEN ownership SHALL be unreadable for every
  instance and every `checkpoint` verb, until a trusted account repairs the comment or
  deletes it. WHEN the comment has no skeleton (a reply that quotes the ownership comment
  in a code fence, in a block quote or inside a longer message) THEN it SHALL be ignored,
  also when it is the newest marked comment.
- WHEN the comment that an instance recorded as the lease still carries the marker and is
  no longer the form THEN ownership SHALL be unreadable for that instance, whatever is left
  of the skeleton. The `checkpoint` verbs SHALL name the recorded comment on every read
  and write.
- An ownership comment SHALL count only when the provider's own metadata names the-loop's
  account or an authorized user as its author and, when the comment was edited, as its
  last editor. The text of a comment SHALL NOT decide who wrote it.
- WHEN a marked comment by a trusted author was last edited by someone who is not
  trusted, and no ownership comment is newer, THEN ownership SHALL be unreadable until a
  trusted account edits the comment or deletes it. The edited text SHALL NOT be believed,
  and the comment SHALL NOT be treated as absent.
- On GitHub the last editor SHALL be the editor of the latest edit that GitHub records.
  WHEN GitHub records no edit of the comment THEN the author alone SHALL decide. The time
  of the edit SHALL NOT be compared with the time the comment changed. WHEN the editor
  cannot be looked up THEN ownership SHALL be unreadable, and the next check asks again.
- WHEN the provider cannot say which account is the-loop's own, and a comment's author is
  not an authorized user, THEN ownership SHALL be unreadable, and the instance SHALL NOT
  post an ownership comment. The instance SHALL log this once, not once per event.
- WHEN a work item is on a host the instance is not configured for THEN the instance SHALL
  send no request to that host, and ownership SHALL be unreadable.
- WHEN two valid ownership comments exist THEN the most recently updated one SHALL win,
  and `checkpoint show` SHALL report the other.
- An instance with no `instance.name` SHALL be named `default` in the comment.
- The lease SHALL have no expiry and no heartbeat. Only a `checkpoint` verb changes the
  owner or the state; the owner's check may update the list of checkouts.
- A write to the comment SHALL read it immediately before and SHALL read it again after.
  It SHALL refuse, and write nothing, when the comment is no longer the one the decision
  was made on: another owner, or the same owner in another state. `save` and `resume`
  SHALL also refuse when the `Changed` time moved. An instance that does not find its
  own name in the second read SHALL undo what it started and stand down.
- WHEN the write of `checkpoint resume` is refused THEN `resume` SHALL decide again from
  the comment as it is now. An owner that went back to `working` SHALL need `--take-over`
  like any other working owner.

#### The check

- The instance SHALL check ownership at three moments: at daemon start, for every work
  item it holds a live session record for, a saved one included; for each event, in the
  item's worker, before the acknowledging reaction; and before each start, respawn or
  paste that is not that event (a graph assignment, an owner notification, a watcher
  nudge, a respawn, an operator's `sessions reply`, `restart`, `start` or `resume`).
- An answer SHALL be used for one act only. The worker MAY use the read that the intake
  made for the same delivery, for 15 seconds. Every other start, respawn or paste SHALL
  read the ticket itself, however recent the last answer is.
- A saved or stood-down item SHALL cost no provider call per event: the instance refuses
  it from its own record.
- The event intake SHALL make no provider call for an ordinary event: it drops an event
  for a saved or stood-down item from the local record and queues every other one.
  WHEN the intake itself acts for the event (a control command, a quiz event, a close or
  a reopen) THEN it SHALL read ownership first, within five seconds.
- WHEN that read does not answer in time, or fails at the provider, THEN the intake SHALL
  NOT act and SHALL NOT drop the event. It SHALL hand the rest of the event's intake to a
  thread of its work item (`dispatch.intake_deferred`) and return at once. That thread
  SHALL repeat the check with the normal timeout and the normal retries. Only the answer
  of a completed check (another owner, saved, or unreadable after the retries) SHALL
  settle the event.
- The events of one work item SHALL keep their order: WHILE an item has deferred events
  waiting, a later event for that item SHALL go behind them.
- The check at daemon start, and the check in every `checkpoint` verb, SHALL read every
  comment of the item. The check for an event SHALL read the known ownership comment and
  the comments changed since the last check, and SHALL fall back to a full read when the
  known comment is gone or the provider cannot list comments by change time. The last
  editor of an edited comment SHALL be read once for each change of that comment.
- WHEN the read for an event fails at the provider THEN the worker SHALL read again, at
  most twice more, before it answers that ownership cannot be read.
- WHEN ownership cannot be read THEN the instance SHALL NOT act for the item. The event
  SHALL be dropped as `dispatch.dropped` with reason `ownership-unreadable`, and the
  next event SHALL check again.
- WHEN another instance owns an item of which this instance holds nothing THEN this
  instance SHALL remember that answer for 60 seconds.
- One lock per work item SHALL be shared by the daemon and the CLI on a machine. The
  daemon SHALL hold it from the check until the act the check allowed is done. `save`
  SHALL hold it for its whole run, the wait for a running turn included. `resume` SHALL
  hold it from its read of the comment to its last paste.
- WHEN the lock is not free in time THEN the instance SHALL NOT paste or write for the
  item. A daemon act that is not an event SHALL wait up to 120 seconds, an operator's
  session verb up to 10 seconds, and a `checkpoint` verb up to 120 seconds. The watcher
  SHALL NOT wait for the lock: it skips the item for that cycle.
- A held lock SHALL NOT be read as an answer about ownership. It has a bound and a
  reason of its own. The worker that holds an event SHALL wait for the item's lock for
  up to 1020 seconds and SHALL log once that it waits. The bound is the 900 seconds that
  a caller allows one `checkpoint` operation plus the default 120 seconds of waiting for
  a turn. WHEN that time passes THEN the event SHALL be dropped as `dispatch.dropped`
  with reason `item-busy`, with a warning that names the item.
- WHILE it waits, the worker SHALL read the item's local standing before each try. A
  `save` that began meanwhile therefore ends the wait at once, with reason `item-saved`.
- WHEN the intake acted without the lock and then pastes or writes THEN that paste SHALL
  wait for the lock itself. It SHALL be refused only when the item is saved, owned by
  another instance or unreadable, or when the lock stays held for the whole wait.
- WHEN the daemon stops THEN it SHALL report, with the events still queued, each event
  whose deferred intake is not finished and each event whose worker still waits for the
  lock, and SHALL NOT act on a reported event afterwards.

#### The saved state

- WHEN `checkpoint save` marks an item saved on an instance THEN that instance SHALL be
  silent for the item: it SHALL deliver no event to its sessions, post no reaction and no
  reply, send no nudge and start no session. An event for the item SHALL be dropped as
  `dispatch.dropped` with reason `item-saved`.
- The saved state SHALL be decided from the instance's own record, without reading the
  ticket for an event, and SHALL survive a daemon restart.
- At daemon start the instance SHALL read the ticket of each saved item once. WHEN the
  comment names another instance THEN this instance SHALL stand down for the item. WHEN
  the comment still names this instance, is absent or cannot be read THEN the item SHALL
  stay saved.
- WHEN a check finds that the comment names this instance as `saved` and the local record
  does not say so THEN the instance SHALL record the saved state and pause the item's
  sessions.
- A saved session SHALL stay as a pause leaves it: the tmux session and the harness
  process keep running.
- Only `checkpoint resume` on that instance SHALL end the saved state. For a saved or
  stood-down item, `sessions start`, `sessions resume`, `sessions restart` and
  `sessions reply` SHALL refuse, change nothing, and name `checkpoint resume`. For every
  other item those verbs SHALL first read the ownership comment: they stand down and
  refuse when it names another instance, and refuse when it cannot be read or when
  another operation holds the item's lock.
  `sessions restart --dry-run` SHALL NOT read the ticket and SHALL NOT stand the instance
  down. WHEN `sessions restart` leaves a session alone because ownership could not be
  confirmed THEN it SHALL exit non-zero, under `--all` too.
- `sessions list` SHALL show `saved <time>` or `owned by <instance>` for such an item.

#### Standing down

- WHEN a check finds that the ownership comment names another instance THEN this
  instance SHALL stand down for the item: it SHALL pause the item's sessions, record
  the standing `stood-down` with the owner's name, emit `checkpoint.stood_down`, and
  write nothing to the ticket.
- A stood-down instance SHALL drop every event for the item as `dispatch.dropped` with
  reason `not-owner`, and SHALL NOT end the sessions or delete the checkouts.
- A stood-down instance SHALL stay stood down until `checkpoint resume` runs on it. The
  comment naming it again SHALL NOT be enough.

## Design

[`docs/specs/issue-32/design.md`](../specs/issue-32/design.md) ·
[decision-021](../decisions/decision-021.md)

## Sessions that are not a work item's

Since issue-277 tmux hosts a second kind of session:
[standing sessions](standing-sessions.md), which belong to no work item and are addressed
by name (`loop-standing-<name>`). They share this runner and the harness adapters, and
nothing else: they have their own registry, their own verbs, and no path from a routed
GitHub event. Everything on this page about how a pane is spawned, pasted into,
terminated and retained applies to them; everything about *which work item* an event
belongs to does not.

- WHEN a work item is armed and its graph pointer parks on a **human gate that is the
  graph's own start node** THEN no session SHALL be spawned (issue-358, R8): the gate's
  work is the daemon's — `phase-selection`'s checklist is posted through the CLI's github
  integration, not by an agent — so a session would only sit at it, on whatever model the
  harness defaults to. The session is spawned once an authorized reply unparks the
  pointer, and it then already carries the model that gate froze. Deferral applies **only**
  while the pointer has never left the start node and that node waits on a human: a
  mid-graph work item always spawns and respawns, an inner PR loop is untouched, and every
  existing graph-link skip path means nothing is deferred. An armed work item with no
  session is followed with `the-loop check`, not `sessions list`.
  A CLI/API `sessions start` at this gate returns success with effect `waiting`
  and preserves its start request. Answering the gate then launches the session;
  an actual failed spawn still returns failure and clears the request.
- WHEN a session is spawned or respawned — on a work item's first event, by the reply
  that answers its human start gate, on a respawn, or for a pull request endpoint — THEN
  it SHALL be launched with the harness's **launch arguments**: `harnesses[].args` when
  that entry declares a list, else the deprecated `routing.harnessArgs.<harness>`,
  resolved once (`modelchoice.launch_args`) and built into every adapter the daemons,
  a reload, `the-loop models check` and the standing sessions use (issue-377). A harness
  declared in both homes launches on the new one, never the union, and the conflict is
  reported. Nothing declared launches bare; the-loop never adds a permission flag.
- WHEN an authorized reply unparks a work item from its human start gate THEN the session
  spawned by that same event SHALL be resolved **after** the gate is advanced and from
  the checkout just prepared, so it is launched with the model and effort that reply
  froze and its record says so (issue-377 — until then the adapter was resolved before
  the gate, so the first session carried neither the choice nor, when the arguments
  lived in `harnesses[].args`, the arguments).
- WHEN a session is spawned or respawned for a work item that froze a **model** or an
  **effort level** at `phase-selection` THEN it SHALL be launched with those same launch
  arguments followed by the model's and then the effort's (issue-358) — the choice path
  starts from the adapter the no-choice path launches on, never from a second read of the
  config (issue-377). Both are
  re-validated on the way in — against what the operator declares *now*, and against the
  probed availability matrix — so a hand-edited state file, a withdrawn declaration or a
  model this machine's harness has started refusing resolves to the harness's own
  arguments unchanged (plus its default model, below), and a refusal is said out loud
  rather than left to a dead pane.
- WHEN a work item's session is launched with **no model of its own** — `the-loop do`,
  `contribute`, `review`, a `phase-selection` reply with no model ticked, or a frozen
  model that failed re-validation — AND its harness's `harnesses[]` entry declares a
  `defaultModel` THEN it SHALL be launched with that harness's model flag and the default
  after the launch arguments, and the record, the spawn event and the lifecycle hooks
  SHALL name it (issue-451). The default is the operator's, read at launch and never
  frozen into the work item; it is held to the model-name grammar on read, applied only
  on its own harness, probed by `the-loop models check`, and dropped like a refused
  choice when the harness refuses it. With no `defaultModel`, no model flag is passed and
  the harness's own settings decide, as before.
- WHEN a work item's session is spawned fresh THEN it SHALL be spawned on the **harness**
  its `phase-selection` reply froze (issue-440), re-validated on the way in — declared in
  `harnesses[]`, an adapter on this machine, and able to host a session — and otherwise on
  the default: the hosting `harnesses[]` entry marked `default: true`, else
  `routing.defaultHarness`. It is launched on that harness's own launch arguments, so no
  other harness's arguments travel with the choice, and the record, the spawn event and
  the lifecycle hooks name it. A respawn keeps its session's recorded harness: a
  conversation cannot be resumed in another one, so a changed harness applies to the next
  fresh session (after `the-loop sessions reset`).
- WHEN a live session is running with arguments its work item no longer resolves to THEN
  the next event SHALL **re-launch** it, resuming the conversation, rather than being
  delivered into it. Compared against what was *recorded at launch*, never against the
  config, so a session registered before the-loop recorded any of this is left alone.
- WHEN a session is registered THEN its record SHALL carry the `model`, `effort` and
  `harnessArgs` it was launched with, each omitted when empty, and `the-loop sessions list`
  SHALL show the model (with the effort beside it) — so "what is this running on?" is
  answered without attaching to a pane. The `session.spawned`, `session.respawned` and
  `session.pr_spawned` events SHALL carry the same `harness_args` (and `model`/`effort`
  where a work item has them), so the question is answerable from `events.jsonl` alone
  (issue-377).

## History

| Work item | What changed | Links |
|-----------|--------------|-------|
| issue-568 | **A turn does not end over a stale walkthrough** (2026-12-12): `sessions stop-check` rebuilds a stale page in the session's checkout and refuses the turn until it is explained and committed. One place for all three harnesses. | [spec](../specs/issue-568/), [code walkthrough](code-walkthrough.md), [decision-163](../decisions/decision-163.md) |
| issue-566 | **One owner per work item** (2026-12-07): an ownership comment on the ticket, created at the first session start and edited in place, names the instance that works the item and says `working` or `saved`; every instance checks it at daemon start, for each event in the item's worker and before each start, respawn or paste that is not that event, and fails closed when it cannot be read; a damaged ownership comment makes ownership unreadable for every reader, and a quote of one is ignored; `checkpoint save` makes an instance silent for the item until `checkpoint resume` runs there; an instance that finds another owner pauses its sessions and stands down; `sessions start`, `resume`, `restart` and `reply` refuse a saved or stood-down item | [spec](../specs/issue-566/), [decision-160](../decisions/decision-160.md), [`checkpoint`](../cli/commands/checkpoint.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/566) |
| issue-564 | **A respawn re-prepares a missing checkout** (2026-12-04): after `sessions cleanup` deleted a work item's checkout, the next event respawned the harness into the missing path; tmux fell back to `$HOME`, the harness stopped at its folder-trust prompt, and the log still said `workspace.trusted` and `session.respawned`. The respawn now prepares the checkout again (`workspace.prepared`, `respawn: true`) or fails visibly (`session.respawn_failed` plus one comment on the work item, no retry); trust is never seeded for a missing directory; and the tmux runner refuses to spawn into one | [spec](../specs/issue-564/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/564) |
| issue-551 | **A session never goes idle unnoticed** (2026-11-20): harness hooks record each turn's start and end; one watcher in the control-plane service derives every session's state from the event log, nudges a stalled session up to `routing.watchdog.maxNudges` times per node visit, then publishes `session.stalled` once; `the-loop wait` declares a wait that covers one stop; an ask's default is taken at its deadline and an ask with no deadline is reminded once. A session with no turn record is `not watched` | [spec](../specs/issue-551/), [decision-155](../decisions/decision-155.md), [process-graph](process-graph.md), [channels](channels.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/551) |
| issue-533 | **Opt-in session credentials, never on argv** (2026-11-17): `env.sessionCredentials` lets an operator hand sessions named credentials, each from its own daemon-side source (`from`, for a narrower token) and optionally scoped to `repositories`. The value reaches the pane through a `0600` file a fixed `sh` loader reads, deletes and `exec`s past, so it is on no argv and in no tmux environment. The drift check treats an inherited name as expected, so a rotation reads `stale`. The service masks every value in session text, the event log masks it too, and `status`/`sessions list` show who holds what by fingerprint | [spec](../specs/issue-533/), [config](../config/cli/index.md#env-sessioncredentials), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/533) |
| issue-482 | **A spawned session receives no secret** (2026-10-13, with [issue-485](https://github.com/MadaraUchiha-314/the-loop/issues/485)): `env.file` is the daemon's environment, not a session's. A pane gets the-loop's three identifiers plus the non-secret names `env.sessionPassthrough` lists (a credential name is refused); every other `env.file` name and every credential name is stripped with `env -u` and kept out of the tmux client's environment, so neither `ps` nor a tmux server a spawn started shows a token — before this, `-e GH_TOKEN=…` sat in the server's process name for days. Session-side verbs in a daemon-spawned session never fall back in-process, and `ask` got a service route (`POST /api/v1/sessions/ask`). `status` and `sessions restart` compare a pane against the boundary, so a pane an earlier version handed a token reads as stale until it is relaunched | [spec](../specs/issue-482/), [cli](cli.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/482) |
| issue-451 | **A default model per harness** (2026-10-02): `harnesses[].defaultModel` is the model a work item's session is launched on when it has none of its own — `do`, `contribute`, `review`, an unticked gate. `Dispatcher._resolved_choice` falls back to `modelchoice.default_model`, so the argv, record, spawn event and hooks carry it; the gate names it on the checklist and in the confirmation; `models check` probes it | [spec](../specs/issue-451/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/451) |
| issue-442 | The session announcement posts through the daemon's GitHub client on PyGithub under `integrations.github.api.tokenEnv` (2026-09-30), no longer through the operator's `gh`; a missing token is one warning per process | [spec](../specs/issue-442/), [decision-139](../decisions/decision-139.md) |
| issue-426 | **A work-item session is launched without Claude Code's question menu** (2026-09-28): in `work-item` mode the spawn, resume and `sessions restart` argv gains `--disallowedTools=AskUserQuestion` right before the prompt, so a question ends the turn instead of freezing the pane; `cli` mode is unchanged | [spec](../specs/issue-426/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/426) |
| issue-410 | **A session's environment is no longer frozen for its whole life** (2026-09-21): `the-loop sessions restart [--all\|--work-item …]` relaunches each running session in place (`respawn-pane -k`, resuming its conversation) on what `env.file` declares now, then **verifies** each one and exits non-zero on any that did not land; `the-loop status` carries a line when the fleet has drifted; and a spawn re-reads the file rather than inheriting the tmux server's long-frozen copy. Before this, rotating a credential left the service on the new value and every running session on the old one — the reporter's deployment looked healthy while 144 consecutive agent questions failed over three days. `envstate` is the new module, and no value reaches any output: a variable is named with a fingerprint | [spec](../specs/issue-410/), [cli](cli.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/410) |
| issue-405 | **A closure that reaches a session at its endgame is held** (2026-09-21, P2 of the 2026-09-20 run-3 e2e run): a live session standing on the graph's terminal node keeps its harness, checkout and record until it claims `graph complete` or `routing.tmux.finishGraceSeconds` (default 300) runs out — `session.closing`, then `session.autoclosed` with `waited_seconds`/`finished`; a reopen cancels the hold, the poller leaves a held item alone, everything else closes at once as before. `GraphContext` gained `terminal` and `delivered_by_merge`, and `session.autoclosed merged` is true for an issue whose recorded pull request merged. Before this the merge's `Closes #N` closed the ticket and the close path SIGTERM'd the session mid-summary | [spec](../specs/issue-405/), [report](../reports/e2e-slack-test-2026-09-20-run-3.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/405) |
| issue-440 | A work item picks its **harness** at `phase-selection` beside its model and effort, once two or more declared harnesses can host a session. `_spawn_for` resolves it after `on_arm` (`Dispatcher._harness_for`) and passes it to `_spawn_tmux`; a forged, undeclared or non-hosting harness spawns on the default, and the default is one rule shared with the gate | [spec](../specs/issue-440/), [process-graph](process-graph.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/440) |
| issue-377 | **Every session launches on the operator's declared arguments** (2026-09-18). `harnesses[].args` — the documented home since 16.0.0 — was read only on the model-choice path; the shared adapters both daemons build, `the-loop models check` and the standing sessions read the deprecated `routing.harnessArgs` alone, so a config that followed the deprecation warning launched every ordinary session bare and a released work item stalled on its first permission prompt. One resolver (`modelchoice.launch_args`) now feeds every adapter builder, `_adapter_for` derives the choice path from the adapter's own arguments, `_spawn_for` resolves the adapter **after** `on_arm` and from the checkout so the post-gate session carries the frozen choice, and the spawn events carry the argv | [spec](../specs/issue-377/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/377) |
| issue-368 | The machine-local record became a **map of sessions keyed by the ref each serves** (2026-09-15) — the work item's own and one per pull request — holding handles alone: the pull request's repository, number, URL and upstream state are the repository's facts and live once, in its `work-item-state.json`, joined by that same ref. The record also carries what this deployment has already mirrored of the work item's channel threads. A record written before the change is read as it was and rewritten as a map on its next save | [spec](../specs/issue-368/), [decision-128](../decisions/decision-128.md), [cli](cli.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/368) |
| issue-358 | A work item picks its **model** and **effort** at `phase-selection`, and the spawn now happens **after** that gate rather than before it: `graphlink.on_spawn` split into `on_arm` (enter the graph) and `on_spawn` (bind the session), so an armed item parked at a human start gate costs no tmux session and the first spawn already carries the frozen choice. `Dispatcher._adapter_for` resolves the choice like `_tmux_for` resolves `sessionPerPr`; the session record gained `model`/`effort`/`harnessArgs` | [spec](../specs/issue-358/), [decision-124](../decisions/decision-124.md), [process-graph](process-graph.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/358) |
| issue-317 | The spawn path opens the work item's channel conversations first: `Dispatcher` takes an injected opener (`channels.publishers.conversation_opener`), called with the ref at the top of `_spawn_for` — behind every refusal, before the checkout — and contained if it raises; both daemons and the core facade's dispatcher wire it | [spec](../specs/issue-317/), [decision-107](../decisions/decision-107.md), [channels](channels.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/317) |
| issue-277 | The runner learned to be addressed by **target** rather than by work item (`spawn_in`, `deliver_to`, `kill_target`, `terminate_harness_in`), so a session with no work item can be hosted the same way; the four work-item entry points delegate and keep their exact refusals. The first caller is [standing-sessions](standing-sessions.md) | [spec](../specs/issue-277/), [decision-099](../decisions/decision-099.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/277) |
| issue-240 | A read-only observer no longer blocks delivery: the submit keystroke is a second, unbracketed `paste-buffer` instead of `send-keys … Enter`, so no tmux command in the delivery resolves a client. tmux ≥ 3.7 refused `send-keys` with `client is read-only` whenever anyone was attached with `--read-only`, and `-t` could not avoid it — the guard tests the *target client*, which is resolved from `-c`/the current client | [spec](../specs/issue-240/), [webhook-triggers](webhook-triggers.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/240) |
| issue-186 | `the-loop cleanup` — a control keyword, a CLI/API/MCP verb and an authorized closure all release a finished work item's **local** resources: every endpoint's tmux session, the workspace checkout and the machine-local registry record, ignoring the two retention settings. The portable record is kept and nothing remote is touched; a closure that names no authorized actor defers to the keyword rather than destroying state on an unattributable event | [spec](../specs/issue-186/), [cli](cli.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/186) |
| issue-156 | Process runner removed; tmux is the only runner (2026-08-05): `routing.runner` left the schema (ignored with a warning), tmux became a required daemon dependency, registry records dropped their `runner` field, and a record without a `tmuxTarget` heals lazily through the respawn path on its next event | [spec](../specs/issue-156/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/156) |
| issue-154 | Fixed the tmux session name the-loop recorded and posted not being the one tmux gave the session: a slug's `.`/`:` are now rewritten to `_` (tmux's own `session_check_name`) where the name is minted and where a registry record is loaded, so the announced `tmux attach -t …` command resolves, probes stop reading a live session as absent, and `terminate_harness`'s guard rejects the target-grammar shape outright | [spec](../specs/issue-154/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/154) |
| issue-146 | Fixed a respawn colliding with the session it was replacing: an unanswered tmux probe is no longer read as "session gone", a **live** `loop-<slug>` occupant is delivered into rather than killed or spawned over, a `duplicate session` refusal is resolved once instead of recurring, and an unclearable dead occupant **skips** the event (`session-occupied`) instead of releasing it to fail identically forever | [spec](../specs/issue-146/), [decision-055](../decisions/decision-055.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/146) |
| issue-143 | The pre-spawn step now also enables the-loop's own plugin (`extraKnownMarketplaces` + `enabledPlugins` in the harness's user settings, `routing.harnessPlugins`), so a spawned session has the skill, commands and hooks the work-on prompt assumes instead of running the ticket as a plain agent; existing values are never overwritten | [spec](../specs/issue-143/), [decision-054](../decisions/decision-054.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/143) |
| issue-570 | Fixed a worktree spawn still stopping on Claude Code's trust dialog: Claude Code (2.1.345) reads the trust key of a worktree's **repository root**, so the pre-spawn step now also writes `hasTrustDialogAccepted` on the main worktree of the spawn directory's repository, under every `scope`; `/` and the home directory are refused, and a failed lookup changes nothing | [spec](../specs/issue-570/), [decision-165](../decisions/decision-165.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/570) |
| issue-136 | Fixed the pre-spawn trust write missing the checkout it was for: the trust key has a second reader that does **not** walk ancestors, so the default `scope: workspace-root` left every checkout of a repo shipping `.claude/settings.json` grants on the dialog. Both keys are now written on the exact spawn directory under every scope; `scope` only widens | [spec](../specs/issue-136/), [decision-052](../decisions/decision-052.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/136) |
| issue-137 | `sessions reset` ends a live session through that same close path and then **deletes** its registry record, so the work item starts over on a fixed CLI; a tmux session retained by policy outlives the record and is read back with `tmux attach -r -t loop-<slug>` | [spec](../specs/issue-137/), [decision-050](../decisions/decision-050.md), [cli](cli.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/137) |
| issue-106 | `paused` sessions (delivery suppressed, tmux session and conversation untouched) and `sessions stop`, which ends a session through the same close path a merge takes | [spec](../specs/issue-106/), [decision-040](../decisions/decision-040.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/106) |
| issue-104 | The session-announcement comment is now marked as the-loop's own, so the poller stops pasting "the-loop started an interactive session for …" into that very session | [spec](../specs/issue-104/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/104) |
| issue-32 | Introduced the tmux runner, `sessions attach`, the ttyd web terminal and dependency preflight | [spec](../specs/issue-32/), [decision-021](../decisions/decision-021.md) |
| issue-65 | Fixed `poll start` never launching ttyd (it shared the tmux runner but had no web terminal start/stop of its own); factored ttyd lifecycle into a shared `the_loop.runner` helper used by both `gh-webhook start` and `poll start` | [issue](https://github.com/MadaraUchiha-314/the-loop/issues/65) |
| issue-80 | Respawn a crashed/killed tmux session on delivery (deliver the pending event as the fresh TUI's boot prompt) instead of looping redeliveries into a session that no longer exists | [spec](../specs/issue-80/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/80) |
| issue-93 | Events on a PR linked to a GitHub issue reuse that issue's tmux session instead of spawning a second one for the PR's own ref | [spec](../specs/issue-93/), [decision-036](../decisions/decision-036.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/93) |
| issue-90 | Pre-seed the harness's own config before every spawn/respawn so a session starts working instead of stalling on the workspace-trust dialog (and, when bypass mode is already configured, its disclaimer) | [spec](../specs/issue-90/), [decision-037](../decisions/decision-037.md) |
| issue-86 | Keep a finished work item's tmux session (and, via `remain-on-exit`, its pane) instead of killing it, guarded by a pane-liveness check so the respawn path still fires; announce a first-spawned session's attach command as a comment on the work item | [spec](../specs/issue-86/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/86) |
| issue-94 | A retained session is now a **record, not a live agent**: closing the work item ends the harness in its pane (SIGTERM→SIGKILL, `killHarnessOnClose` / `harnessKillGraceSeconds`) with `remain-on-exit` re-set so the scrollback survives, and `sessions attach` forces read-only for a closed session | [spec](../specs/issue-94/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/94) |
| issue-89 | Respawn now **resumes** the dead session's harness conversation (`claude --resume`, id kept in the registry) instead of booting a blank one, verified by a liveness probe with a fresh-conversation fallback (`resumeOnRespawn` / `resumeProbeSeconds`, `session.resume_failed`) | [spec](../specs/issue-89/), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/89) |

## Codex hosting (issue-449)

Codex is a hosting harness and a one-shot critic. Declare `name: codex` under
`harnesses`, optionally with `default: true`, and choose its model/effort at the
normal phase-selection gate. Model selection uses `--model`; effort uses Codex's
`model_reasoning_effort` configuration overrides and remains availability-probed.

Codex assigns its own UUID. The first prompt carries the-loop's launch marker;
rollout discovery requires the matching marker and explicit absolute cwd metadata,
then binds the native
UUID when the next event arrives. Resume uses `codex resume <native UUID>` and
never `--last`. Missing or ambiguous identity produces an observable resume
failure and a fresh conversation, rather than resuming an operator's chat.
The rollout also supplies the Harness trace: messages, reasoning summaries,
tool calls and tool results map into the existing UI model while original
payloads remain available. Reads stay confined to `$CODEX_HOME/sessions` and
reject traversal, mismatched cwd and symlinks outside that store. An identified
rollout is remembered, and a rollout's metadata is parsed once per file version,
so lookups on the dispatcher's hot path do not rescan the whole store.

Environment preparation preserves existing `AGENTS.md` (or the higher-priority
`AGENTS.override.md`) and adds a managed instruction block pointing at the
bundled skill and command procedures. The block holds this machine's absolute
paths, so in a work-item checkout an untracked instructions file is added to
git's checkout-local `info/exclude` and never reaches the project's history; a
tracked one stays unchanged, with the managed block placed in Codex's global
instructions instead (`$CODEX_HOME/AGENTS.md` or its existing `AGENTS.override.md`).
Codex reads both global and project instructions. Explicit project-scope
installation still writes into the requested project. The CLI wheel and source
distribution both include these resources; a consuming repository need not
contain them. The Stop hook and the turn-start hook (issue-551) are installed in
`$CODEX_HOME/hooks.json`, so their definitions and trust review are stable across
worktrees. The gate is identified
by its script, so a daemon running from another interpreter or install path
replaces it rather than adding a second gate. It acts only when `THE_LOOP_WORK_ITEM`
is set. It returns Codex's `decision: block` with continuation feedback when the
current graph node has gate debt, and valid empty JSON when the turn may end.
The same attempt cap protects every harness.

**Review and trust both hooks once with Codex `/hooks` before unattended
execution.** No hook-trust bypass flag is added. Explicit hook/feature disablement
remains authoritative. `routing.harnessPlugins.enabled: false` opts out of the
instruction/hook setup; workspace trust has its separate opt-out. Sandbox and
approval flags are never widened. Trust writes validate TOML, preserve operator
entries, escape directory names, retain file modes and symlinks, serialize
concurrent writes, and reject blanket trust of `/` or the user's home directory
— including a linked worktree's main repository root. Every path reads
`$CODEX_HOME` the same way: whitespace stripped and `~` expanded.

The Codex protocol follows [the official hook documentation](https://learn.chatgpt.com/docs/hooks).
