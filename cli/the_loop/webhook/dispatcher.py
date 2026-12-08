"""Dispatch routed events to harness sessions: ordering, concurrency, policy.

One FIFO queue + one worker thread per active session, so a session's events
are strictly serialized (a harness session handles one resume at a time)
while different sessions dispatch in parallel, capped by a global semaphore.
Stdlib ``threading`` only — matches the existing ``ThreadingHTTPServer``.

Spec: docs/specs/issue-15/design.md §4 (requirements R3.2/R3.3, R5).
"""

from __future__ import annotations

import collections
import copy
import dataclasses
from contextlib import ExitStack
import logging
import os
import queue
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass, field, replace
from pathlib import Path
from string import Template
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Deque,
    Dict,
    List,
    Mapping,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
    Union,
)

from .. import (
    archive,
    envstate,
    eventlog,
    lifecycle,
    prnotice,
    prompts,
    quizbanner,
    strings,
)
from ..announce import AnnounceConfig, SessionAnnouncer
from ..instance import (
    REFUSALS as SCOPE_REFUSALS,
    InstanceConfig,
    ScopeDecision,
    decide as decide_scope,
    parse_address,
)
from ..authz import (
    is_authorized,
    is_authorized_on,
    is_self_authored,
    mark_self_authored,
)
from ..quizmarks import UNVERIFIED
from ..quiztaken import QuizTakenStore, valid_login
from ..comments import post_issue_comment, resolve_client
from ..cleanup import CleanupOutcome, cleanup_work_item
from ..collaborators import CollaboratorStore, GrantScope
from ..control import (
    ADD_CHANNEL,
    ADD_COLLABORATOR,
    CHANNEL_COMMANDS,
    CLEANUP,
    COLLABORATOR_COMMANDS,
    GRAPH_COMMANDS,
    PAUSE,
    QUIZ_TAKEN,
    RESUME,
    REVIEW,
    SPAWN_COMMANDS,
    START,
    STOP,
    TEARDOWN_COMMANDS,
    ControlConfig,
    ControlDeliveries,
    ControlRecord,
    ControlResult,
    ControlStore,
)
from ..control import open_command
from ..control import parse_command as parse_control_command
from ..graphlink import (
    GraphLink,
    GraphLinkConfig,
    _pr_repo,
    render_graph_context,
    spec_id_for,
    GraphContext,
)
from ..harness.base import HarnessAdapter, UnsupportedRunnerError, hosts_sessions
from ..modelchoice import (
    candidate_harnesses,
    declared_effort,
    declared_harnesses,
    declared_models,
    default_harness,
    default_model,
    effective_args,
    effort_args,
    launch_args,
    model_args,
)
from ..modelprobe import VerdictCache, offerable
from ..interaction import InteractionConfig, apply_directive
from ..prsessions import (
    SESSION_PER_PR_ALWAYS,
    SESSION_PER_PR_CROSS_REPOSITORY,
    SESSION_PER_PR_MODES,
    SESSION_PER_PR_NEVER,
    session_per_pr_mode,
)
from ..reactions import (
    STATE_COMPLETED,
    STATE_ERROR,
    STATE_STARTED,
    GitHubReactor,
    ReactionConfig,
)
from ..runner import SESSION_LIVE, TmuxRunner
from ..graph.model import (
    LOOP_FOR_CONTROL_COMMAND,
    PDLC_REVIEW_LOOP,
    PDLC_WORK_ITEM_LOOP,
)
from ..graph.state import WorkItemState
from ..lifecycle import (
    InputReceived,
    SessionSpawn,
    SessionSpawned,
    WorkItem,
    WorkItemComplete,
    WorkItemStart,
)
from ..sessions import Session, SessionRegistry, WorkItemRef
from ..sessions.refs import UnknownJiraProject, origin_ref
from ..state import LegacyLayout, StateLayout, layout_from_config, legacy_layout
from ..workchannels import (
    DEFAULT_LISTEN,
    ChannelTakenError,
    CollaborationChannelStore,
)
from ..workitem import SECTIONS
from ..harness_plugins import PluginConfig
from ..identity import github_logins, parse_authorized_users
from ..linkage import WorkItemVerifier
from ..trust import TrustConfig, TrustResult, is_too_broad
from ..watchconfig import AsksConfig, WatchdogConfig
from ..workspace import RepoTarget, Workspace, WorkspaceError, repo_target_from_payload
from .cimonitor import (
    REASON_EXHAUSTED,
    REASON_NOT_ACTIONABLE,
    REASON_REVIEW_LOOP,
    CiBudget,
    CiConfig,
    classify,
    render_section,
)
from .excerpt import event_excerpt, payload_excerpt  # noqa: F401 — re-exported
from .router import (
    JIRA_COMMENT_DELIVERY_PREFIX,
    POLL_CLOSURE_DELIVERY_PREFIX,
    QUIZ_ATTESTATION_EVENT,
    QUIZ_TAKEN_EVENT,
    SOURCE_WEBHOOK,
    Deduper,
    RoutedEvent,
    branch_derived_refs,
    event_actor,
    event_body,
    event_carries_labels,
    event_provider,
    event_relayed,
    normalize_labels,
    pr_work_item,
)


if TYPE_CHECKING:  # `the_loop.core` imports this module, so only for the checker
    from ..core.handoff import CommentLike, HandoffRecord
    from ..core.lease import LeaseStore
    from ..core.ownership_guard import Decision as OwnershipDecision
    from ..core.ownership_guard import StoreFactory

logger = logging.getLogger("the-loop.gh-webhook")

#: The one label every install shipped with. `routing.autoExecuteLabels` is a
#: list since issue-381, and this is its default and its first entry by
#: convention — the commands and the Slack kickoff apply it.
DEFAULT_AUTO_EXECUTE_LABEL = "the-loop: auto-execute"


# Conservative shape a recorded harness session id must have before it is passed
# to the harness CLI on a resume (issue-89). the-loop writes uuid4s; anything
# else in the registry file is refused rather than handed to an argv. The first
# character must be alphanumeric: a leading dash would otherwise let a corrupted
# registry file smuggle a *flag* (`--dangerously-skip-permissions`) into the
# harness invocation, which is exactly what validating here is meant to stop.
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

# The outcomes that mean "the dispatcher is FINISHED with this delivery" — kept
# marked, never retried, nothing more coming (issue-270). Two families:
# **suppressed**, where a real event was refused on purpose and the harness
# re-reads the thread instead, and **consumed**, where the event *was* an
# instruction to the-loop and there was never a delivery to account for. Every
# other end to an event stays as it was: enqueued (a session will record it) or
# released (`deduper.discard`, so a redelivery or the next poll cycle retries).
SETTLED_SUPPRESSED = ("awaiting-start", "session-paused", "collaborator-no-spawn")
SETTLED_CONTROL_EXECUTED = "control-executed"
SETTLED_CONTROL_REJECTED = "control-rejected"
SETTLED_START_GATE = "parked-at-human-start-gate"
# A Jira copy of a GitHub issue (issue-517, abuse case 7) is refused at arming:
# GitHub is the tracker, and the copy's label marks it as never to be run.
SETTLED_MIRROR = "mirror-refused"
#: The label the handoff puts on the Jira copy it creates (issue-517, design §C4).
MIRROR_LABEL = "the-loop-mirror"
# An event this instance refused as out of its scope (issue-322): another
# instance may own the work item, so the drop is deliberate and final — settled,
# never retried into a different answer.
SETTLED_OUT_OF_SCOPE = SCOPE_REFUSALS
# A CI event the CI gate kept from the session on purpose (issue-462): one that
# needs no action, or a failure of a check whose attempts are spent, or one whose
# every matched session is a reviewer (issue-524). Final, and silent — a CI
# event has no comment to react to, so no ACK_STATES entry.
SETTLED_CI = (REASON_NOT_ACTIONABLE, REASON_EXHAUSTED, REASON_REVIEW_LOOP)
# An event the ownership guard refused (issue-566): this instance saved the work
# item, another instance owns it, or ownership could not be read. Final and
# silent — no reaction, no reply (R5.2, R7.4), and nothing replayed after a
# resume (R5.7) — so none of them has an ACK_STATES entry. "Could not be read"
# is final too: released, the poller would forward the comment again until its
# retries are spent and then post its give-up comment, a write on a ticket this
# instance could not confirm it owns. The worker's read is retried first
# instead (`_if_owned`), and so is the intake's (`_defer_intake`). Kept beside
# SETTLED_OUTCOMES rather than in it: that tuple is the vocabulary of what the
# dispatcher itself decided, and these are the guard's reasons.
#
# "item-busy" is the fourth, and it is not an answer about ownership: the
# item's lock on this machine stayed held by another operation for the whole of
# OWNERSHIP_LOCK_SECONDS, so the event was given up without the ticket being
# read. Final for the same reason as the others.
SETTLED_OWNERSHIP = ("item-saved", "not-owner", "ownership-unreadable", "item-busy")
#: How long a worker trusts the ownership check the intake made for the event it
#: is about to dispatch. Past it — a queue that backed up — the worker reads
#: the ticket again.
OWNERSHIP_FRESH_SECONDS = 15.0
#: The most the intake's own ownership read may take. The intake runs on the
#: thread that answers the webhook, and GitHub gives a delivery ten seconds.
OWNERSHIP_INTAKE_SECONDS = 5.0
#: The most a worker waits for its item's lock before it gives the event up.
#: Sized to the longest legitimate holder, a `checkpoint` verb, by that verb's
#: own limits: `core.checkpoint.SERVICE_SECONDS` (900 s: the pushes, the clones
#: and the session starts of one operation) plus `DEFAULT_WAIT_SECONDS` (120 s:
#: its wait for a running turn). The other holder, another worker's delivery,
#: is bounded far lower by `dispatch_timeout_seconds`. Kept as a number here,
#: because `core.checkpoint` imports this module; a test holds the two equal.
OWNERSHIP_LOCK_SECONDS = 1020.0
#: How long one try for the lock lasts. Between two tries the worker looks at
#: the item's standing again (a save that began meanwhile ends the wait at
#: once) and at whether the daemon is stopping.
OWNERSHIP_LOCK_SLICE_SECONDS = 2.0


class _IntakeDeferred(Exception):
    """The intake's ownership check could not be completed on the thread that
    answers the webhook: the read ran past its deadline, or the ticket system
    failed it. Not an answer, so nothing is settled — the rest of the event's
    intake is handed to the item's intake thread
    (:meth:`Dispatcher._defer_intake`)."""

    def __init__(self, ref: str, reason: str) -> None:
        super().__init__(f"{ref}: {reason}")
        self.ref = ref
        self.reason = reason


class _IntakeAbandoned(Exception):
    """A deferred intake found the dispatcher stopped before its check was
    done: :meth:`Dispatcher.stop` has reported the event, so nothing is done
    for it."""


#: Why an event's intake was deferred (``dispatch.intake_deferred``).
INTAKE_SLOW = "ownership-read-pending"
INTAKE_BEHIND = "behind-deferred-event"

SETTLED_OUTCOMES = (
    SETTLED_SUPPRESSED
    + (
        SETTLED_CONTROL_EXECUTED,
        SETTLED_CONTROL_REJECTED,
        SETTLED_START_GATE,
        SETTLED_MIRROR,
    )
    + SETTLED_OUT_OF_SCOPE
    + SETTLED_CI
)

# What each settled outcome is ACKNOWLEDGED with (issue-371). Issue-84 wired
# reactions to the *delivered* branch — `_worker` reacts when it dequeues an
# event and again from what the dispatch returned — so an event the dispatcher
# consumes instead of delivering was never acknowledged at all. A control
# command is the clearest case: `the-loop add-collaborator @someone` writes the
# roster and returns, leaving the person who typed it unable to tell a granted
# collaborator from a daemon that is not running.
#
# Built from the same constants as `SETTLED_OUTCOMES`, so a settled outcome
# nobody classifies is silent rather than wrong. Two deliberate readings:
#
# * the **suppressed** family is `started` (👀), not `error`. Its own contract is
#   that the harness re-reads the thread instead, so the comment is pending, not
#   failed — and 👀 is the one state of the three that means "seen";
# * an **out-of-scope** refusal has no entry, so nothing is posted. Another
#   instance may own the work item and a mark from a non-owner is noise at best
#   (issue-322 R2.6). The exclusion is data, not a branch.
ACK_STATES = {
    SETTLED_CONTROL_EXECUTED: STATE_COMPLETED,
    SETTLED_CONTROL_REJECTED: STATE_ERROR,
    **{outcome: STATE_STARTED for outcome in SETTLED_SUPPRESSED},
}

# The human-readable reason and remedy for each refusable control reason
# (issue-393 B2/R2.5). Before this, a refusal was a 😕 reaction and a line in
# the daemon log — invisible to the person on the ticket or on a phone, who was
# left to guess why the keyword did nothing. Each entry is one short sentence
# posted as a marked reply where the command was typed; a reason not listed here
# (or `spawn-policy`, whose text `_reject_control` already composes) posts no
# extra comment, so the reaction remains the whole acknowledgement.
# The words live in the string catalog (issue-540): the_loop/strings/en.json,
# under `dispatcher.refusal.`. What each code means:
#
# * ``hook-refused`` — a lifecycle hook the operator declared said no (issue-344):
#   the hook's own reason is the detail appended below, and the item is disarmed
#   — an authorized `the-loop start` asks the hooks again.
# * ``input-refused`` — a lifecycle hook refused a person's INPUT (issue-344,
#   `input_received`): the comment was not delivered, or the command was not
#   run; nothing else changed.
# * ``missing-channel`` / ``channel-taken`` — an `add-channel` that names no
#   resolvable Slack channel, or one that already backs another work item.
# * ``missing-collaborator`` / ``unknown-listen-mode`` / ``nothing-to-resume`` —
#   the remaining control-keyword arguments a person can get wrong.
CONTROL_REFUSAL_REMEDIES = strings.section("dispatcher.refusal")

# Fallback when routing.promptTemplate / routing.spawnTemplate does not exist.
# Templates are internal to the-loop and ship with the package, not the project
# repo (issue #36), so the packaged prompts are the source of truth in a project
# repo (issue-540: prompts are Markdown files, the_loop/prompts/). The skill
# templates named below are byte-identical copies, pinned by tests/test_prompts.py.
DEFAULT_PROMPT_TEMPLATE = prompts.load("webhook/event")

_DEFAULT_EVENT_PROMPT = "skills/the-loop/templates/webhook-event-prompt.md"
_DEFAULT_SPAWN_PROMPT = "skills/the-loop/templates/webhook-autoexecute-prompt.md"

# Fallback for a spawned (auto-execute) session — kick off the loop on the work
# item.
DEFAULT_SPAWN_TEMPLATE = prompts.load("webhook/autoexecute")


@dataclass
class WebTerminalConfig:
    """Mirror of ``routing.webTerminal`` — the optional ttyd browser terminal."""

    enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 7681

    @classmethod
    def from_mapping(cls, data: dict) -> "WebTerminalConfig":
        data = data or {}
        return cls(
            enabled=bool(data.get("enabled", False)),
            host=str(data.get("host", "127.0.0.1")),
            port=int(data.get("port", 7681)),
        )


@dataclass
class TmuxConfig:
    """Mirror of ``routing.tmux`` — lifetime of the hosted sessions (issue-86).

    The retention defaults keep a finished session readable: the tmux session
    outlives the work item being closed/merged, and the pane outlives the
    harness process exiting. ``resume_on_respawn`` (issue-89) keeps the
    *conversation* alive across a session that died: a respawn continues the
    recorded harness session instead of booting a blank one, verified by a
    ``resume_probe_seconds`` liveness probe before it is trusted.
    ``kill_harness_on_close`` (issue-94) is what makes a *retained* session a
    record rather than a live agent: the harness process is ended when the work
    item closes, leaving a dead — readable, un-typeable — pane behind.

    ``session_per_pr`` (issue-172, issue-253, issue-258) decides how many
    conversations one work item gets. It is the operator's **default** rather
    than their verdict (issue-260): a work item states its own answer at
    `phase-selection`, and this value is what the checklist offers pre-ticked
    and what stands for a work item that never answered. Three modes:

    ``never``
        every pull request's events are delivered into the work item's single
        session — the pre-issue-172 shape.
    ``cross-repository`` (**the default**)
        only a pull request in a repository *other* than the work item's gets a
        session of its own. A pull request in the work item's own repository is
        the work item's own delivery, on its branch, in its checkout.
    ``always``
        every pull request delivering the work item gets its own tmux session
        and harness conversation, the work item's own repository included.

    What the mode does **not** decide is whether a session is actually spawned:
    decision-088 D2 stands in every mode — an endpoint gets a conversation only
    when it gets a working tree of its own, enforced at
    :meth:`Dispatcher._endpoint_cwd`. So ``always`` in a deployment with no
    ``routing.workspace.root`` still yields one session, and says so
    (``session.pr_session_declined``). That is as true of a work item's own
    selection as of this default: moving the choice never moved the rule.
    """

    keep_session_on_close: bool = True
    remain_on_exit: bool = True
    resume_on_respawn: bool = True
    resume_probe_seconds: float = 2.0
    kill_harness_on_close: bool = True
    harness_kill_grace_seconds: float = 5.0
    #: How long a closure is HELD for a live session at its work item's terminal
    #: node (issue-405 P2) — the endgame, where the session posts its completion
    #: summary and claims `graph complete` while a merge's `Closes #N` has
    #: already closed the ticket. The claim ends the hold early; the deadline
    #: ends it regardless; ``0`` restores the immediate close.
    finish_grace_seconds: float = 300.0
    session_per_pr: str = SESSION_PER_PR_CROSS_REPOSITORY

    def __post_init__(self) -> None:
        # Constructed directly as often as it is parsed (tests, embedders), and a
        # mode is only useful if every construction path produces a valid one.
        self.session_per_pr = session_per_pr_mode(self.session_per_pr)

    @property
    def splits_pull_requests(self) -> bool:
        """Whether *any* pull request can have a conversation of its own."""
        return self.session_per_pr != SESSION_PER_PR_NEVER

    @property
    def splits_same_repository(self) -> bool:
        """Whether a pull request in the work item's own repository is a candidate."""
        return self.session_per_pr == SESSION_PER_PR_ALWAYS

    @classmethod
    def from_mapping(cls, data: dict) -> "TmuxConfig":
        data = data or {}
        return cls(
            keep_session_on_close=bool(data.get("keepSessionOnClose", True)),
            remain_on_exit=bool(data.get("remainOnExit", True)),
            resume_on_respawn=bool(data.get("resumeOnRespawn", True)),
            resume_probe_seconds=float(data.get("resumeProbeSeconds", 2.0)),
            kill_harness_on_close=bool(data.get("killHarnessOnClose", True)),
            harness_kill_grace_seconds=float(data.get("harnessKillGraceSeconds", 5.0)),
            finish_grace_seconds=float(data.get("finishGraceSeconds", 300.0)),
            session_per_pr=session_per_pr_mode(data.get("sessionPerPr")),
        )


@dataclass
class WorkspaceConfig:
    """Mirror of ``routing.workspace`` — clone-and-worktree layout (issue-76).

    ``root`` empty (the default) keeps the legacy behaviour: spawned sessions
    run in ``spawnWorkdir`` and nothing is cloned. Set ``root`` to opt in. The
    ``strategy`` then decides the checkout layout: ``worktree`` (default) shares
    one clone per repo across per-work-item git worktrees; ``clone`` gives each
    work item its own folder with a full clone of every repo it touches (easier
    for multi-repo work items). See :class:`the_loop.workspace.Workspace`.
    """

    root: str = ""
    strategy: str = "worktree"  # worktree | clone
    clone_protocol: str = "https"  # https | ssh
    default_host: str = "github.com"
    keep_checkout_on_close: bool = False
    git_binary: str = "git"

    @property
    def enabled(self) -> bool:
        return bool(self.root)

    @classmethod
    def from_mapping(cls, data: dict) -> "WorkspaceConfig":
        data = data or {}
        return cls(
            root=str(data.get("root", "")),
            strategy=str(data.get("strategy", "worktree")),
            clone_protocol=str(data.get("cloneProtocol", "https")),
            default_host=str(data.get("defaultHost", "github.com")),
            keep_checkout_on_close=bool(data.get("keepCheckoutOnClose", False)),
            git_binary=str(data.get("gitBinary", "git")),
        )


@dataclass
class RoutingConfig:
    """Python-side mirror of ``routing`` (see config schema)."""

    enabled: bool = False
    registry_dir: str = ".the-loop/local"
    default_harness: str = "claude"
    # Sessions are always hosted in tmux (issue-32, decision-021). The
    # `routing.runner` selector was removed with the process runner
    # (issue-156, decision-056).
    tmux: TmuxConfig = field(default_factory=TmuxConfig)
    web_terminal: WebTerminalConfig = field(default_factory=WebTerminalConfig)
    spawn_on_unmatched: str = "never"  # never | always | labeled
    # Every one of these must be on an issue/PR for it to be armed (issue-381):
    # the shared convention plus, if the operator wants one, a label of their own.
    auto_execute_labels: List[str] = field(
        default_factory=lambda: [DEFAULT_AUTO_EXECUTE_LABEL]
    )
    spawn_workdir: str = "."
    workspace: WorkspaceConfig = field(default_factory=WorkspaceConfig)
    max_concurrent_dispatches: int = 4
    dedup_cache_size: int = 1024
    dispatch_timeout_seconds: float = 1800
    prompt_template: str = _DEFAULT_EVENT_PROMPT
    spawn_prompt_template: str = _DEFAULT_SPAWN_PROMPT
    harness_args: Dict[str, list] = field(default_factory=dict)
    # Pre-seed the harness's own config before a spawn so the session does not
    # stall on a trust dialog nobody is there to answer (issue-90).
    harness_trust: TrustConfig = field(default_factory=TrustConfig)
    # …and so it has the-loop's plugin — skill, commands, hooks — actually
    # loaded when it reads the work-on prompt (issue-143).
    harness_plugins: PluginConfig = field(default_factory=PluginConfig)
    # GitHub logins whose actions the-loop may act on (prompt-injection guard,
    # issue-34 review). Empty => fail closed for human-authored actions. Since
    # issue-309 the config entry is a PERSON — a login, or a mapping of channel
    # name to native id — and this is the `github` projection of that list;
    # `principals` is the whole of it, for the channels that read other ids.
    authorized_users: List[str] = field(default_factory=list)
    principals: List[Any] = field(default_factory=list)
    # Dispatch-lifecycle emoji reactions on the triggering entity (issue-84).
    reactions: ReactionConfig = field(default_factory=ReactionConfig)
    # "Here is your tmux session" comment on spawn/respawn (issue-86).
    announce: AnnounceConfig = field(default_factory=AnnounceConfig)
    # The start/stop/pause/resume vocabulary an authorized user steers with, and
    # whether a start is REQUIRED before anything spawns (issue-106).
    control: ControlConfig = field(default_factory=ControlConfig)
    # Whether dispatch also drives the process graph (issue-113).
    graph: GraphLinkConfig = field(default_factory=GraphLinkConfig)
    # Where the session takes its answers from — the CLI, or the work item
    # (issue-134). Rendered into every prompt as $interaction_directive.
    interaction: InteractionConfig = field(default_factory=InteractionConfig)
    # Where the portable half of each work item's state lives (issue-128) —
    # derived from `state.root`, never from `registryDir`: the two trees are
    # deliberately separate now, one tracked in git and one never.
    portable_dir: str = ".the-loop/portable"
    legacy: Optional[LegacyLayout] = None
    # This instance's identity and scope (issue-322) — the top-level `instance`
    # block, fanned in under `_instance` by `cli_config.apply_instance`. A bare
    # routing mapping is an unnamed, open instance: 13.3.1.
    instance: InstanceConfig = field(default_factory=InstanceConfig)
    # Which CI events wake a session, and how many failing commits a check gets
    # before the session is told to stop and escalate (issue-462).
    ci: CiConfig = field(default_factory=CiConfig)
    # When an idle session is nudged and a person is told, and the deadline of
    # an ask's default.
    watchdog: WatchdogConfig = field(default_factory=WatchdogConfig)
    asks: AsksConfig = field(default_factory=AsksConfig)

    @classmethod
    def from_mapping(
        cls, data: dict, layout: Optional[StateLayout] = None
    ) -> "RoutingConfig":
        """Build from the ``routing`` mapping; ``layout`` supplies path defaults.

        ``registryDir`` unset falls back to ``<state.root>/local`` (issue-128):
        session records are the machine-local half of a work item's state. The
        portable half is not configurable per-routing — it follows ``state.root``.
        """
        data = data or {}
        layout = layout or StateLayout()
        principals = parse_authorized_users(data.get("authorizedUsers"))
        leftover = str(data.get("runner", "tmux") or "tmux")
        if leftover != "tmux":
            # The key was removed with the process runner (issue-156). Warn,
            # never fail: an un-edited config must not brick a daemon.
            logger.warning(
                "routing.runner (%r) was removed: the process runner no longer "
                "exists and sessions are always hosted in tmux — delete the key "
                "from cli-config.yaml",
                leftover,
            )
        return cls(
            enabled=bool(data.get("enabled", False)),
            registry_dir=str(data.get("registryDir") or layout.local_dir),
            portable_dir=layout.portable_dir,
            legacy=legacy_layout(layout),
            default_harness=str(data.get("defaultHarness", "claude")),
            tmux=TmuxConfig.from_mapping(data.get("tmux") or {}),
            web_terminal=WebTerminalConfig.from_mapping(data.get("webTerminal") or {}),
            spawn_on_unmatched=str(data.get("spawnOnUnmatched", "never")),
            auto_execute_labels=normalize_labels(
                data.get("autoExecuteLabels", [DEFAULT_AUTO_EXECUTE_LABEL])
            ),
            spawn_workdir=str(data.get("spawnWorkdir", ".")),
            workspace=WorkspaceConfig.from_mapping(data.get("workspace") or {}),
            max_concurrent_dispatches=int(data.get("maxConcurrentDispatches", 4)),
            dedup_cache_size=int(data.get("dedupCacheSize", 1024)),
            dispatch_timeout_seconds=float(data.get("dispatchTimeoutSeconds", 1800)),
            prompt_template=str(data.get("promptTemplate", _DEFAULT_EVENT_PROMPT)),
            spawn_prompt_template=str(
                data.get("spawnPromptTemplate", _DEFAULT_SPAWN_PROMPT)
            ),
            harness_args=dict(data.get("harnessArgs") or {}),
            harness_trust=TrustConfig.from_mapping(data.get("harnessTrust") or {}),
            harness_plugins=PluginConfig.from_mapping(data.get("harnessPlugins") or {}),
            authorized_users=github_logins(principals),
            principals=list(principals),
            reactions=ReactionConfig.from_mapping(data.get("reactions") or {}),
            announce=AnnounceConfig.from_mapping(data.get("announce") or {}),
            # The operator's own graphs travel as `_graphs` (issue-343,
            # `cli_config.apply_graphs`): a `routing.control.commands` binding
            # may name one of them.
            control=ControlConfig.from_mapping(
                data.get("control") or {}, graphs=data.get("_graphs")
            ),
            graph=GraphLinkConfig.from_mapping(data.get("graph") or {}),
            interaction=InteractionConfig.from_mapping(data.get("interaction") or {}),
            instance=InstanceConfig.from_mapping(data.get("_instance") or {}),
            ci=CiConfig.from_mapping(data.get("ci") or {}),
            watchdog=WatchdogConfig.from_mapping(data.get("watchdog") or {}),
            asks=AsksConfig.from_mapping(data.get("asks") or {}),
        )


# Events whose ``closed`` action can end a work item: a merged/closed PR, and
# (issue-94) a closed issue — the ticket being done is the same signal. *Which*
# session it ends is :func:`_closing_refs` (issue-101).
_CLOSE_EVENTS = ("issues", "pull_request")


def _is_close_event(routed: RoutedEvent) -> bool:
    """True when this event closes something (an issue, or a PR merged/closed)."""
    return routed.event in _CLOSE_EVENTS and routed.action == "closed"


def _close_reason(routed: RoutedEvent) -> str:
    """Why the work item ended: ``issue-closed`` | ``pr-merged`` | ``pr-closed``."""
    if routed.event == "issues":
        return "issue-closed"
    merged = bool((routed.payload.get("pull_request") or {}).get("merged"))
    return "pr-merged" if merged else "pr-closed"


def _closing_refs(routed: RoutedEvent) -> Set[str]:
    """The refs a close event may end — the object that actually closed (issue-101).

    An ``issues`` close ends that issue's session. A ``pull_request`` close ends
    only the **PR's own** session: one work item can be delivered by several PRs
    (a spec PR then an implementation PR, a stacked series, a follow-up fix), so
    one of them closing says nothing about the work item. The item's own close
    event — or, on the poll path, closure reconciliation — is what ends it.

    Decided from ``routed.work_items``, which the router already extracted, by
    matching the number the payload's own entity carries; so the decision stays
    payload-only (no API call, no credentials) and provider-agnostic. A payload
    that names no number yields an empty set: nothing is closed, and state is
    kept rather than lost.
    """
    key = "issue" if routed.event == "issues" else "pull_request"
    number = (routed.payload.get(key) or {}).get("number")
    if not isinstance(number, int):
        return set()
    return {item.ref for item in routed.work_items if item.number == number}


def _pr_head_ref(routed: RoutedEvent) -> Optional[str]:
    """The PR head branch this event carries, if any (used to seed the worktree).

    Only a PR payload names a concrete branch; an issue event has none, so the
    worktree starts detached at the default branch and the harness makes its own.
    """
    if not routed.event.startswith("pull_request"):
        return None
    ref = ((routed.payload.get("pull_request") or {}).get("head") or {}).get("ref")
    return ref or None


class EndpointCheckout(NamedTuple):
    """Where a pull request's own session would run, or why it gets none.

    ``cwd`` is ``None`` when the endpoint is declined, and ``reason`` is then the
    decline code ``session.pr_session_declined`` recorded — one of
    :data:`the_loop.prnotice.DECLINE_REASONS` (issue-538).
    """

    cwd: Optional[str]
    reason: str


def _same_path(one: str, other: str) -> bool:
    """Whether two directory strings name the same tree.

    Resolved, not compared as text: ``.`` and an absolute path to the same
    directory are the same occupant, and only one harness session may hold it.
    A path that cannot be resolved (a vanished checkout) falls back to its
    literal form rather than raising — the caller is deciding where to spawn,
    not proving the directory exists.
    """
    try:
        return Path(one).resolve() == Path(other).resolve()
    except OSError:
        return one == other


def _same_repository(one: WorkItemRef, other: WorkItemRef) -> bool:
    """Whether two refs name objects in the **same repository**.

    Provider and path together, never path alone: ``path`` carries the host only
    when it is not the provider's default, so two providers' identically-named
    repositories would otherwise compare equal.
    """
    return one.provider == other.provider and one.path == other.path


def _repo_payload(
    item: WorkItemRef, cli_config: Optional[Mapping[str, Any]] = None
) -> dict:
    """The minimal payload naming a work item's repository.

    Enough for :func:`the_loop.workspace.repo_target_from_payload`, so an act
    with no triggering event — ``the-loop sessions stop``, or a cleanup asked
    for by keyword (issue-186) — can still reach that work item's checkout.

    It carries ``html_url`` and not just ``full_name`` because the workspace
    layout is keyed by **host**: a work item on GitHub Enterprise lives under
    ``<root>/ghe.corp.example/<owner>/<repo>``, and a payload naming only
    ``full_name`` would resolve to the configured default host and miss the
    checkout entirely. The ref knows its own host, so the URL is *derived* from
    it — and :attr:`WorkItemRef.url` yields ``""`` for anything it cannot derive
    honestly, which falls back to the configured default exactly as before.

    A Jira work item's repository is the one its project maps to (issue-475,
    :func:`~the_loop.sessions.refs.origin_ref`); a GitHub one's is its own. A
    Jira work item whose project no longer maps to one — the mapping was removed
    while its session was live — names **no** repository (``{}``), with a
    warning: the close and cleanup paths that ask then skip the checkout rather
    than fail.
    """
    try:
        origin = origin_ref(item, cli_config)
    except UnknownJiraProject as exc:
        logger.warning("%s; it names no repository to act on", exc)
        return {}
    return {
        "repository": {
            "full_name": f"{origin.owner}/{origin.repo}",
            "html_url": origin.url,
        }
    }


@dataclass
class _PendingClose:
    """A closure the dispatcher is **holding** for a session at its endgame
    (issue-405 P2): everything the close needs, kept until the session claims
    completion or the grace runs out. In memory only — a daemon stopped under
    one leaves the item unstamped, and the poller's closure reconciliation finds
    it again after a restart."""

    session: Session
    routed: RoutedEvent
    reason: str
    node: str
    since: float  # time.monotonic()
    deadline: float
    #: The work item's terminal record (issue-452), read when an operator's
    #: `sessions close`/`cleanup` removed the checkout during the hold — the
    #: stamp the sweeper writes later has nothing else to copy it from.
    terminal: Optional[Dict[str, Any]] = None


#: "The caller did not read a terminal record" (issue-452) — distinct from a read
#: that found none, so `_record_closure` reads only when nobody has.
_UNREAD: Any = object()


def _item_kind(work_item: WorkItemRef, routed: RoutedEvent) -> str:
    """``issue`` | ``pull-request`` for the item the event's payload names; ``""`` when
    the payload names another item (a linked issue found through a branch or a PR body).
    A fact for the lifecycle hooks (issue-344) — read off the payload, never guessed."""
    payload = routed.payload or {}
    pull_request = payload.get("pull_request") or {}
    issue = payload.get("issue") or {}
    if pull_request.get("number") == work_item.number:
        return "pull-request"
    if issue.get("number") == work_item.number:
        return "pull-request" if issue.get("pull_request") else "issue"
    return ""


def _with_body(routed: RoutedEvent, text: str) -> RoutedEvent:
    """The same event with the person's text replaced by what an `input_received` hook
    decided — on a copy of the payload, at the one place `event_body` reads it."""
    payload = copy.deepcopy(routed.payload)
    key = "review" if routed.event == "pull_request_review" else "comment"
    entity = payload.get(key)
    if isinstance(entity, dict):
        entity["body"] = text
    return dataclasses.replace(routed, payload=payload)


def _endpoint_item(work_item: WorkItemRef, endpoint: WorkItemRef) -> WorkItem:
    """The conversation a launch is for, as the hooks see it: the work item itself, or
    one of its pull requests (issue-172) — the one case where the kind is known."""
    if endpoint == work_item:
        return WorkItem.from_ref(endpoint)
    return WorkItem.from_ref(endpoint, kind="pull-request")


class Dispatcher:
    """Per-session FIFO dispatch of routed events through harness adapters."""

    #: How often the sweeper looks at held closures (issue-405 P2). A class
    #: attribute so a test can shorten it on one instance.
    close_sweep_interval_seconds: float = 5.0

    def __init__(
        self,
        registry: SessionRegistry,
        adapters: Dict[str, HarnessAdapter],
        config: Optional[RoutingConfig] = None,
        deduper: Optional[Deduper] = None,
        tmux_runner: Optional[TmuxRunner] = None,
        workspace: Optional[Workspace] = None,
        reactor: Optional[GitHubReactor] = None,
        announcer: Optional[SessionAnnouncer] = None,
        control_store: Optional[ControlStore] = None,
        collaborator_store: Optional[CollaboratorStore] = None,
        channel_store: Optional[CollaborationChannelStore] = None,
        verifier: Optional[WorkItemVerifier] = None,
        opener: Optional[Callable[[str], None]] = None,
        cli_config: Optional[Dict[str, Any]] = None,
        lifecycle: Optional[Callable[[str, str, str, Mapping[str, str]], None]] = None,
        comment_lister: Optional[
            Callable[[WorkItemRef], Sequence["CommentLike"]]
        ] = None,
        quiz_store: Optional[QuizTakenStore] = None,
        quiz_integration: Optional[Callable[[], Any]] = None,
        lease_stores: Union[StoreFactory, LeaseStore, None] = None,
    ):
        self.registry = registry
        # The ownership guard (issue-566): asked before every act for a work
        # item. `lease_stores` builds the lease store of a work item's ticket
        # system, or is one store for all of them; None (every daemon) reads
        # the ticket through `core.lease.store_for` over the CLI config. The
        # callables read `self` when called, so a `reload` reaches the guard.
        # Imported here: `the_loop.core` imports this module.
        from ..core.ownership_guard import OwnershipGuard

        self.ownership = OwnershipGuard(
            registry,
            instance=lambda: self.config.instance.name,
            stores=lease_stores,
            config=lambda: self.cli_config,
        )
        # How the quiz banner reaches GitHub (issue-557). None (every daemon)
        # builds the GitHub provider over the daemon's own token; tests and
        # embedders inject their own.
        self._quiz_integration_factory = quiz_integration
        # How the arming path reads an issue's comments for a handoff record
        # (issue-517, design §C5). None (every daemon) reads them through the
        # CLI's GitHub integration; tests and embedders inject their own.
        self.comment_lister = comment_lister
        self.adapters = adapters
        self.config = config or RoutingConfig()
        # The three TOP-LEVEL sections a work item's model and effort resolve
        # against (issue-358): `harnesses`, `models`, `effort`. They are not part
        # of `routing` — `routing` configures how an event reaches a session,
        # these configure what a session is — so they arrive whole rather than
        # through `RoutingConfig`. Empty (a test, an embedder, every install that
        # declared none) means no work item can have a choice to resolve, and the
        # spawn path is byte-identical to what it was before this feature.
        self.cli_config = dict(cli_config or {})
        #: (declared, resolved) default-harness bypasses already reported, so the
        #: warning fires once per configuration rather than on every event.
        self._default_bypass_reported: Set[Tuple[str, str]] = set()
        if self.cli_config:
            self.cli_config.setdefault(
                "_verdictCache", layout_from_config(self.cli_config).verdict_cache
            )
        # The conversation opener (issue-317): called with the work item's ref
        # the moment a start is accepted — first thing on the spawn path — so a
        # channel's thread exists before the first event, not because of it.
        # Injected like the announcer (the daemons build it over their config
        # getter, `channels.publishers.conversation_opener`), and it reads the
        # config per call, so `reload` leaves it alone. None (tests, embedders
        # that opted out) opens nothing: the 13.1.1 behaviour, exactly.
        self.opener = opener
        # The lifecycle publisher (issue-378): called with `work-item.closed`
        # where a closure is recorded, BEFORE the item's room is forgotten, so
        # the announcement lands where the people are. Injected like the opener
        # (`channels.publishers.lifecycle_publisher` over the daemons' config
        # getter); None publishes nothing — every embedder and test that built a
        # dispatcher before this feature gets exactly what it had.
        self.lifecycle = lifecycle
        # Control records are the portable half of a work item's state (issue-128),
        # so they follow `state.root` rather than the registry: a relocated
        # registry moves the machine-local handles, not the facts about the work.
        self.control_store = control_store or ControlStore(
            self.config.portable_dir, legacy=self.config.legacy
        )
        # Work-item collaborators live in the same portable record, for the same
        # reason (issue-307): "an authorized user invited Dana onto this item" is a
        # fact about the work, not about this machine. Owned here because the
        # dispatcher is where the two commands that write it are executed, and read
        # from here by the router and the poller — one roster, one directory.
        self.collaborator_store = collaborator_store or CollaboratorStore(
            self.config.portable_dir, legacy=self.config.legacy
        )
        # Which rosters a grant is asked about — one check for the
        # router, the poller and the spawn seam below, so the three cannot
        # disagree about who is "a collaborator here". The graph coupling is
        # read through `self` at call time: a config reload replaces it.
        self.grant_scope = GrantScope(
            self.collaborator_store,
            self.registry,
            lambda record, pr: self.graphlink.delivers(
                record.work_item, pr, record.cwd
            ),
        )
        # And the work item's collaboration channels, in the same record for the
        # same reason (issue-375): "this work item is worked in #tmp-issue-375" is
        # a fact about the work. Owned here because the two commands that write it
        # are executed here; read from here by the Slack channel, which asks it
        # where a work item's conversation goes and whose conversation a room is.
        self.channel_store = channel_store or CollaborationChannelStore(
            self.config.portable_dir, legacy=self.config.legacy
        )
        # Who replied `the-loop quiz-taken` on each delivering pull request
        # (issue-557) — the same portable record, and here rather than in the
        # work item's checked-in state because the reply is accepted from any
        # account: an unauthorized comment must never be able to cause a commit.
        self.quiz_store = quiz_store or QuizTakenStore(
            self.config.portable_dir, legacy=self.config.legacy
        )
        # The one runner every session is hosted in (issue-156).
        self._tmux_override = tmux_runner is not None
        self.tmux = (
            tmux_runner
            if tmux_runner is not None
            else TmuxRunner(
                remain_on_exit=self.config.tmux.remain_on_exit,
                instance=self.config.instance.name,
                # Re-read per spawn (issue-410): a pane otherwise inherits the
                # tmux *server's* environment, captured when that server started
                # and never refreshed — so a session spawned an hour after a
                # credential rotation was still born on the retired value.
                env_provider=lambda: envstate.spawn_environment(
                    lambda: self.cli_config
                ),
                # issue-533: where an opted-in session credential is handed over.
                credentials_dir=layout_from_config(
                    self.cli_config or {}
                ).session_credentials_dir,
            )
        )
        # An injected runner (tests / embedding) still learns the instance's name:
        # identity, not policy, so it is not behind the override guard.
        self.tmux.instance = self.config.instance.name
        # A caller-supplied workspace (tests / embedding) wins and survives
        # reloads; otherwise it tracks routing.workspace across hot-reloads.
        self._workspace_override = workspace is not None
        self.workspace = workspace or self._build_workspace(self.config)
        # A caller-supplied reactor (tests / embedding) wins and survives
        # reloads; otherwise it tracks routing.reactions across hot-reloads.
        self._reactor_override = reactor is not None
        self.reactor = reactor or GitHubReactor(self.config.reactions)
        # "Does this work item exist?" for refs a branch name invented
        # (issue-269). Built before the announcer, which reports into it: the
        # announcement's own 404 is the one piece of direct evidence the daemon
        # gets after a spawn. One token config for the whole daemon — the
        # operator declares it once under `integrations.github.api`, and
        # `control` is where routing decisions already read it from.
        self._verifier_override = verifier is not None
        self.verifier = verifier or WorkItemVerifier(api=self.config.control.github)
        # Same override-survives-reload pattern for the session announcer.
        self._announcer_override = announcer is not None
        self.announcer = announcer or SessionAnnouncer(
            self.config.announce,
            on_work_item_missing=self.verifier.record_missing,
            instance=self.config.instance.name,
        )
        self.deduper = (
            deduper
            if deduper is not None
            else Deduper(maxsize=self.config.dedup_cache_size)
        )
        self.graphlink = GraphLink(
            self.config.graph,
            self.config.control,
            self.control_store,
            self.config.authorized_users,
            assignment_sink=self._deliver_assignment,
            cli_config=self.cli_config,
            # The Jira ids a human gate reads on a Jira work item (issue-475).
            principals=self.config.principals,
        )
        self._event_template = self._load_template(
            self.config.prompt_template, DEFAULT_PROMPT_TEMPLATE
        )
        self._spawn_template = self._load_template(
            self.config.spawn_prompt_template, DEFAULT_SPAWN_TEMPLATE
        )
        # The CI gate's attempt counts (issue-462). Owned by the instance, so a
        # `reload` that swaps the config keeps them.
        self.ci_budget = CiBudget()
        self._semaphore = threading.BoundedSemaphore(
            max(1, self.config.max_concurrent_dispatches)
        )
        self._queues: Dict[str, "queue.Queue"] = {}
        self._workers: Dict[str, threading.Thread] = {}
        self._lock = threading.Lock()
        # Deferred intake (issue-566): the events whose ownership check could
        # not be finished on the ingress thread, per work item and in arrival
        # order, with the thread that finishes each item's. A key stays here
        # for as long as its thread runs, so a later event for the item goes
        # behind the ones already waiting. Guarded by `_lock`.
        self._intake: Dict[str, Deque[RoutedEvent]] = {}
        self._intake_threads: Dict[str, threading.Thread] = {}
        # The events whose worker is waiting for its item's lock, by item.
        self._lock_waiting: Dict[str, RoutedEvent] = {}
        # Set by `stop()`, under `_lock`, at the moment it reports what was
        # not finished: whatever was reported is not done afterwards.
        self._stopping = threading.Event()
        # The events turned away while `stop()` was still joining, for its
        # report; `None` once it has made it.
        self._turned_away: Optional[List[RoutedEvent]] = []
        # Closures held for a session at its endgame (issue-405 P2), by the work
        # item's ref, and the sweeper thread that finishes them.
        self._closing: Dict[str, _PendingClose] = {}
        self._closing_lock = threading.Lock()
        self._sweeper: Optional[threading.Thread] = None
        self._sweeper_stop = threading.Event()

    @staticmethod
    def _build_workspace(config: RoutingConfig) -> Optional[Workspace]:
        """A Workspace when ``routing.workspace.root`` is set, else None (legacy)."""
        ws = config.workspace
        if not ws.enabled:
            return None
        return Workspace(ws.root, strategy=ws.strategy, git_binary=ws.git_binary)

    def _load_template(self, path_str: str, default: str) -> Template:
        path = Path(path_str)
        if path.is_file():
            return Template(path.read_text())
        logger.debug("prompt template %s not found; using the built-in default", path)
        return Template(default)

    def reload(
        self, config: RoutingConfig, cli_config: Optional[Dict[str, Any]] = None
    ) -> None:
        """Hot-swap the *soft* routing policy without disturbing running work.

        Live-reloaded: spawn policy, default harness, spawn workdir,
        the clone-and-worktree workspace (issue-76), the tmux session lifetime
        and announcement policy (issue-86), dispatch timeout, per-harness args
        and the pre-spawn trust policy (issue-90 — one adapter rebuild carries
        both), the prompt templates and the interaction mode (issue-134). Each is
        read from ``self.config`` (or the swapped dict) at dispatch time, so a
        plain reassignment takes effect on the next event. A caller-supplied
        workspace override is preserved across reloads.

        Deliberately NOT reloaded (they own live state — change needs a
        restart): the session registry (``registryDir``), the dedup cache
        (``dedupCacheSize`` — losing it would replay events), the concurrency
        semaphore (``maxConcurrentDispatches``) and the per-session worker
        queues. The receiver's bind/secret and the web terminal are likewise
        start-time only.
        """
        from ..harness import build_adapters

        self.config = config
        if cli_config is not None:
            # The choice sections move with the rest of the config on a reload
            # (issue-358): declaring a model should not need a daemon restart,
            # which is the whole complaint issue-358 opened with.
            self.cli_config = dict(cli_config)
            self.cli_config.setdefault(
                "_verdictCache", layout_from_config(self.cli_config).verdict_cache
            )
            self._default_bypass_reported.clear()
        # The adapters launch on the resolved launch arguments — `harnesses[].args`,
        # else the deprecated `routing.harnessArgs` (issue-377): one resolver for
        # every builder, so a reload cannot leave the shared adapters reading a
        # different home than the choice path does.
        self.adapters = build_adapters(
            launch_args(self.cli_config, config.harness_args),
            config.harness_trust,
            config.harness_plugins,
        )
        if not self._workspace_override:
            self.workspace = self._build_workspace(config)
        if not self._reactor_override:
            self.reactor = GitHubReactor(config.reactions)
        if not self._verifier_override:
            self.verifier = WorkItemVerifier(api=config.control.github)
        if not self._announcer_override:
            self.announcer = SessionAnnouncer(
                config.announce,
                on_work_item_missing=self.verifier.record_missing,
                instance=config.instance.name,
            )
        if not self._tmux_override:
            self.tmux.remain_on_exit = config.tmux.remain_on_exit
        self.tmux.instance = config.instance.name
        self.graphlink = GraphLink(
            config.graph,
            config.control,
            self.control_store,
            config.authorized_users,
            assignment_sink=self._deliver_assignment,
            cli_config=self.cli_config,
            # The Jira ids a human gate reads on a Jira work item (issue-475).
            principals=config.principals,
        )
        self._event_template = self._load_template(
            config.prompt_template, DEFAULT_PROMPT_TEMPLATE
        )
        self._spawn_template = self._load_template(
            config.spawn_prompt_template, DEFAULT_SPAWN_TEMPLATE
        )

    def _actor_authorized(self, routed: RoutedEvent, actor: Optional[str]) -> bool:
        """Whether ``actor`` is on the allow-list of the tracker ``routed`` came from.

        A GitHub event: :func:`is_authorized` over the GitHub logins, exactly as
        before issue-475. A Jira event (:func:`event_provider`): the exact Jira id
        on the configured principals — a missing actor is unauthorized (R7.2) — or a
        relay the Jira ingress verified came from the service account, which is
        the operator's words as an unmarked relay is on GitHub.
        """
        if event_provider(routed) == "jira":
            return event_relayed(routed) or is_authorized_on(
                "jira", actor, self.config.principals
            )
        return is_authorized(actor, self.config.authorized_users)

    def _is_armed(self, routed: RoutedEvent) -> bool:
        """Whether the spawn policy alone would let this event spawn (R3.3).

        The label check is recomputed from the payload rather than trusted from
        ``routed.labeled``: the router sets that flag for webhook events, but the
        poller hard-codes it ``False`` on **comment** events — and since
        issue-106 a comment (the start command) is exactly the event that must
        be able to spawn. Both paths carry the item's labels in the payload, so
        reading them here makes the gate ingress-agnostic.
        """
        mode = self.config.spawn_on_unmatched
        if mode == "always":
            return True
        if mode == "labeled":
            return routed.labeled or event_carries_labels(
                routed.payload, self.config.auto_execute_labels
            )
        return False

    def _spawn_refusal(
        self,
        routed: RoutedEvent,
        control_command: str = "",
        target: Optional[WorkItemRef] = None,
    ) -> str:
        """``""`` when an unmatched event may spawn, else why it may not.

        Two conditions, in the order issue-106 states them: the work item must be
        armed (label / spawn policy) — necessary — and an authorized user must
        have asked for it to run — the part the label alone never said.

        The armed check comes **first** so a start command on an unarmed item is
        refused as ``spawn-policy``, never recorded, and therefore leaves nothing
        standing (owner decision on PR #107). ``control_command`` is the command
        *this* event carries: a start satisfies the requirement directly, so the
        durable record is only ever consulted for **later** events — the poller's
        presence retry, or a redelivery after a failed spawn.

        ``target`` is the work item the caller is about to act on
        (:meth:`_target_work_item`), passed in where the caller has already
        resolved it so the registry is not scanned twice for one decision. The
        start record must be read for **that** ref: a start recorded on one work
        item and read back from another is exactly the mismatch issue-269 is
        about.
        """
        if not self._is_armed(routed):
            return "spawn-policy"
        # A grant is permission to be *input*, never to start anything, so the
        # seam that turns an event into a session asks whether input is all
        # this actor has. Both halves of the test matter:
        # outside `authorizedUsers`, and a collaborator by the same check the
        # ingress asked — which is exactly the state a collaborator's comment
        # arrives in, and no state any other event can be in, since a comment
        # reaches dispatch only through one of those two lists. The SAME check,
        # because an ingress that admitted a collaborator this seam did not
        # recognise would have this seam treat them as authorized. Actor-less
        # events (CI status, and the poller's own presence, whose payload
        # carries no sender) are untouched, so an unauthorized author's item
        # still starts on an authorized user's recorded `start`.
        actor = event_actor(routed.event, routed.payload)
        if (
            actor
            and not self._actor_authorized(routed, actor)
            and self.grant_scope.permits(
                actor,
                routed.work_items,
                pull_request=pr_work_item(routed.event, routed.payload),
            )
        ):
            return "collaborator-no-spawn"
        if target is None:
            target = self._target_work_item(routed)
        if target is None:
            return "no-work-item"
        control = self.config.control
        if (
            control.enabled
            and control.require_start_command
            and control_command not in SPAWN_COMMANDS
            and not self.control_store.start_requested(target)
        ):
            return "awaiting-start"
        return ""

    # -- may this instance act on the event's work items? ----------------------------
    #
    # Asked twice for an event. The intake (`_admit`) drops what the local
    # record already refuses and, only when the intake itself is about to act,
    # reads the ticket. The worker (`_if_owned`) reads the ticket under the
    # item's lock before the acknowledging reaction: that check is the gate
    # for every delivery, start and respawn.

    def _acts_at_intake(self, routed: RoutedEvent) -> bool:
        """Whether the intake does something for this event before a worker
        would: rings a quiz gate, records a quiz as taken, closes a session and
        its graph on a close event, or re-opens a closed item.

        A control command acts at intake too; :meth:`_handle_owned` asks for it
        by name (``untracked``), once it has parsed one. Every other event is
        only matched and queued here, and the worker that takes it checks
        ownership before it does anything a person or a session can see.
        """
        if routed.event in (QUIZ_ATTESTATION_EVENT, QUIZ_TAKEN_EVENT):
            return True
        return routed.event in _CLOSE_EVENTS and routed.action in ("closed", "reopened")

    def _admit(
        self,
        routed: RoutedEvent,
        locks: ExitStack,
        untracked: bool = False,
        deferred: bool = False,
        gate: Optional[Callable[[], bool]] = None,
    ) -> Optional[RoutedEvent]:
        """Decide, for every work item ``routed`` is for, whether the intake
        goes on with it.

        Returns the event to go on with — without the items this instance may
        not act on — or ``None`` when none is left; the event is then recorded
        as dropped and settled, silently. An item is the record that owns the
        ref: a pull request's event is its work item's.

        **No provider call for an ordinary event.** An item this instance saved
        or stood down from is dropped on the local record alone; any other item
        goes on, and its worker reads the ticket. The intake runs on the thread
        that answers the webhook, and a paginated listing with a 30-second
        timeout per request does not belong there.

        **One bounded read when the intake itself acts** (:meth:`_acts_at_intake`,
        or ``untracked`` for a control command, which is asked about every
        item, held here or not). The read is given
        :data:`OWNERSHIP_INTAKE_SECONDS`. An item this instance has nothing of
        is still not asked about unless ``untracked``.

        **Only a completed check settles the event.** "Another instance owns
        it", "saved here" and "the comment is damaged" are answers. A read that
        ran out of time or that the ticket system failed is not one — an item
        after a daemon restart, or one this instance has no record of, needs a
        full paginated read, which may never fit the deadline. For that this
        raises :class:`_IntakeDeferred`, and :meth:`handle` hands the event to
        the item's intake thread.

        ``deferred`` is that thread's call: the read has the normal timeout and
        the normal retry, and the lock of the first item is waited for
        (:attr:`OwnershipGuard.lock_timeout`). ``gate`` is asked once the
        checks are done and before anything is settled; ``False`` raises
        :class:`_IntakeAbandoned` (the dispatcher stopped meanwhile).

        The lock of each item read this way is entered into ``locks`` when it
        is free. On the ingress thread it is not waited for: while a worker is
        mid-delivery for the same item the decision is made without it, which
        is allowed here and nowhere else — what the intake then does that
        pastes or writes under the guard takes the lock itself, with a bounded
        wait (:meth:`OwnershipGuard.acting`).
        """
        acts = untracked or self._acts_at_intake(routed)
        decisions: Dict[str, Optional[OwnershipDecision]] = {}
        kept: List[WorkItemRef] = []
        waited = False
        for item in routed.work_items:
            owner = self.registry.record_owning(item)
            subject = owner.work_item if owner is not None else item
            if subject.ref not in decisions:
                refusal = self.ownership.standing_refusal(subject)
                if refusal is not None or not acts:
                    decisions[subject.ref] = refusal
                elif untracked or owner is not None or self.ownership.tracks(subject):
                    # Only the first lock is waited for: two intake threads
                    # that each wait for the other's item would both stall.
                    wait = None if deferred and not waited else 0
                    waited = True
                    decision = locks.enter_context(
                        self.ownership.acting(
                            subject,
                            wait=wait,
                            settle=False,
                            decide_only=True,
                            deadline=None if deferred else OWNERSHIP_INTAKE_SECONDS,
                            retry=deferred,
                            token=routed.delivery_id or "",
                        )
                    )
                    if not deferred and self._check_pending(decision):
                        raise _IntakeDeferred(subject.ref, INTAKE_SLOW)
                    decisions[subject.ref] = decision
                else:
                    decisions[subject.ref] = None
            decision = decisions[subject.ref]
            if decision is None or decision.act:
                kept.append(item)
        if gate is not None and not gate():
            raise _IntakeAbandoned()
        refused = [d for d in decisions.values() if d is not None and not d.act]
        for decision in refused:
            self._record_unowned(routed, decision)
        if not kept:
            self._settle(routed, refused[0].reason, acknowledge=False)
            return None
        if len(kept) == len(routed.work_items):
            return routed
        return replace(routed, work_items=kept)

    @staticmethod
    def _check_pending(decision: OwnershipDecision) -> bool:
        """Whether the intake's check of one item is not an answer yet: its
        read failed or ran out of time, and may answer when asked again. A
        damaged comment, another owner and "saved" are answers."""
        read = decision.read
        return (
            not decision.act and read is not None and read.unreadable and read.transient
        )

    def _record_unowned(self, routed: RoutedEvent, decision: OwnershipDecision) -> None:
        """The record of an event the ownership guard refused (R5.2, R7.4).

        The record is all there is: no reaction, no reply, no comment.
        """
        logger.info(
            "not acting on %s for %s: %s%s",
            routed.event,
            decision.ref,
            decision.reason,
            f" (owner: {decision.owner})" if decision.owner else "",
        )
        eventlog.emit(
            "dispatch.dropped",
            reason=decision.reason,
            work_item=decision.ref,
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
            owner=decision.owner or None,
        )

    def _if_owned(
        self,
        work_item: WorkItemRef,
        routed: Optional[RoutedEvent],
        act: Callable[[], Any],
        refused: Any = False,
        for_event: bool = False,
    ) -> Any:
        """Run ``act`` holding ``work_item``'s lock, when the guard allows it.

        The guard for a start, a respawn and a paste. Inside a worker that was
        already admitted for the item this reads nothing and takes no lock a
        second time. ``refused`` is what the caller's caller gets otherwise.

        ``for_event`` is the worker's own check of the event it took off its
        queue: it reads the ticket unless the intake read it for this very
        delivery a moment ago, and a provider that fails is asked again a few
        times before the event is dropped as unreadable — a dropped event is
        final, so one 5xx must not cost a person's comment. Neither must a
        lock another operation holds: the worker waits for it
        (:meth:`_event_if_owned`).

        Nothing here pastes or writes without the lock.
        """
        if for_event and routed is not None:
            return self._event_if_owned(work_item, routed, act, refused)
        with self.ownership.acting(
            work_item, fresh_for=OWNERSHIP_FRESH_SECONDS
        ) as decision:
            if decision.act:
                return act()
            self._not_owned(routed, decision)
            return refused

    def _not_owned(
        self, routed: Optional[RoutedEvent], decision: OwnershipDecision
    ) -> None:
        """Record a refusal of the guard; for an event, settle it too."""
        if routed is not None:
            self._record_unowned(routed, decision)
            self._settle(routed, decision.reason, acknowledge=False)
        else:
            logger.info(
                "not typing into a session of %s: %s",
                decision.ref,
                decision.reason,
            )

    def _event_if_owned(
        self,
        work_item: WorkItemRef,
        routed: RoutedEvent,
        act: Callable[[], Any],
        refused: Any,
    ) -> Any:
        """The worker's check of one event, waiting for the item's lock.

        A lock that is held is not an answer about ownership: a ``checkpoint
        resume`` of an item this instance already owns holds it for minutes,
        and so does a pull request's worker through a long delivery (the lock
        is the work item's). The worker therefore tries again, a slice at a
        time, for up to :data:`OWNERSHIP_LOCK_SECONDS`, and says once that it
        waits. Each try reads the item's standing first, so a save that began
        meanwhile ends the wait with "saved". Only when the bound passes is
        the event given up — recorded and settled as ``item-busy``, with a
        warning that names the item.

        A worker still waiting when the daemon stops is reported by
        :meth:`stop` and does nothing afterwards.
        """
        token = routed.delivery_id or ""
        key = work_item.ref
        started = time.monotonic()
        waiting = False
        try:
            while True:
                left = OWNERSHIP_LOCK_SECONDS - (time.monotonic() - started)
                with self.ownership.acting(
                    work_item,
                    # Without a delivery id there is nothing to tell the
                    # intake's read of this event from an older one: read again.
                    fresh_for=OWNERSHIP_FRESH_SECONDS if token else 0.0,
                    retry=True,
                    token=token,
                    wait=max(0.0, min(OWNERSHIP_LOCK_SLICE_SECONDS, left)),
                ) as decision:
                    if not decision.busy:
                        if waiting and not self._waited(key):
                            return refused  # reported by `stop()`
                        waiting = False
                        if decision.act:
                            return act()
                        self._not_owned(routed, decision)
                        return refused
                if left <= 0:
                    logger.warning(
                        "giving up on %s for %s: the item's lock on this "
                        "instance was held by another operation for more than "
                        "%gs; the event is dropped",
                        routed.event,
                        key,
                        OWNERSHIP_LOCK_SECONDS,
                    )
                    self._not_owned(routed, decision)
                    return refused
                if not waiting:
                    if not self._wait_registered(key, routed):
                        return refused
                    waiting = True
                    logger.info(
                        "waiting for the lock of %s before %s is acted on: "
                        "another operation on the item is running on this "
                        "instance (for at most %gs)",
                        key,
                        routed.event,
                        OWNERSHIP_LOCK_SECONDS,
                    )
                elif self._stopping.is_set():
                    return refused  # reported by `stop()`
        finally:
            if waiting:
                with self._lock:
                    self._lock_waiting.pop(key, None)

    def _wait_registered(self, key: str, routed: RoutedEvent) -> bool:
        """Note that ``key``'s worker waits for the lock with ``routed``.
        ``False`` when the dispatcher has stopped: nothing waits any more."""
        with self._lock:
            if not self._stopping.is_set():
                self._lock_waiting[key] = routed
                return True
        self._turn_away(routed)
        return False

    def _turn_away(self, routed: RoutedEvent) -> None:
        """Leave ``routed`` undone because the dispatcher has stopped.

        While `stop()` is still joining, the event goes into its report. After
        that nobody reads a report, so the delivery id is handed back and a
        redelivery, or the next start, tries again.
        """
        with self._lock:
            if self._turned_away is not None:
                self._turned_away.append(routed)
                return
        if routed.delivery_id:
            self._release_delivery(routed.delivery_id)

    def _waited(self, key: str) -> bool:
        """The wait for ``key``'s lock is over. ``False`` when `stop()`
        reported the event meanwhile: it is then not acted on."""
        with self._lock:
            if self._stopping.is_set():
                return False
            self._lock_waiting.pop(key, None)
            return True

    def _owner_ref(self, session: Session) -> WorkItemRef:
        """The work item ``session`` belongs to: itself, or — for a pull
        request's endpoint — the record that holds it."""
        record = self.registry.record_owning(session.work_item)
        return record.work_item if record is not None else session.work_item

    def _settle(
        self, routed: RoutedEvent, outcome: str, *, acknowledge: bool = True
    ) -> None:
        """Record that this event is finished with, and say so (issue-270, -371).

        The delivery id was already being kept marked at every site that calls
        this — the *deliberate* half of "at most once". What was missing is the
        reason, which is the only thing that tells the poll path apart a refusal
        it must resolve from a dispatch it should still be waiting for. A no-op
        for an event with no delivery id (a hand-built one, or a CLI-sourced
        command).

        Since issue-371 it is also where an event the dispatcher *consumed* —
        a control command it executed or refused, an event it suppressed on
        purpose — gets its reaction. This is the seam every such path already
        goes through and no delivered one does, so one statement covers them
        all; :data:`ACK_STATES` says which reaction each outcome deserves and
        which outcomes stay silent.

        **Record first, decorate second.** The durable half — the settled id
        here, and the ``control.*`` / ``dispatch.dropped`` entry the caller has
        already emitted — is written before the reaction is attempted, and the
        reaction leans on ``GitHubReactor.react``'s contract (never raises,
        always returns) rather than re-implementing it. A reactor that hangs
        until its timeout cannot cost the-loop a settled delivery.

        ``acknowledge=False`` is for the two callers whose reaction is somebody
        else's to post or not to post: an out-of-scope refusal (issue-322 R2.6
        — a non-owner instance leaves no mark) and the paused branch inside
        :meth:`_dispatch_one`, whose worker has already reacted on this entity.
        It defaults to ``True`` on purpose: a settle site added later should be
        acknowledged unless its author says otherwise.
        """
        if routed.delivery_id:
            self.deduper.mark_settled(routed.delivery_id, outcome)
        if acknowledge:
            state = ACK_STATES.get(outcome)
            if state:
                self.reactor.react(routed, state)

    # -- intake -----------------------------------------------------------------

    def handle(self, routed: RoutedEvent) -> None:
        """Match the event to session(s) and enqueue; apply the unmatched policy."""
        if routed.delivery_id:
            if routed.delivery_id in self.deduper:
                logger.info(
                    "duplicate delivery %s ignored (already dispatched)",
                    routed.delivery_id,
                )
                eventlog.emit(
                    "dispatch.dropped",
                    reason="duplicate-delivery",
                    gh_event=routed.event,
                    delivery_id=routed.delivery_id,
                )
                return
            # Mark at enqueue so an in-flight duplicate can't double-dispatch;
            # a failed dispatch discards the id so GitHub redelivery retries it.
            self.deduper.add(routed.delivery_id)

        # A work item a branch name invented is removed here, before anything —
        # matching, the control target, the spawn target — can act on it
        # (issue-269). First, because `work_items[0]` is read by all three.
        named_work_items = bool(routed.work_items)
        routed = self._verify_linkage(routed)
        if not routed.work_items:
            # `no-work-item` is the router's own drop reason, kept for an event
            # that arrived naming none (a hand-built one, or a provider that
            # emitted an unmappable item): before issue-269 that reached
            # `work_items[0]` and raised.
            reason = "work-item-not-found" if named_work_items else "no-work-item"
            logger.warning(
                "dropping %s (%s): nothing is left to route it to",
                routed.event,
                reason,
            )
            eventlog.emit(
                "dispatch.dropped",
                level="warning",
                reason=reason,
                gh_event=routed.event,
                delivery_id=routed.delivery_id or None,
            )
            # The id stays marked: a work item that does not exist is a permanent
            # condition, and a redelivery could only reach the same answer.
            return

        # A Jira event names no GitHub repository (issue-475): its work lives in
        # the repository its project maps to, so that is the repository every
        # step below — the workspace a spawn cuts, the checkout a close removes,
        # the prompt's origin line — reads off the payload. Filled here, once,
        # so the poller and the doorbell both get it.
        routed = self._with_origin_repository(routed)

        # The ownership guard (issue-566): before the quiz doorbells, the
        # control commands and every reaction below. An event for a work item
        # this instance saved or stood down from ends here — no reaction, no
        # reply, no session — on the local record alone; the ticket is read
        # here only when the intake itself is about to act (`_admit`). The
        # locks it took are held until this call returns.
        #
        # An event for an item that has deferred events waiting goes behind
        # them: the item's events keep the order they arrived in.
        key = self._intake_key(routed)
        if self._defer_intake(key, routed, INTAKE_BEHIND, only_behind=True):
            return
        try:
            self._intake_now(routed)
        except _IntakeDeferred as pending:
            self._defer_intake(key, routed, pending.reason)

    def _intake_now(
        self,
        routed: RoutedEvent,
        untracked: bool = False,
        gate: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Admit ``routed`` and do the rest of its intake. On the ingress
        thread (no ``gate``) this may raise :class:`_IntakeDeferred`; on an
        intake thread it does the checks with the normal timeout and retry,
        and ``untracked`` asks about every item at once, as the command the
        event carries will — so that every read is made before ``gate``."""
        deferred = gate is not None
        with ExitStack() as locks:
            admitted = self._admit(
                routed, locks, untracked=untracked, deferred=deferred, gate=gate
            )
            if admitted is not None:
                self._handle_owned(admitted, locks, deferred=deferred)

    def _intake_key(self, routed: RoutedEvent) -> str:
        """The work item whose intake thread ``routed`` belongs to: the record
        that owns its first item, as the worker queues are keyed."""
        item = routed.work_items[0]
        owner = self.registry.record_owning(item)
        return (owner.work_item if owner is not None else item).ref

    def _names_command(self, routed: RoutedEvent) -> bool:
        """Whether ``routed`` carries a control command, which is asked about
        every item it names (:meth:`_handle_owned`)."""
        if routed.event in (QUIZ_ATTESTATION_EVENT, QUIZ_TAKEN_EVENT):
            return False
        body = event_body(routed.event, routed.payload)
        return bool(parse_control_command(body, self.config.control).command)

    def _defer_intake(
        self,
        key: str,
        routed: RoutedEvent,
        reason: str,
        only_behind: bool = False,
    ) -> bool:
        """Hand the rest of ``routed``'s intake to ``key``'s intake thread and
        return at once; ``True`` when it was handed over.

        The thread repeats the admission with the normal timeout and the
        normal retry, and only what that completed check says settles the
        event. One thread per work item takes its events in arrival order, and
        every later event for the item goes behind them (``only_behind``: hand
        over only when the item already has events waiting), so the order the
        worker queue keeps for one item is kept here too. The thread ends when
        nothing is left for its item.
        """
        thread: Optional[threading.Thread] = None
        with self._lock:
            backlog = self._intake.get(key)
            if backlog is None and only_behind:
                return False
            stopped = self._stopping.is_set()
            if not stopped:
                if backlog is None:
                    backlog = self._intake[key] = collections.deque()
                    thread = self._intake_threads[key] = threading.Thread(
                        target=self._intake_worker,
                        args=(key,),
                        daemon=True,
                        name=f"intake-{key}",
                    )
                backlog.append(routed)
        if stopped:
            logger.warning(
                "not finishing the intake of %s for %s: the dispatcher has "
                "stopped; the event is left for a retry",
                routed.event,
                key,
            )
            self._turn_away(routed)
            return True
        logger.info(
            "the intake of %s for %s goes on off the ingress thread (%s)",
            routed.event,
            key,
            reason,
        )
        eventlog.emit(
            "dispatch.intake_deferred",
            work_item=key,
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
            reason=reason,
        )
        if thread is not None:
            thread.start()
        return True

    def _intake_worker(self, key: str) -> None:
        """Finish the deferred intake of ``key``'s events, oldest first."""
        while True:
            with self._lock:
                backlog = self._intake.get(key)
                if not backlog:
                    self._intake.pop(key, None)
                    self._intake_threads.pop(key, None)
                    return
                routed = backlog[0]
            try:
                self._intake_now(
                    routed,
                    untracked=self._names_command(routed),
                    gate=lambda: self._intake_checked(key, routed),
                )
            except _IntakeAbandoned:
                pass
            except Exception:  # noqa: BLE001 — an intake thread never dies on one event
                logger.exception("the deferred intake of an event for %s failed", key)
                if routed.delivery_id:
                    self._release_delivery(routed.delivery_id)
            finally:
                self._intake_checked(key, routed)

    def _intake_checked(self, key: str, routed: RoutedEvent) -> bool:
        """The checks of ``routed``'s deferred intake are done: take it off
        ``key``'s backlog. From here it is in flight, as a worker's event is.
        ``False`` when `stop()` reported it while the checks ran — it is then
        not acted on."""
        with self._lock:
            if self._stopping.is_set():
                return False
            waiting = self._intake.get(key)
            if waiting and waiting[0] is routed:
                waiting.popleft()
            return True

    def _handle_owned(
        self, routed: RoutedEvent, locks: ExitStack, deferred: bool = False
    ) -> None:
        """The rest of the intake, for an event the ownership guard let through.

        ``locks`` keeps the locks the guard took for the event's work items; an
        explicit command adds the items this instance has no record of.
        ``deferred`` says this runs on the item's intake thread, where a check
        may take its normal time.
        """
        # A quiz box was ticked (issue-488): a doorbell for a gate that is
        # already waiting, never input for a session and never a reason to spawn
        # one. Handled before control parsing because it carries no body.
        if routed.event == QUIZ_ATTESTATION_EVENT:
            self._ring_quiz_gate(routed)
            return

        # A reviewer said they took the code quiz (issue-557): the one event
        # that may come from someone who is not an authorized user. Handled
        # here, before control parsing and everything after it, so it can reach
        # neither: it carries no body, and its handler touches one record and
        # one pull request description — no session, no graph, no prompt.
        if routed.event == QUIZ_TAKEN_EVENT:
            self._record_quiz_taken(routed)
            return

        # Execution control (issue-106): a declared keyword from an authorized
        # user is an instruction to *the-loop*, so it is executed here and never
        # forwarded to the harness. Both guards that make this safe already ran
        # upstream (self-marker, then authorizedUsers) — see the_loop.control.
        control = parse_control_command(
            event_body(routed.event, routed.payload), self.config.control
        )
        if control.ambiguous:
            logger.warning(
                "executing none of the conflicting control keywords (%s) in a "
                "comment on %s; it is routed as conversation",
                ", ".join(control.matched),
                ", ".join(item.ref for item in routed.work_items),
            )
            eventlog.emit(
                "control.ambiguous",
                level="warning",
                work_items=[item.ref for item in routed.work_items],
                actor=event_actor(routed.event, routed.payload),
                commands=control.matched,
                delivery_id=routed.delivery_id or None,
            )
            # Not consumed (issue-498): no command is acted on, but the comment
            # is still conversation — `control.command` is None, so everything
            # below routes it exactly as a comment that named no command (scope,
            # the paused / awaiting-start suppressions, delivery).

        # Scope (issue-322): is this event for a work item THIS instance manages,
        # or one it may claim? After linkage (a branch-invented item must not
        # count as managed) and after the control parse (a refused command is
        # recorded as a rejection, a refused delivery as a drop), and before
        # anything is recorded or matched. A refusal is the only power here:
        # nothing below can be reached that 13.3.1 would not have reached.
        scope = decide_scope(
            self.config.instance,
            parse_address(event_body(routed.event, routed.payload)),
            any(self._manages(item) for item in routed.work_items),
        )
        if not scope.accepted:
            self._refuse_scope(routed, scope, control)
            return

        # A reopened item is open again (issue-329): the closure stamp goes before
        # anything else reads the event, so a stale `ended` never outlives the
        # closure. The event then takes its ordinary path (a labelled reopen may
        # spawn, as any labelled event may).
        if routed.event in _CLOSE_EVENTS and routed.action == "reopened":
            self._record_reopen(routed, source="webhook")

        if control.command:
            # A command is answered with a reaction and may start a session, so
            # ownership is confirmed even for a work item this instance holds
            # nothing of yet (issue-566): `the-loop start` on an item another
            # instance works leaves no mark here.
            admitted = self._admit(routed, locks, untracked=True, deferred=deferred)
            if admitted is None:
                return
            routed = admitted

        if control.command and not self._first_execution(routed, control.command):
            return

        if control.command:
            # A command needs a NAMED, allowlisted human — stricter than the
            # ingress guard, on purpose. `is_authorized` deliberately allows an
            # actor-less action (a CI event carries status, not instructions),
            # and a content event can reach here without one: on the poll path a
            # comment by a deleted account has an empty author. Harmless while a
            # comment could only become agent *input*; not harmless now that it
            # can start or stop a session. So the control path re-checks, and
            # fails closed.
            actor = event_actor(routed.event, routed.payload)
            if not actor or not self._actor_authorized(routed, actor):
                self._reject_control(
                    control.command, routed, actor or "", "unauthorized-actor"
                )
                return
            if not self._command_permitted(control.command, routed, actor):
                return
            if control.command in COLLABORATOR_COMMANDS:
                # Neither the session registry nor the graph: these two write the
                # work item's collaborator roster (issue-307) and the comment that
                # carried them is consumed, never forwarded.
                self._apply_collaborator(control, routed, actor)
                return
            if control.command in CHANNEL_COMMANDS:
                # The same shape one record over (issue-375): these two write the
                # work item's collaboration channels, and the comment that carried
                # them is consumed rather than forwarded.
                self._apply_channel(control, routed, actor)
                return
            if control.command in GRAPH_COMMANDS:
                # `the-loop execute` acts on the GRAPH, not the session
                # registry (issue-177): it answers the phase-selection gate.
                # So it is recorded here — the named-actor check above is
                # exactly the authorization that gate needs — and then the
                # event is allowed through, because the thing that must read
                # the comment is the gate's own exit chain.
                self._record_graph_command(control.command, routed, actor)
            else:
                self._apply_control(control.command, routed, loop=control.loop)
                return

        # Matching is by **record** — the work item — not by endpoint (issue-172,
        # PR #173 review). One record owns a work item and every PR delivering
        # it, so an event naming both an issue and its PR matches once, and the
        # endpoint that actually receives it is chosen at dispatch.
        matched = []
        for item in routed.work_items:
            session = self.registry.record_owning(item)
            if session is not None and session.work_item.ref not in {
                s.work_item.ref for s in matched
            }:
                matched.append(session)

        # A closed issue or a closed/merged PR ends *that object*: auto-close its
        # session rather than resume it, and never spawn a session to handle a
        # close. A session matched only because the closing PR is *linked* to its
        # work item is left alone — a work item may have several PRs (issue-101).
        if _is_close_event(routed):
            reason = _close_reason(routed)
            closing = _closing_refs(routed)
            for session in matched:
                if session.work_item.ref not in closing:
                    # The record stays live — but when the closed object is one
                    # of ITS pull requests, that PR's endpoint ends with it
                    # (issue-172): the conversation delivered its PR, and the
                    # work item's own session carries on. issue-101's rule,
                    # falling out of the model.
                    merged = reason == "pr-merged"
                    for closed_ref in sorted(closing):
                        endpoint = self.registry.close_endpoint(
                            session.work_item, closed_ref
                        )
                        if endpoint is None:
                            continue
                        # Captured before teardown: did this pull request have a
                        # session of its own to report on (issue-538)?
                        had_session = bool(endpoint.tmux_target)
                        # A merge is the PR's approval: drive its inner loop to
                        # `complete` (audited as a forced move) so the outer
                        # `await-inner-loops` gate sees it finished (issue-172).
                        self.graphlink.on_pr_close(
                            session.work_item,
                            endpoint.work_item,
                            session.cwd,
                            merged=merged,
                        )
                        # The pull request's UPSTREAM state, recorded where the
                        # pull request itself is (issue-368, R2.2) — and its
                        # nested poll ledger dropped, because a merged pull
                        # request is not polled again. No `ended` stamp: that is
                        # for a work item, and this pull request has an owner.
                        self.graphlink.on_pr_state(
                            session.work_item,
                            endpoint.work_item,
                            session.cwd,
                            "merged" if merged else "closed",
                        )
                        self._drop_pr_ledger(session.work_item, endpoint.work_item)
                        if endpoint.tmux_target:
                            self._close_tmux(endpoint)
                        # Tell the work item's own session (issue-538) — after
                        # the state above is written, so the notice describes it.
                        if had_session:
                            self._notify_closed(session, endpoint, merged)
                        # A merge finished an inner loop: re-run the outer gate
                        # that may be waiting on it (issue-538, R2.1). A close
                        # without a merge changed no inner state (R2.6).
                        if merged:
                            self._reevaluate_outer(session)
                    logger.info(
                        "%s (%s) is linked to %s, which is still open; leaving "
                        "its session active — a work item may be delivered by "
                        "several PRs",
                        ", ".join(sorted(closing)) or "the closed item",
                        reason,
                        session.work_item.ref,
                    )
                    eventlog.emit(
                        "session.kept_open",
                        work_item=session.work_item.ref,
                        reason=reason,
                        closed_ref=", ".join(sorted(closing)) or None,
                        delivery_id=routed.delivery_id or None,
                    )
                    continue
                # A session at its endgame is given the time to finish (issue-405
                # P2): the closure is held, and finished by the sweeper on the
                # session's completion claim or at the deadline.
                held, context = self._defer_close(session, routed, reason)
                if held:
                    continue
                self._close_ended_session(session, routed, reason, context=context)
            # The closure is a fact about the WORK ITEM, not about a session
            # (issue-329): a ref this machine tracks without a live session — a
            # paused or stopped one, an armed record, a frozen graph — is stamped
            # and disarmed exactly as a matched one is, minus the session close.
            # A ref the-loop never tracked gains nothing: the webhook delivers
            # every close in the repository.
            closed_refs = {s.work_item.ref for s in matched}
            stamped = 0
            for item in routed.work_items:
                if item.ref in closing and item.ref not in closed_refs:
                    if self._tracks(item):
                        self._record_closure(item, routed, reason)
                        stamped += 1
            if not matched and not stamped:
                logger.debug(
                    "close event matched no active session and no tracked "
                    "record; nothing to close"
                )
            return

        if not matched:
            self._on_unmatched(routed)
            return
        # The routing decision, written down (issue-172). Recorded before the
        # per-session filters below, because a binding is a fact about who owns
        # this PR's events — true whether or not *this* particular event is
        # suppressed by a pause or dropped as a duplicate.
        for session in matched:
            self._record_pr_binding(routed, session.work_item)
        # The CI gate (issue-462): after matching — an unmatched CI event took
        # the unmatched path above, exactly as before — and before the pause and
        # duplicate filters, so a paused session's budget still learns of a pass.
        if self.config.ci.autofix:
            gated = self._ci_gate(routed, matched)
            if gated is None:
                return
            routed, matched = gated
        enqueued = paused = False
        for session in matched:
            if session.is_paused:
                # Suppressed on purpose (issue-106), not a transient failure —
                # so the delivery id stays marked: neither a redelivery nor the
                # next poll cycle should try again. Nothing is replayed on
                # resume; the harness re-reads the thread itself.
                paused = True
                logger.info(
                    "session %s is paused; not delivering %s (resume with the "
                    "resume keyword or `the-loop sessions resume`)",
                    session.work_item.ref,
                    routed.event,
                )
                eventlog.emit(
                    "dispatch.dropped",
                    reason="session-paused",
                    work_item=session.work_item.ref,
                    gh_event=routed.event,
                    delivery_id=routed.delivery_id or None,
                )
                continue
            if routed.delivery_id in session.recent_deliveries:
                logger.info(
                    "delivery %s already processed by %s (restart-surviving dedup)",
                    routed.delivery_id,
                    session.work_item.ref,
                )
                eventlog.emit(
                    "dispatch.dropped",
                    reason="already-processed",
                    work_item=session.work_item.ref,
                    gh_event=routed.event,
                    delivery_id=routed.delivery_id,
                )
                continue
            logger.info(
                "routing %s (delivery=%s) -> session %s",
                routed.event,
                routed.delivery_id or "-",
                session.work_item.ref,
            )
            enqueued = True
            self._enqueue(session.work_item.ref, routed)
        if paused and not enqueued:
            # Every session this event matched is paused, so the suppression IS
            # the outcome (issue-270). A mixed match — one live, one paused — is a
            # delivery, and the session that took it records the id itself.
            self._settle(routed, "session-paused")

    def _ci_gate(
        self, routed: RoutedEvent, matched: List[Session]
    ) -> Optional[Tuple[RoutedEvent, List[Session]]]:
        """Judge a CI event: the event to enqueue and the sessions to enqueue it
        to, or ``None`` when it was kept from every session (issue-462). A
        non-CI event is returned as it is, with every matched session.

        A session walking the review loop is left out of every CI event
        (issue-524): it was told to change no code, so the heal section — "make
        the smallest fix … then push" — is an instruction it must refuse, and a
        failure observed for it alone would spend an attempt nobody will use.
        So the budget only sees an event some authoring session will act on.

        The budget's scope is the pull request the payload names, resolved
        against the refs the router already built (so it carries the host), or
        else the matched work item.
        """
        signal = classify(routed.event, routed.payload)
        if signal is None:
            return routed, matched
        authors = []
        for session in matched:
            if not self._reviews(session):
                authors.append(session)
                continue
            logger.info(
                "not delivering %s to %s: a review session changes no code",
                routed.event,
                session.work_item.ref,
            )
            eventlog.emit(
                "dispatch.dropped",
                reason=REASON_REVIEW_LOOP,
                work_item=session.work_item.ref,
                gh_event=routed.event,
                check=signal.name or None,
                delivery_id=routed.delivery_id or None,
            )
        if not authors:
            self._settle(routed, REASON_REVIEW_LOOP)
            return None
        matched = authors
        repository = str(
            (routed.payload.get("repository") or {}).get("full_name") or ""
        )
        pull_request = next(
            (
                item.ref
                for item in routed.work_items
                if signal.pull_number is not None
                and item.number == signal.pull_number
                and f"{item.owner}/{item.repo}".lower() == repository.lower()
            ),
            "",
        )
        owner = matched[0].work_item.ref
        scope = pull_request or owner
        limit = self.config.ci.max_attempts
        verdict = self.ci_budget.observe(scope, signal, limit)
        if not verdict.deliver:
            logger.info(
                "not delivering %s for %s (%s): %s",
                routed.event,
                owner,
                signal.name or "-",
                verdict.reason,
            )
            eventlog.emit(
                "dispatch.dropped",
                reason=verdict.reason,
                work_item=owner,
                gh_event=routed.event,
                check=signal.name or None,
                delivery_id=routed.delivery_id or None,
            )
            self._settle(routed, verdict.reason)
            return None
        eventlog.emit(
            "ci.autofix_exhausted" if verdict.exhausted else "ci.check_failed",
            level="warning" if verdict.exhausted else "info",
            work_item=owner,
            pull_request=pull_request or None,
            check=signal.name,
            attempt=verdict.attempt,
            max_attempts=limit,
            head_sha=signal.head_sha,
            delivery_id=routed.delivery_id or None,
        )
        return (
            dataclasses.replace(
                routed, ci_note=render_section(signal, verdict, limit, pull_request)
            ),
            matched,
        )

    def _reviews(self, session: Session) -> bool:
        """Whether ``session`` walks the review loop (issue-524).

        The loop its checkout's state records, when it can say; else the one
        its control record selected — a review is recorded against the pull
        request it reviews (issue-279), which is the session's own ref.
        """
        loop = self._loop_of(session.work_item, session.cwd) or self._loop_for_start(
            self.control_store.get(session.work_item)
        )
        return loop == PDLC_REVIEW_LOOP

    # -- scope (issue-322) --------------------------------------------------------

    def _manages(self, item: WorkItemRef) -> bool:
        """Whether ``item`` is in this instance's managed set (decision-110 D2).

        Declared in the config, or a live session record, or a control record —
        the facts the instance already keeps for every work item it acts on.
        """
        if self.config.instance.declares(item.ref):
            return True
        if self.registry.record_owning(item) is not None:
            return True
        return self.control_store.get(item) is not None

    def _refuse_scope(
        self, routed: RoutedEvent, scope: ScopeDecision, control: ControlResult
    ) -> None:
        """Record an out-of-scope refusal and settle the event; touch nothing else.

        No reaction, no comment, no record (R2.6): another instance may own the
        work item, and a mark from a non-owner is noise on the thread at best
        and a second daemon steering the item at worst. An authorized command is
        recorded as `control.rejected` so the person who typed it can find out
        why nothing happened; everything else is a `dispatch.dropped`.
        """
        actor = event_actor(routed.event, routed.payload) or ""
        refs = [item.ref for item in routed.work_items]
        if control.command and actor and self._actor_authorized(routed, actor):
            self._reject_control(
                control.command, routed, actor, scope.outcome, acknowledge=False
            )
            return
        logger.info(
            "instance %s (%s) is not handling %s on %s: %s",
            self.config.instance.name or "(unnamed)",
            self.config.instance.mode,
            routed.event,
            ", ".join(refs),
            scope.outcome,
        )
        eventlog.emit(
            "dispatch.dropped",
            reason=scope.outcome,
            instance=self.config.instance.name,
            mode=self.config.instance.mode,
            work_items=refs,
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
        )
        self._settle(routed, scope.outcome)

    # -- linkage verification (issue-269) ----------------------------------------

    def _first_execution(self, routed: RoutedEvent, command: str) -> bool:
        """Whether this control comment has not been executed on this machine yet.

        A Jira comment (``jira-comment-…``, issue-475 R6.4) is seen by the
        webhook doorbell AND the poller — two processes, two in-memory dedupers
        — and a control command runs before the session's persisted
        ``recent_deliveries`` check. So its delivery id is checked and recorded
        in :class:`ControlDeliveries` first. Any other delivery is unaffected.
        """
        delivery_id = routed.delivery_id or ""
        if not delivery_id.startswith(JIRA_COMMENT_DELIVERY_PREFIX):
            return True
        if ControlDeliveries.beside(self.config.portable_dir).claim(delivery_id):
            return True
        logger.info(
            "control command %s in delivery %s was already executed; ignoring",
            command,
            delivery_id,
        )
        eventlog.emit(
            "dispatch.dropped",
            reason="already-processed",
            gh_event=routed.event,
            delivery_id=delivery_id,
        )
        # The first execution already reacted on the comment.
        self._settle(routed, "already-processed", acknowledge=False)
        return False

    def _release_delivery(self, delivery_id: str) -> None:
        """Hand ``delivery_id`` back for a retry: out of the deduper, so the
        redelivery or the poller's re-forward is processed again — and, for a Jira
        comment, out of :class:`ControlDeliveries` too, or the retry of a control
        command whose first attempt failed would settle ``already-processed``
        (self-review R2-2). A GitHub delivery takes the deduper path alone."""
        self.deduper.discard(delivery_id)
        if delivery_id.startswith(JIRA_COMMENT_DELIVERY_PREFIX):
            ControlDeliveries.beside(self.config.portable_dir).release(delivery_id)

    def _with_origin_repository(self, routed: RoutedEvent) -> RoutedEvent:
        """``routed`` with its work item's origin repository on the payload, when
        it is a Jira event that names none (issue-475). Anything else — a GitHub
        event, a Jira event that already names one — is returned unchanged, so
        GitHub's path is byte-identical. A project whose mapping is gone leaves
        the event as it was, with a warning: the workspace then falls back to
        ``spawnWorkdir`` exactly as before."""
        payload = routed.payload or {}
        if event_provider(routed) != "jira" or payload.get("repository"):
            return routed
        repository = _repo_payload(routed.work_items[0], self.cli_config)
        if not repository:
            return routed
        return dataclasses.replace(routed, payload={**payload, **repository})

    def _verify_linkage(self, routed: RoutedEvent) -> RoutedEvent:
        """``routed`` without the work items a branch name invented.

        The branch convention (`issue-<n>` in a head branch, or in a CI event's
        branch) is the only linkage source that supplies a repository the event
        never stated — so it is the only one that can name a work item nobody
        created. In a deployment where the ticket lives in one repository and the
        code in another, `issue-285` on a branch in the *code* repository
        resolved to a ref there, became ``work_items[0]``, absorbed the
        operator's `the-loop start` and had a whole session spawned against it.

        Two conditions must both hold before anything is asked; they are
        evaluated cheapest-first, so the common event pays a pure computation and
        no I/O at all:

        1. **The ref rests on the branch alone.** A ref GitHub itself reported,
           or one a qualified closing keyword named, states its repository and is
           never questioned; asking about those would put a network dependency
           on issue-183's cross-repository routing.
        2. **Nothing local can answer.** When a live record already owns one of
           the event's refs, the routing decision is the-loop's own record's to
           make (the owner's direction on the ticket: read the linkage from
           internal tracking, not from GitHub). A ghost sitting beside a matched
           record is inert — nothing spawns while an event matches, and
           :meth:`_target_work_item` binds the command to the record — so the
           call would change nothing and every comment on an established work
           item would pay for it.

        Only a definitive 404 removes a ref. Everything else — no ``gh``, a
        timeout, a 403, an outage — keeps it and routes exactly as before: an
        unavailable check is not evidence of absence, and a daemon that stops
        routing when GitHub is unreachable is a worse failure than the one this
        fixes.
        """
        weak = set(branch_derived_refs(routed.event, routed.payload))
        if not weak or self._live_session_for(routed) is not None:
            return routed
        kept = [
            item
            for item in routed.work_items
            if item.ref not in weak or not self.verifier.is_missing(item)
        ]
        if len(kept) == len(routed.work_items):
            return routed
        for item in routed.work_items:
            if item not in kept:
                logger.warning(
                    "%s does not exist; dropping it from %s — the ref came from "
                    "the branch name alone, which says nothing about which "
                    "repository (or whether) the work item is in",
                    item.ref,
                    routed.event,
                )
                eventlog.emit(
                    "routing.linkage_dropped",
                    level="warning",
                    work_item=item.ref,
                    source="branch",
                    reason="not-found",
                    gh_event=routed.event,
                    delivery_id=routed.delivery_id or None,
                )
        return replace(routed, work_items=kept)

    def _target_work_item(self, routed: RoutedEvent) -> Optional[WorkItemRef]:
        """The work item this event is *about* — one answer, four callers.

        The record first (issue-269): a live session — found through its own ref
        or through a durable PR → work-item binding (issue-172) — is the-loop's
        own statement of which work item these events belong to, and it beats any
        ordering the router happened to emit. Only when nothing local answers
        does the first surviving ref decide, and by then
        :meth:`_verify_linkage` has removed the refs that were invented.

        Used by the start-requested test, the control path, the spawn target and
        the graph-command record, so "what was started", "what is running" and
        "what a command acts on" cannot name three different work items.
        """
        session = self._live_session_for(routed)
        if session is not None:
            return session.work_item
        return routed.work_items[0] if routed.work_items else None

    # -- durable PR → session bindings (issue-172) -------------------------------

    def _in_origin_repository(self, pr: WorkItemRef, work_item: WorkItemRef) -> bool:
        """Whether ``pr`` is in ``work_item``'s **origin** repository — a GitHub
        item's own, a Jira ticket's mapped one (critic C3; ``origin_ref``).

        A Jira item this deployment cannot place has no origin: every pull
        request is then cross-repository, with a warning.
        """
        try:
            origin = origin_ref(work_item, self.cli_config)
        except UnknownJiraProject as exc:
            logger.warning(
                "%s; treating %s as a cross-repository pull request", exc, pr.ref
            )
            return False
        return _same_repository(pr, origin)

    def _endpoint_for(self, record: Session, routed: RoutedEvent) -> Session:
        """The endpoint of ``record`` that should receive ``routed``.

        The PR's own endpoint when ``sessionPerPr`` makes that pull request a
        candidate; the work item's own session otherwise — which is every issue
        event, and every event at all under ``never``.

        Which pull requests are candidates is the **work item's** choice
        (issue-260), taken at `phase-selection` and falling back to the
        operator's configured default; the only interesting boundary is the work
        item's own repository:

        - ``never`` — none of them. The pre-issue-172 shape.
        - ``cross-repository`` (the default) — a pull request in the repository
          the ticket lives in is that work item's own delivery: worked on the
          work item's branch, in the work item's checkout, and — when the item
          froze ``outer-loop-on-pull-request`` — the very place the work item's
          session is already posting its spec chain and reading its human gates.
          It routes to the work item's session.
        - ``always`` — it does not. A work item that wants a conversation per
          pull request in its own repository gets one, and gets it with a
          checkout of its own or not at all.

        That last clause is the part issue-253 established and issue-258 does
        **not** relax: giving a pull request a second session *in the work item's
        tree* put two harness conversations on one branch with no lock, and they
        interleaved commits, restarted each other's services and ran the same
        verification twice. :meth:`_endpoint_cwd` is what keeps it true — in
        every mode — by declining the spawn when there is no separate checkout.

        The repository test runs **before** ``record.endpoint_for(pr)``
        (decision-088 D3): an endpoint a previous configuration spawned already
        exists, and testing the repository first stops routing feeding it.
        Nothing is torn down — killing a live conversation to enforce a routing
        preference would destroy in-flight work, and `the-loop cleanup` already
        ends a work item's endpoints.

        Never ``None``: an event whose PR has no endpoint yet (the record was
        registered by hand, or the link write failed) falls back to the work
        item's session rather than being dropped.
        """
        pr = pr_work_item(routed.event, routed.payload)
        if pr is None or pr.ref == record.work_item.ref:
            return record
        # Resolved only once the event is known to carry a pull request: this
        # reads the work item's portable record, and every issue comment would
        # otherwise pay for a question that cannot apply to it.
        tmux = self._tmux_for(record.work_item)
        if not tmux.splits_pull_requests:
            return record
        if (
            self._in_origin_repository(pr, record.work_item)
            and not tmux.splits_same_repository
        ):
            return record
        endpoint = record.endpoint_for(pr)
        return endpoint if endpoint is not None and endpoint.is_live else record

    def _frozen_choices(self, work_item: WorkItemRef, cwd: str = "") -> Dict[str, str]:
        """What this work item froze at `phase-selection`: ``sessionPerPr``,
        ``model`` and ``effort`` (issue-368, R4.3).

        Read from the work item's **own** checked-in ``work-item-state.json``,
        in the checkout its session record names — the same file that already
        holds the phases it walks, the surface it is iterated on and the
        repositories it contributes to. Until issue-368 these three lived only
        in the operator's portable record, which made that record a second,
        partial copy of one human decision.

        A work item frozen **before** that change has none of the keys in its
        state file and a `graph` section in its portable record, so the legacy
        copy answers instead (R4.4) — read, never rewritten, so an item in
        flight keeps its routing across the upgrade. Everything unreadable
        answers ``{}`` and the caller takes the operator's default: a delivery
        is never failed over a state read, and every value is re-validated by
        the caller anyway, because both files are agent-writable.
        """
        empty = {"sessionPerPr": "", "harness": "", "model": "", "effort": ""}
        chosen = dict(empty)
        spec_dir = self._spec_dir_for(work_item, cwd)
        if spec_dir is not None:
            try:
                state = WorkItemState.load(spec_dir, spec_dir.name)
                chosen = {
                    "sessionPerPr": state.session_per_pr,
                    "harness": state.harness,
                    "model": state.model,
                    "effort": state.effort,
                }
            except (OSError, ValueError) as exc:
                logger.debug(
                    "could not read %s's frozen choices: %s", work_item.ref, exc
                )
        if any(chosen.values()):
            return chosen
        try:
            frozen = self.control_store.frozen_graph(work_item) or {}
        except Exception as exc:  # noqa: BLE001 — never fail a delivery over a read
            logger.warning(
                "could not read the frozen selection for %s (%s); falling back to "
                "the configured defaults",
                work_item.ref,
                exc,
            )
            return empty
        return {key: str(frozen.get(key) or "") for key in empty}

    def _spec_dir_for(self, work_item: WorkItemRef, cwd: str = "") -> Optional[Path]:
        """``<checkout>/<specRoot>/<id>`` for this work item, or ``None``.

        ``cwd`` when the caller has one (the spawn path has just prepared the
        checkout); otherwise the session record's, which is where a delivery
        for an existing session is worked. ``None`` when neither is known or the
        directory is not there — a work item with no checkout on this machine
        has no state file to read, and the caller falls back.
        """
        root = cwd
        if not root:
            record = self.registry.find_by_work_item(work_item, include_closed=True)
            root = record.cwd if record is not None else ""
        spec_id = spec_id_for(work_item)
        if not root or not spec_id:
            return None
        spec_dir = Path(root) / (self.config.graph.spec_dir or "docs/specs") / spec_id
        return spec_dir if spec_dir.is_dir() else None

    def _tmux_for(self, work_item: WorkItemRef, cwd: str = "") -> TmuxConfig:
        """The operator's tmux policy with THIS work item's own choice applied.

        One field differs, and only ever this one: ``session_per_pr``, which
        issue-260 moved from the operator's verdict to the operator's *default*.
        A work item states its own answer at `phase-selection`, an authorized
        `the-loop execute` freezes it, and it is recorded in the work item's own
        checked-in state — so the daemon reads it per work item rather than once
        at startup. One repository has both a one-repo bugfix and a three-repo
        migration, and a machine-wide switch answers for neither.

        Everything unreadable resolves to the configured default: a work item
        that froze nothing, a file that could not be read, and a mode outside
        the vocabulary — the state file is agent-writable, so the value is
        re-validated on the way in and a fourth mode never reaches
        :class:`TmuxConfig`.
        """
        default = self.config.tmux
        chosen = self._frozen_choices(work_item, cwd).get("sessionPerPr")
        if chosen not in SESSION_PER_PR_MODES or chosen == default.session_per_pr:
            return default
        return replace(default, session_per_pr=str(chosen))

    def _hosts(self, harness: str) -> bool:
        """Whether this daemon has an adapter for ``harness`` that can host a session."""
        adapter = self.adapters.get(harness)
        return adapter is not None and hosts_sessions(adapter)

    def _default_harness(self) -> str:
        """The harness a work item that chose none spawns on (issue-440, R4.1).

        :func:`the_loop.modelchoice.default_harness` — the rule the gate names as the
        default — over this daemon's own adapters: a hosting ``default: true`` entry,
        else ``routing.defaultHarness``.
        """
        resolved = default_harness(
            self.cli_config or {}, self.config.default_harness, self._hosts
        )
        for entry in (self.cli_config or {}).get("harnesses", []):
            if isinstance(entry, dict) and entry.get("default") is True:
                declared = str(entry.get("name") or "").strip()
                if (
                    declared
                    and declared != resolved
                    and (declared, resolved) not in self._default_bypass_reported
                ):
                    self._default_bypass_reported.add((declared, resolved))
                    logger.warning(
                        "default harness %r cannot host a session; using %r",
                        declared,
                        resolved,
                    )
                    eventlog.emit(
                        "session.default_harness_bypassed",
                        level="warning",
                        declared_harness=declared,
                        harness=resolved,
                        reason="declared-default-cannot-host",
                    )
                break
        return resolved

    def _harness_for(self, work_item: WorkItemRef, cwd: str = "") -> str:
        """The harness this work item's next fresh session spawns on (issue-440).

        What it froze at `phase-selection`, re-validated on the way in like the model
        is — the state file is agent-writable, so a harness that is not declared, has
        no adapter here, or cannot host a session buys nothing — and otherwise the
        default. A live session's harness is its record's, never this: a
        conversation cannot be resumed in another harness (R3.4).
        """
        default = self._default_harness()
        chosen = self._frozen_choices(work_item, cwd).get("harness") or ""
        if not chosen or chosen == default:
            return default
        if chosen in declared_harnesses(self.cli_config or {}) and self._hosts(chosen):
            return chosen
        logger.warning(
            "%s froze the harness %r, which is not a declared harness this machine "
            "can host a session on; spawning on %r",
            work_item.ref,
            chosen,
            default,
        )
        return default

    def _resolved_choice(
        self, work_item: WorkItemRef, harness: str, cwd: str = ""
    ) -> Tuple[str, str]:
        """This work item's frozen ``(model, effort)`` — ``("", "")`` when it has
        none, or when what it froze is no longer something it may run (issue-358).
        Where no model survives, the harness's ``defaultModel`` stands in for it
        (issue-451), so ``the-loop do``, a contribution and an unticked gate launch
        on the operator's model rather than on whatever the harness's own settings say.

        Read from the same place :meth:`_tmux_for` reads ``sessionPerPr`` — the
        work item's own checked-in state (issue-368) — so resolving a choice
        costs a dispatch nothing it was not already paying. Re-validated **on
        the way in**, twice: against what the operator declares *now*, and
        against the availability cache. Both files are agent-writable, so a
        hand-edited record naming an undeclared model buys exactly nothing; and
        a model the harness has since started refusing is dropped rather than
        spawned onto (R7.4).
        """
        chosen = self._frozen_choices(work_item, cwd)
        model = chosen["model"]
        effort = chosen["effort"]
        config = self.cli_config or {}
        fallback = default_model(config, harness)
        if not model and not effort and not fallback:
            return "", ""
        if model and model not in declared_models(config):
            logger.warning(
                "%s froze the model %r, which is no longer declared; launching on "
                "the harness's default instead",
                work_item.ref,
                model,
            )
            model = ""
        if model and declared_harnesses(config):
            # The operator's own narrowing, enforced HERE as well as at the gate
            # (R2.3). The gate decides what can be picked; a frozen record is a
            # state file an agent can write, so "offered only on these harnesses"
            # has to hold at the point the argv is built too — otherwise a
            # hand-edited record could put a cursor-only model on claude.
            if harness not in candidate_harnesses(config, model):
                logger.warning(
                    "%s froze the model %r, which is not declared for the %s "
                    "harness; launching on the harness's default instead",
                    work_item.ref,
                    model,
                    harness,
                )
                model = ""
        # Nothing chosen, or the choice did not survive re-validation: the
        # operator's per-harness default (issue-451) — read at launch, never frozen,
        # so a work item that chose nothing follows the operator's current answer.
        model = model or fallback
        if effort and effort not in declared_effort(config):
            effort = ""
        return self._offerable_only(work_item, harness, model, effort)

    def _offerable_only(
        self, work_item: WorkItemRef, harness: str, model: str, effort: str
    ) -> Tuple[str, str]:
        """``(model, effort)`` less anything this harness is known to refuse.

        The one place a *measurement* can override a frozen decision, and it only
        ever withholds. A refused choice is said out loud on the work item rather
        than dropped quietly: the human who chose it is owed the reason their
        session is not on it (R7.4).
        """
        cache_path = str((self.cli_config or {}).get("_verdictCache") or "")
        if not cache_path or not harness:
            return model, effort
        try:
            cache = VerdictCache(cache_path)
            for kind, name in (("model", model), ("effort", effort)):
                if name and not offerable(kind, name, harness, cache):
                    self._announce_refused(work_item, harness, kind, name)
                    if kind == "model":
                        model = ""
                    else:
                        effort = ""
        except Exception as exc:  # noqa: BLE001 — a cache fault never withholds
            logger.debug("could not read the availability cache: %s", exc)
        return model, effort

    def _announce_refused(
        self, work_item: WorkItemRef, harness: str, kind: str, name: str
    ) -> None:
        """Say once, on the work item, that a chosen thing was refused (R7.4).

        Once: the refusal is recorded in the event log and the verdict cache holds
        the reason, so a work item that keeps being delivered to does not keep being
        told. A human reading the ticket learns why their session is not on the model
        they picked — which is the whole difference between this and a dead pane.
        """
        eventlog.emit(
            "session.choice_refused",
            work_item=work_item.ref,
            harness=harness,
            kind=kind,
            name=name,
        )

    def _adapter_for(
        self, work_item: WorkItemRef, harness: str, cwd: str = ""
    ) -> Optional[HarnessAdapter]:
        """The operator's adapter with THIS work item's own model and effort applied.

        :meth:`_tmux_for`'s shape, two fields over. The no-choice path applies no
        model or effort, so a work item that chose nothing is launched on exactly
        the arguments it had before this feature existed (R6.1) — which is most
        of them.

        The base of the choice path is the shared adapter's **own** arguments,
        never a second read of the config (issue-377): the two branches leave
        from one adapter, so the argv with a choice is the argv without one plus
        the choice, by construction. ``cwd`` is the checkout a caller has just
        prepared — the post-gate spawn, whose registry record does not exist yet
        — so the choice the gate froze there is read from it rather than missed.

        Every launch of a work item's session resolves its adapter here, so this
        is also where the interaction mode reaches the argv (issue-426): in
        ``work-item`` mode nobody answers the pane, and the adapter is launched
        without its interactive question tool. Read from ``self.config`` at each
        launch, so a reloaded mode applies from the next one. It is never part of
        ``extra_args``, so the arguments recorded at launch — and the drift check
        comparing them — are unchanged by it.
        """
        adapter = self.adapters.get(harness)
        if adapter is None:
            return None
        adapter = adapter.with_unattended(self.config.interaction.unattended)
        model, effort = self._resolved_choice(work_item, harness, cwd)
        if not model and not effort:
            return adapter
        args = effective_args(
            adapter.extra_args,
            model_args(model, adapter) if model else (),
            effort_args(effort, adapter) if effort else (),
        )
        return adapter.with_args(args)

    def _choice_drifted(self, endpoint: Session) -> bool:
        """Whether this session is running on arguments the work item no longer wants.

        Compares what was **recorded at launch** against what resolves **now** —
        never against the config directly, so a session launched before the-loop
        recorded any of this (``harness_args`` empty) is left alone rather than
        respawned on the strength of a field it never had. That is the difference
        between a safety net and a stampede on upgrade.
        """
        if not endpoint.harness_args:
            return False
        adapter = self._adapter_for(endpoint.work_item, endpoint.harness)
        if adapter is None:
            return False
        if list(adapter.extra_args) == list(endpoint.harness_args):
            return False
        eventlog.emit(
            "session.choice_changed",
            work_item=endpoint.work_item.ref,
            harness=endpoint.harness,
            previous_model=endpoint.model or None,
            previous_effort=endpoint.effort or None,
        )
        logger.info(
            "%s is running on arguments it no longer resolves to; re-launching it "
            "(resuming the conversation) rather than delivering into the wrong one",
            endpoint.work_item.ref,
        )
        return True

    def _deliver_assignment(
        self, work_item: WorkItemRef, pr_number: Optional[int], text: str
    ) -> bool:
        """:meth:`_assign`, behind the ownership guard (issue-566): an
        assignment is a paste that is not an event, and an instance that saved
        the item or lost it to another types nothing into its sessions. A
        refusal is ``False`` — the skip the hook already knows."""
        return self._if_owned(
            work_item, None, lambda: self._assign(work_item, pr_number, text)
        )

    def _assign(
        self, work_item: WorkItemRef, pr_number: Optional[int], text: str
    ) -> bool:
        """The graph-assigns channel (issue-172): paste ``text`` into the session
        bound to the loop that just entered a node.

        The outer loop's assignments go to the work item's own session; an inner
        loop's to that PR's endpoint. ``False`` — no live target, or the paste
        failed — is a skip for the hook, never a block: the assignment is a
        nudge, and the state it describes is durable and re-rendered into every
        event prompt.
        """
        record = self.registry.find_by_work_item(work_item)
        if record is None:
            return False
        target = record
        if pr_number is not None:
            # The PR is in the work item's origin repository: its own on
            # GitHub, the mapped one for a Jira item (issue-475).
            try:
                pr_ref = origin_ref(work_item, self.cli_config, number=pr_number)
            except UnknownJiraProject as exc:
                logger.warning("not delivering the assignment: %s", exc)
                return False
            endpoint = record.endpoint_for(pr_ref)
            if endpoint is None or not endpoint.is_live:
                return False
            target = endpoint
        if not target.tmux_target:
            return False
        result = self.tmux.deliver(
            target, text, timeout=self.config.dispatch_timeout_seconds
        )
        eventlog.emit(
            "graph.assignment_delivered" if result.ok else "graph.assignment_failed",
            level="info" if result.ok else "warning",
            work_item=work_item.ref,
            endpoint=(target.work_item.ref if target is not record else None),
            error=(None if result.ok else result.error),
        )
        return bool(result.ok)

    def _notify_owner(
        self,
        owner: WorkItemRef,
        pull_request: WorkItemRef,
        transition: str,
        **facts: Any,
    ) -> str:
        """Tell the work item's own session that a pull request's session changed
        state (issue-538). ``delivered`` | ``skipped`` | ``failed``.

        A nudge, like an assignment: it moves no graph pointer and writes no
        state file, and it never fails the path it rides on — no raise, no
        retry, no released delivery. The text comes from
        :func:`the_loop.prnotice.render`, which takes no payload text at all.
        """
        fields = {
            "work_item": owner.ref,
            "pull_request": pull_request.ref,
            "transition": transition,
        }
        # The ownership guard (issue-566): a notice is a paste that is not an
        # event. Inside an admitted worker this reads nothing.
        with self.ownership.acting(
            owner, fresh_for=OWNERSHIP_FRESH_SECONDS
        ) as decision:
            if not decision.act:
                eventlog.emit(
                    "session.pr_notice_skipped", reason=decision.reason, **fields
                )
                return "skipped"
            return self._paste_notice(owner, pull_request, transition, fields, facts)

    def _paste_notice(
        self,
        owner: WorkItemRef,
        pull_request: WorkItemRef,
        transition: str,
        fields: Dict[str, str],
        facts: Dict[str, Any],
    ) -> str:
        """:meth:`_notify_owner`'s paste, once the ownership guard allowed it."""
        try:
            record = self.registry.find_by_work_item(owner)
            if record is None or not record.is_live or not record.tmux_target:
                eventlog.emit(
                    "session.pr_notice_skipped", reason="no-live-session", **fields
                )
                return "skipped"
            if record.is_paused:
                eventlog.emit("session.pr_notice_skipped", reason="paused", **fields)
                return "skipped"
            text = prnotice.render(transition, owner, pull_request, **facts)
            result = self.tmux.deliver(
                record, text, timeout=self.config.dispatch_timeout_seconds
            )
        except Exception as exc:  # noqa: BLE001 — a notice never breaks its path
            logger.warning(
                "could not tell %s that %s is %s: %s",
                owner.ref,
                pull_request.ref,
                transition,
                exc,
            )
            eventlog.emit(
                "session.pr_notice_failed", level="warning", error=str(exc), **fields
            )
            return "failed"
        if not result.ok:
            logger.warning(
                "could not tell %s that %s is %s: %s",
                owner.ref,
                pull_request.ref,
                transition,
                result.error,
            )
            eventlog.emit(
                "session.pr_notice_failed",
                level="warning",
                error=result.error,
                **fields,
            )
            return "failed"
        logger.info("told %s that %s is %s", owner.ref, pull_request.ref, transition)
        eventlog.emit("session.pr_notice_delivered", via="paste", **fields)
        return "delivered"

    def _after_inner_advance(
        self,
        record: Session,
        endpoint: Session,
        before: str,
        report: Optional[Any],
        after: Optional[GraphContext],
    ) -> None:
        """What an inner advance means for the work item's own session (issue-538).

        At most one notice: ``completed`` when the inner pointer moved to
        ``complete`` (its review approved) — then the outer gate that may be
        waiting on it is re-run (R2.2) — else ``escalated`` when the runtime
        reported the inner node escalated (R1.7). Anything else — a step
        between inner nodes, a wait, a block — is the PR session's own business.
        """
        if report is None:
            return
        from ..graph.hooks.loops import INNER_COMPLETE_NODE

        now = str(getattr(after, "current_node", "") or "")
        if now == INNER_COMPLETE_NODE and before != INNER_COMPLETE_NODE:
            self._notify_owner(record.work_item, endpoint.work_item, "completed")
            self._reevaluate_outer(record)
            return
        if str(getattr(report, "status", "") or "") == "escalated":
            self._notify_owner(
                record.work_item,
                endpoint.work_item,
                "escalated",
                inner_node=str(getattr(report, "node", "") or ""),
            )

    def _reevaluate_outer(self, record: Session) -> None:
        """Re-run the outer gate an inner loop may have released (issue-538, R2),
        off the calling thread.

        The close path runs inside :meth:`handle`, which the receiver calls
        before it answers the webhook. A passing re-run enters the next node,
        whose entry chain labels the ticket and pastes an assignment, and an
        operator's graph may bind a ``verify-tests`` command there. None of that
        belongs in front of a webhook's ``202``. The graph lock serialises this
        thread against the session's own claims, and
        :meth:`GraphLink.on_inner_loop_finished` never raises.
        """
        work_item, cwd = record.work_item, record.cwd
        thread = threading.Thread(
            target=self.graphlink.on_inner_loop_finished,
            args=(work_item, cwd),
            name=f"outer-reevaluate-{work_item.slug}",
            daemon=True,
        )
        thread.start()

    def _notify_closed(self, record: Session, endpoint: Session, merged: bool) -> None:
        """The ``merged`` / ``closed`` notice for one of ``record``'s pull requests.

        A close without a merge names the outer node and whether it waits on
        ``await-inner-loops``: the inner loop it holds on will not finish by
        itself, and the session is the one that can reopen, replace or escalate
        (issue-538, R1.6).
        """
        if merged:
            self._notify_owner(record.work_item, endpoint.work_item, "merged")
            return
        gate = self.graphlink.inner_loop_gate(record.work_item, record.cwd)
        outer_node, waits = gate if gate else ("", False)
        self._notify_owner(
            record.work_item,
            endpoint.work_item,
            "closed",
            outer_node=outer_node,
            outer_waits=waits,
        )

    def _record_pr_binding(self, routed: RoutedEvent, target: WorkItemRef) -> None:
        """Persist the **machine handle** "this PR's events reach ``target``".

        Called at the two moments a routing decision is actually made — an event
        delivered into an existing session, and a session spawned for a linked
        issue — so the binding is established by the same act that established
        the session, rather than re-derived from ``gh`` afterwards.

        One record now, not two (issue-370, R2.1). The machine's registry gets an
        endpoint keyed by the PR's ref, which is what routes its events here.
        The work item's **checked-in** ``work-item-state.json`` no longer gets a
        row: this function's ``pr`` comes from the router's linkage — a closing
        reference, an ``issue-<n>`` branch, a closing keyword — which is the
        right answer to "whose conversation hears this?" and the wrong one to
        "which pull requests deliver this work item?". The second question is
        answered only by ``the-loop sessions link-pr``, run by the session that
        opened the pull request.

        Writes nothing when the event carries no pull request, or when the PR
        *is* the target (a work item does not deliver itself). A write failure is
        logged and swallowed: a delivery is never lost because a piece of
        bookkeeping could not be written.
        """
        pr = pr_work_item(routed.event, routed.payload)
        if pr is None or pr.ref == target.ref:
            return
        try:
            self.registry.link_pull_request(target, pr)
        except OSError as exc:
            logger.warning(
                "could not record the session binding %s -> %s: %s; routing for "
                "this PR still depends on the linkage being derivable",
                pr.ref,
                target.ref,
                exc,
            )
            eventlog.emit(
                "session.link_failed",
                level="warning",
                work_item=target.ref,
                linked_ref=pr.ref,
                error=str(exc),
            )

    # -- execution control (issue-106) ------------------------------------------

    def _live_session_for(self, routed: RoutedEvent) -> Optional[Session]:
        """The first live (active or paused) session among the event's items.

        Resolves through stored bindings too (issue-172), so a ``the-loop stop``
        commented on a PR whose linkage has gone still stops the session that is
        actually running.
        """
        for item in routed.work_items:
            record = self.registry.record_owning(item)
            if record is not None:
                return record
        return None

    def _tracks(self, work_item: WorkItemRef) -> bool:
        """Whether this machine knows the work item at all (issue-329).

        A session record of any status, or a portable record carrying any
        section. The closure stamp is written only for these: an untracked
        issue closing in the repository must not create a record.
        """
        if self.registry.find_by_work_item(work_item, include_closed=True) is not None:
            return True
        store = self.control_store.store
        return any(store.section(work_item, name) is not None for name in SECTIONS)

    def _owner_of(self, ref: WorkItemRef) -> Optional[WorkItemRef]:
        """The work item ``ref`` delivers, when it is a pull request (issue-368).

        The dispatcher's half of the poller's own resolution, in the same order
        and over the same two sources: this machine's session records, then the
        portable records' pull-request ledgers. ``None`` means ``ref`` is a work
        item in its own right — a plain issue, a review, or a pull request that
        closes nothing the-loop tracks — and it keeps a record of its own.
        """
        try:
            record = self.registry.record_owning(ref)
        except (OSError, ValueError):
            record = None
        if record is not None and record.work_item.ref != ref.ref:
            return record.work_item
        try:
            owner = self.control_store.store.owner_of(ref)
        except (OSError, ValueError):
            owner = None
        if not owner:
            return None
        try:
            return WorkItemRef.parse(owner)
        except ValueError:
            return None

    def _drop_pr_ledger(self, owner: WorkItemRef, pr: WorkItemRef) -> None:
        """Forget a finished pull request's poll ledger under its owner.

        The ledger is what the poller has already seen on that pull request's
        thread; a merged or closed pull request is not listed again, so keeping
        it would leave the owner's record growing one dead map entry per
        delivery. Advisory: a failed write never fails a close.
        """
        try:
            self.control_store.store.write_pull_request_ledger(owner, pr.ref, None)
        except OSError as exc:  # noqa: BLE001 — bookkeeping never fails a close
            logger.debug("could not drop %s's poll ledger: %s", pr.ref, exc)

    def _record_closure(
        self,
        work_item: WorkItemRef,
        routed: RoutedEvent,
        reason: str,
        terminal: Any = _UNREAD,
    ) -> None:
        """Disarm the work item and stamp it `ended` (issue-329, decision-113).

        The part of a close that needs no session: forget what the item was
        last told to do, so a reopened item starts from a clean slate rather
        than inheriting a stale start/stop request; forget who was invited onto
        it, for the same reason (issue-307 — a grant is scoped to the item's
        active life); and write the closure fact.

        A **pull request that delivers a tracked work item** takes none of this
        (issue-368, R10.4): it is not a work item, so it has no arming to forget
        and no roster to clear, and stamping `ended` on it is what used to mint
        it a portable record of its own. Its upstream state goes where the pull
        request itself is recorded — the owner's `work-item-state.json` — and
        its nested poll ledger is dropped.

        The stamp also carries how the item **ended** (issue-452): its
        ``terminal`` record — read from the checkout by the caller before the
        checkout went, else here from the checkout the registry still records —
        and the ``outcome`` classified from it and the closure. That copy is what
        `the-loop check <ref>` answers from once normal cleanup has removed the
        checkout. ``completed`` is only ever the record's claim, never the
        closure's: a closed ticket says nothing about which phases ran. A second
        delivery of the same closure (the poller and the webhook both see it)
        finds the checkout gone; it keeps the record the first one stamped
        rather than replacing it with nothing.
        """
        owner = self._owner_of(work_item)
        if owner is not None:
            record = self.registry.find_by_work_item(owner, include_closed=True)
            if record is not None:
                self.graphlink.on_pr_state(
                    owner,
                    work_item,
                    record.cwd,
                    "merged" if reason == "pr-merged" else "closed",
                )
            self._drop_pr_ledger(owner, work_item)
            eventlog.emit(
                "work_item.pull_request_ended",
                work_item=owner.ref,
                pull_request=work_item.ref,
                state="merged" if reason == "pr-merged" else "closed",
            )
            return
        actor = event_actor(routed.event, routed.payload) or ""
        source = (
            "poll"
            if (routed.delivery_id or "").startswith(POLL_CLOSURE_DELIVERY_PREFIX)
            else "webhook"
        )
        stamp: Dict[str, Any] = {
            "state": "merged" if reason == "pr-merged" else "closed",
            "kind": "issue" if routed.event == "issues" else "pull-request",
            "reason": reason,
            "source": source,
            "actor": actor,
        }
        if terminal is _UNREAD:
            terminal = self._terminal_record(work_item)
        prior = self.control_store.ended(work_item) or {}
        if terminal is None and isinstance(prior.get("terminal"), dict):
            terminal = prior["terminal"]
        outcome = archive.closure_outcome(
            terminal,
            archive.cancelled(routed.event, routed.payload, reason)
            or prior.get("outcome") == archive.CANCELLED,
        )
        # The lifecycle hooks hear the end first (issue-344): `work_item_complete`
        # carries the closure's own facts and decides whether it is announced.
        complete = lifecycle.run(
            WorkItemComplete(
                work_item=WorkItem.from_ref(work_item, kind=stamp["kind"]),
                state=stamp["state"],
                kind=stamp["kind"],
                reason=reason,
                source=source,
                actor=actor,
                loop=self._loop_for_start(self.control_store.get(work_item)),
            )
        )
        # Announced BEFORE anything is cleared (issue-378 R3.1): the Slack
        # channel resolves the item's room from the declaration this method is
        # about to forget, and the closure is the room's last message.
        if complete.announce:
            self._announce_closed(work_item, stamp)
        self.control_store.clear(work_item)
        self.control_store.clear_started(work_item)
        self.collaborator_store.clear(work_item)
        self.quiz_store.clear(work_item)  # its pull requests' tables are final
        # The room outlives the work item; the-loop's claim on it does not
        # (issue-375). Cleared with the roster, so the channel is free to back
        # the next work item the moment this one ends.
        self.channel_store.clear(work_item)
        # The ending is added after the hooks heard the closure, so the
        # `work_item_complete` contract and the announcement keep their shape.
        stamp["outcome"] = outcome
        if terminal is not None:
            stamp["terminal"] = terminal
        self.control_store.record_ended(work_item, stamp)
        eventlog.emit(
            "work_item.ended",
            work_item=work_item.ref,
            state=stamp["state"],
            kind=stamp["kind"],
            reason=reason,
            outcome=outcome,
            source=source,
            actor=actor or None,
            delivery_id=routed.delivery_id or None,
        )

    def _terminal_record(
        self, work_item: WorkItemRef, cwd: str = ""
    ) -> Optional[Dict[str, Any]]:
        """How ``work_item`` ended, read from its checkout (issue-452).

        ``cwd`` is the session's checkout when the caller has one in hand;
        otherwise the checkout the registry still records, live or closed. A
        checkout that is no longer a directory has nothing to read, and the
        coupling's own gates (ownership, containment) decide the rest — every
        failure is ``None``, and a closure is never held up by it.
        """
        try:
            if not cwd:
                record = self.registry.find_by_work_item(work_item, include_closed=True)
                cwd = record.cwd if record is not None else ""
            if not cwd or not Path(cwd).is_dir():
                return None
            # A coupling injected by an embedder or a test may predate
            # issue-452; one without the read has no record to give.
            read = getattr(self.graphlink, "terminal_record", None)
            if not callable(read):
                return None
            terminal = read(work_item, cwd)
        except Exception as exc:  # noqa: BLE001 — a read never costs a closure
            logger.debug("could not read %s's terminal record: %s", work_item.ref, exc)
            return None
        return terminal if isinstance(terminal, dict) else None

    def _keep_terminal_for_hold(self, work_item: WorkItemRef, cwd: str) -> None:
        """A checkout is about to go while its closure is held (issue-452).

        An operator's `sessions close`/`stop` or `cleanup` during the endgame
        hold removes the checkout before the sweeper stamps the closure, so the
        record is read now and kept on the held entry for that stamp.
        """
        with self._closing_lock:
            entry = self._closing.get(work_item.ref)
        if entry is None or entry.terminal is not None:
            return
        entry.terminal = self._terminal_record(work_item, cwd)

    def _backfill_terminal(self, work_item: WorkItemRef, cwd: str) -> None:
        """Add the terminal record to a stamp that has none, before cleanup (issue-452).

        A work item that closed before issue-452, or whose checkout the closure
        kept (``keepCheckoutOnClose``) but could not read, is stamped without a
        record. The explicit cleanup is the last moment its checkout exists, so
        the record is read here first. An item that has not ended gets no stamp:
        cleanup of an open item is not an ending.
        """
        ended = self.control_store.ended(work_item)
        if ended is None or isinstance(ended.get("terminal"), dict):
            return
        terminal = self._terminal_record(work_item, cwd)
        if terminal is None:
            return
        stamp = dict(ended)
        stamp["terminal"] = terminal
        stamp["outcome"] = archive.closure_outcome(
            terminal,
            ended.get("outcome") == archive.CANCELLED
            or ended.get("reason") == "pr-closed",
        )
        # Written only if nothing changed the stamp while the checkout was read:
        # a reopen cleared in that window must not be brought back.
        with self.control_store.store.lock():
            if self.control_store.ended(work_item) != ended:
                return
            self.control_store.record_ended(work_item, stamp)

    # -- lifecycle hooks (issue-344) ----------------------------------------------

    def _loop_for_start(self, record: Optional[ControlRecord]) -> str:
        """The loop a work item walks, as far as the control record says: the
        operator's graph the arming command selected, the command's current
        binding, or the shipped loop the command means. The state file is not
        consulted — at `work_item_start` there is no checkout yet. A paused or
        resumed item answers with the command that armed it (issue-524)."""
        command = (record.armed_by or record.command) if record is not None else START
        if record is not None and record.loop:
            return record.loop
        bound = self.config.control.bindings.get(command, "")
        if bound:
            return bound
        return LOOP_FOR_CONTROL_COMMAND.get(command, PDLC_WORK_ITEM_LOOP)

    def _loop_of(self, work_item: WorkItemRef, cwd: str) -> str:
        """The loop recorded in the work item's state, when a checkout can say."""
        try:
            ctx = self.graphlink.context(work_item, cwd)
        except Exception:  # noqa: BLE001 — a fact for the hooks, never a fault
            return ""
        return str(getattr(ctx, "loop", "") or "") if ctx is not None else ""

    def _start_permitted(self, work_item: WorkItemRef, routed: RoutedEvent) -> bool:
        """Run `work_item_start` once per arming; False when a hook refused it.

        A refusal disarms the item (so the next event does not re-ask and re-refuse
        forever), says why on the ticket in one marked comment, and settles the
        event — a decision, not a failed delivery, so nothing is retried.
        """
        if not self.control_store.mark_started(work_item):
            return True
        record = self.control_store.get(work_item)
        ctx = lifecycle.run(
            WorkItemStart(
                work_item=WorkItem.from_ref(
                    work_item, kind=_item_kind(work_item, routed)
                ),
                loop=self._loop_for_start(record),
                command=record.command if record is not None else "",
                actor=(record.actor if record is not None and record.actor else "")
                or (event_actor(routed.event, routed.payload) or ""),
                harness=self._default_harness(),
                instance=self.config.instance.name,
            )
        )
        if ctx.proceed:
            return True
        self.control_store.clear(work_item)
        self.control_store.clear_started(work_item)
        self._record_refusal(WorkItemStart.POINT, work_item, ctx.reason)
        self._explain_refusal(routed, "hook-refused", ctx.reason)
        self._settle(routed, "hook-refused")
        return False

    def _input_received(
        self, record: Session, endpoint: Session, routed: RoutedEvent, loop: str = ""
    ) -> Optional[RoutedEvent]:
        """Run `input_received` for a person's comment or review; the event to deliver
        (its body reworded if a hook said so), or None when a hook refused it.

        Only a content-bearing event with a human author is input — a CI status, a
        label, an open/close action carries no text of a person's and is not asked
        about. A refusal is a decision, not a failed delivery: the ticket is told in
        one marked comment, the event is settled, nothing is retried.
        """
        body = event_body(routed.event, routed.payload)
        actor = event_actor(routed.event, routed.payload)
        if body is None or not actor:
            return routed
        ctx = lifecycle.run(
            InputReceived(
                work_item=WorkItem.from_ref(record.work_item),
                kind="comment",
                actor=actor,
                source="comment",
                event=routed.event,
                endpoint=_endpoint_item(record.work_item, endpoint.work_item),
                loop=loop,
                text=body,
            )
        )
        if not ctx.proceed:
            self._record_refusal(InputReceived.POINT, record.work_item, ctx.reason)
            self._explain_refusal(routed, "input-refused", ctx.reason)
            self._settle(routed, "input-refused")
            return None
        if ctx.text != body:
            return _with_body(routed, ctx.text)
        return routed

    def _command_permitted(self, command: str, routed: RoutedEvent, actor: str) -> bool:
        """Run `input_received` for a control command; False when a hook refused it
        (recorded as `control.rejected`, reason `input-refused`, and explained)."""
        target = self._target_work_item(routed)
        ctx = lifecycle.run(
            InputReceived(
                work_item=WorkItem.from_ref(target)
                if target is not None
                else WorkItem(),
                kind="command",
                actor=actor,
                source="comment",
                command=command,
                event=routed.event,
                text=event_body(routed.event, routed.payload) or "",
            )
        )
        if ctx.proceed:
            return True
        if target is not None:
            self._record_refusal(InputReceived.POINT, target, ctx.reason)
        self._reject_control(command, routed, actor, "input-refused", detail=ctx.reason)
        return False

    def _before_launch(
        self,
        work_item: WorkItemRef,
        endpoint: WorkItemRef,
        adapter: HarnessAdapter,
        prompt: str,
        cwd: str,
        model: str = "",
        effort: str = "",
        respawn: bool = False,
        harness: str = "",
    ) -> SessionSpawn:
        """Run `session_spawn` with the launch as it is about to happen."""
        return lifecycle.run(
            SessionSpawn(
                work_item=WorkItem.from_ref(work_item),
                endpoint=_endpoint_item(work_item, endpoint),
                harness=harness or self._default_harness(),
                cwd=cwd,
                model=model,
                effort=effort,
                harness_args=list(adapter.extra_args),
                respawn=respawn,
                loop=self._loop_of(work_item, cwd),
                prompt=prompt,
            )
        )

    def _after_launch(
        self, work_item: WorkItemRef, session: Session, respawn: bool = False
    ) -> SessionSpawned:
        """Run `session_spawned` for a registered session."""
        return lifecycle.run(
            SessionSpawned(
                work_item=WorkItem.from_ref(work_item),
                endpoint=_endpoint_item(work_item, session.work_item),
                harness=session.harness,
                harness_session_id=session.harness_session_id,
                tmux_target=session.tmux_target,
                cwd=session.cwd,
                model=session.model,
                effort=session.effort,
                harness_args=list(session.harness_args),
                respawn=respawn,
            )
        )

    def _record_refusal(self, point: str, work_item: WorkItemRef, reason: str) -> None:
        logger.warning(
            "a lifecycle hook refused %s for %s: %s", point, work_item.ref, reason
        )
        eventlog.emit(
            "hooks.refused",
            level="warning",
            point=point,
            work_item=work_item.ref,
            reason=reason or None,
        )

    def _refuse_launch(
        self, work_item: WorkItemRef, routed: RoutedEvent, launch: SessionSpawn
    ) -> bool:
        """A `session_spawn` hook said no: nothing is launched, the ticket is told
        once, the event is settled as decided. True — handled, never retried."""
        self._record_refusal(SessionSpawn.POINT, work_item, launch.reason)
        eventlog.emit(
            "session.spawn_failed",
            level="warning",
            work_item=work_item.ref,
            harness=launch.harness,
            error=f"refused by a lifecycle hook: {launch.reason or 'no reason given'}",
            will_retry=False,
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
        )
        self._explain_refusal(routed, "hook-refused", launch.reason)
        self._settle(routed, "hook-refused")
        return True

    def _announce_closed(self, work_item: WorkItemRef, stamp: Dict[str, str]) -> None:
        """Publish ``work-item.closed`` on the bus (issue-378 R3) — fixed words
        and the closure's own facts, never a comment's text. Best-effort: the
        publisher never raises by contract, and this guards the seam itself."""
        if self.lifecycle is None:
            return
        state = stamp.get("state") or "closed"
        kind = (
            strings.t("webhook.dispatcher.closure.kind-pull-request")
            if stamp.get("kind") == "pull-request"
            else strings.t("webhook.dispatcher.closure.kind-issue")
        )
        who = (
            strings.t("webhook.dispatcher.closure.by", actor=stamp["actor"])
            if stamp.get("actor")
            else ""
        )
        text = strings.t(
            "webhook.dispatcher.closure.announce",
            ref=work_item.ref,
            state=state,
            kind=kind,
            who=who,
        )
        detail = {k: v for k, v in stamp.items() if v}
        try:
            self.lifecycle("work-item.closed", work_item.ref, text, detail)
        except Exception:  # noqa: BLE001 — a channel bug never touches a closure
            logger.exception("announcing the closure of %s raised", work_item.ref)

    def _record_reopen(self, routed: RoutedEvent, source: str) -> None:
        """Clear the closure stamp of every ref the event reopened (issue-329)."""
        reopened = _closing_refs(routed)  # the object the payload names, any action
        for item in routed.work_items:
            if item.ref in reopened:
                self._cancel_close(item.ref, source)
            if item.ref in reopened and self.control_store.clear_ended(item):
                logger.info("%s is open again; its closure stamp is cleared", item.ref)
                eventlog.emit(
                    "work_item.reopened",
                    work_item=item.ref,
                    source=source,
                    delivery_id=routed.delivery_id or None,
                )

    def _record_graph_command(
        self, command: str, routed: RoutedEvent, actor: str
    ) -> None:
        """Record a graph-directed control command and let the event continue.

        Deliberately does **not** touch the session registry: `execute` neither
        arms nor disarms anything, so recording it as a control *action* would
        make a work item look started when all that happened is its owner chose
        its phases. The paper trail is the event log plus the gate's own
        confirmation comment on the ticket.
        """
        target = self._target_work_item(routed)
        eventlog.emit(
            "control.command",
            command=command,
            work_item=target.ref if target is not None else "",
            actor=actor,
            source="comment",
            effect="handed-to-graph",
        )
        logger.info(
            "control command %s from %s: handed to the graph's phase-selection gate",
            command,
            actor,
        )

    def _apply_collaborator(
        self, control: ControlResult, routed: RoutedEvent, actor: str
    ) -> None:
        """Grant or revoke work-item collaborator status (issue-307).

        Reached only after the same named-and-allowlisted-actor check every other
        control command passes, which is what makes a grant untransferable: a
        collaborator's own `add-collaborator` is refused upstream, so there is no
        transitive grant to reason about here.

        Deliberately writes **no** :class:`ControlStore` record. These commands do not
        arm, disarm or select a graph, and recording one as the work item's control
        state would make an item look started because somebody was invited to it.
        """
        command = control.command or ""
        target = self._target_work_item(routed)
        if target is None:  # unreachable: handle() drops an event with no items
            return
        # Each token is one grant (issue-389 R3.5): a login and a Slack id in one
        # comment are two people unless the roster already knows them as one.
        grants = [{"login": login} for login in control.subjects] + [
            {"slack": member} for member in control.slack
        ]
        if not grants:
            # The keyword with nobody named. Refused rather than guessed at: the only
            # text this command may act on is a token that matched GitHub's login
            # grammar or the `slack:<member id>` one, and there was none.
            self._reject_control(command, routed, actor, "missing-collaborator")
            return
        note = str((routed.payload.get("comment") or {}).get("html_url") or "")
        for ids in grants:
            if command == ADD_COLLABORATOR:
                changed = self.collaborator_store.add(
                    target, actor=actor, source="comment", note=note, **ids
                )
                effect = "granted" if changed else "already-granted"
            else:
                changed = self.collaborator_store.remove(target, **ids)
                effect = "revoked" if changed else "not-a-collaborator"
            logger.info(
                "control command %s from %s on %s: %s %s",
                command,
                actor or "(unknown)",
                target.ref,
                effect,
                ids.get("login") or f"slack:{ids.get('slack', '')}",
            )
            eventlog.emit(
                "control.command",
                work_item=target.ref,
                command=command,
                source="comment",
                actor=actor or None,
                collaborator=ids.get("login") or None,
                slack=ids.get("slack") or None,
                effect=effect,
                delivery_id=routed.delivery_id or None,
            )
        # The comment WAS the instruction — executed here, never forwarded — so the
        # delivery it arrived on is finished with (issue-270).
        self._settle(routed, SETTLED_CONTROL_EXECUTED)

    def _apply_channel(
        self, control: ControlResult, routed: RoutedEvent, actor: str
    ) -> None:
        """Declare or undeclare a work item's collaboration channel (issue-375).

        Reached after the same named-and-allowlisted-actor check every other control
        command passes — a declaration moves where the-loop talks about a work item,
        so it is the operator's people who may make one, never a collaborator.

        Writes **no** :class:`ControlStore` record, for :meth:`_apply_collaborator`'s
        reason: naming a room neither arms nor disarms anything, and recording it as
        the work item's control state would make an item look started because
        somebody said where it would be discussed.

        The declaration is a fact; the channel acts on it when it next posts,
        which is what makes the order of "declare" and "start" immaterial (R1.8).
        Since issue-397 (O1) a *new* declaration also opens the work item's
        conversation right away through the injected opener — the same
        idempotent open the spawn path makes — so the room hears that it is now
        the conversation the moment a person declares it, not only when the
        item starts. Best-effort: nothing about the declaration depends on it.
        """
        command = control.command or ""
        target = self._target_work_item(routed)
        if target is None:  # unreachable: handle() drops an event with no items
            return
        if control.refusal:
            # `--listen` with a mode the-loop does not know (issue-389 A12).
            # Refused whole rather than declared with a default the person did
            # not ask for; the parser already emptied the subjects.
            logger.warning("refusing the %s command: %s", command, control.refusal)
            self._reject_control(command, routed, actor, "unknown-listen-mode")
            return
        if not control.subjects:
            # The keyword with no channel named, or one that did not match the
            # grammar — a channel NAME rather than an id is the common case.
            # Refused rather than guessed at, exactly as `missing-collaborator` is.
            self._reject_control(command, routed, actor, "missing-channel")
            return
        note = str((routed.payload.get("comment") or {}).get("html_url") or "")
        listen = control.listen or DEFAULT_LISTEN
        for ref in control.subjects:
            try:
                # A person types the name they know; the record keeps the id the
                # ingress routes on (PR #376 review). Resolution is the only step
                # here that talks to a workspace, so it is also the only one that
                # can fail on a channel that is real but invisible to the bot.
                channel, name = self._resolve_channel(ref)
                if command == ADD_CHANNEL:
                    changed, replaced = self.channel_store.add(
                        target,
                        channel,
                        actor=actor,
                        source="comment",
                        note=note,
                        name=name,
                        listen=listen,
                    )
                    effect = "declared" if changed else "already-declared"
                    if changed:
                        self._confirm_room(target.ref)
                else:
                    changed = self.channel_store.remove(target, channel)
                    replaced = None
                    effect = "undeclared" if changed else "not-a-channel"
            except ChannelTakenError as exc:
                # One channel backs one work item (R3.4): attributing a room's
                # messages is the whole feature, and two owners make that a guess.
                logger.warning("refusing to declare %s on %s: %s", ref, target.ref, exc)
                self._reject_control(command, routed, actor, "channel-taken")
                return
            except ValueError as exc:
                # A ref that parsed but names no channel this bot can see, or a
                # name that could not be resolved at all. Refused rather than
                # stored: a declaration that fails at the first post is worse
                # than one that never happened. The resolver's own text (which
                # since issue-393 B1 distinguishes a truncated listing from a
                # true miss) rides along as the refusal's detail (R2.5).
                logger.warning("refusing the %s command: %s", command, exc)
                self._reject_control(
                    command, routed, actor, "missing-channel", detail=str(exc)
                )
                return
            logger.info(
                "control command %s from %s on %s: %s %s%s",
                command,
                actor or "(unknown)",
                target.ref,
                effect,
                ref,
                f" (replacing {replaced.ref})" if replaced else "",
            )
            eventlog.emit(
                "control.command",
                work_item=target.ref,
                command=command,
                source="comment",
                actor=actor or None,
                channel=ref,
                replaced=replaced.ref if replaced else None,
                listen=listen if command == ADD_CHANNEL else None,
                effect=effect,
                delivery_id=routed.delivery_id or None,
            )
        # The comment WAS the instruction — executed here, never forwarded — so the
        # delivery it arrived on is finished with (issue-270).
        self._settle(routed, SETTLED_CONTROL_EXECUTED)

    def _confirm_room(self, work_item: str) -> None:
        """Open ``work_item``'s conversation now that a room was declared for it
        (issue-397 O1), so the room gets its "every update about … is posted
        here" message at the declaration rather than at the first update.

        The opener is the spawn path's (issue-317): idempotent by the channel's
        contract, so a conversation already in that room posts nothing, and one
        bound elsewhere moves the way the next event would have moved it. None
        (tests, embedders that opted out) confirms nothing, and a failure is the
        bus's own result: the declaration stands either way.
        """
        if self.opener is None:
            return
        try:
            self.opener(work_item)
        except Exception:  # noqa: BLE001 — a confirmation never undoes a declaration
            logger.exception(
                "could not confirm %s's room after declaring it", work_item
            )

    def _resolve_channel(self, ref: str):
        """``(ChannelRef, name)`` for ``ref`` — its id, plus the name if given.

        A seam rather than a call so a test can drive the whole command path with
        no workspace, and so the one place a name becomes an id is nameable.
        Raises :class:`ValueError` exactly as :func:`resolve_channel_ref` does.
        """
        from ..workchannels import parse_channel_ref, resolve_channel_ref

        channel = parse_channel_ref(ref)
        if channel is None:  # unreachable: `parse_command` validated it
            raise ValueError(f"not a channel: {ref!r}")
        return resolve_channel_ref(channel, self.cli_config)

    def _apply_control(self, command: str, routed: RoutedEvent, loop: str = "") -> None:
        """Execute a control command carried by an authorized user's comment.

        The command itself is one of four constants (never text from the body),
        and the work item it acts on is the router's own extraction — so nothing
        payload-derived reaches a session, a path or a harness invocation.

        ``loop`` is the operator's own loop an arming command selected
        (issue-343) — looked up from the operator's bindings by the matched
        word, never read from the body — and is recorded with the command so the
        spawn that follows walks it.
        """
        actor = event_actor(routed.event, routed.payload) or ""
        session = self._live_session_for(routed)
        target = self._target_work_item(routed)
        if command == REVIEW:
            # A review binds to the PULL REQUEST itself (issue-279): the router
            # orders a PR's linked work items first — right for delivery, where
            # the ticket is the work item, wrong for a review, whose subject is
            # the change. The router's own extraction, never payload text; on a
            # plain issue it is None and the ordinary target stands.
            pr = pr_work_item(routed.event, routed.payload)
            if pr is not None:
                target = pr
                session = self.registry.record_owning(pr)
        if target is None:  # unreachable: handle() drops an event with no items
            return
        note = str((routed.payload.get("comment") or {}).get("html_url") or "")

        def record() -> None:
            self.control_store.record(
                target,
                command,
                source="comment",
                actor=actor,
                note=note,
                instance=self.config.instance.name,
                loop=loop,
            )

        # An **arming** command (start/resume/contribute/do) is recorded only when
        # it can act now; a **disarming** one (pause/stop) is recorded whether or
        # not there was anything to act on. The asymmetry is the point (owner
        # decision on PR #107): a start on a work item that is not armed must
        # leave *no* standing request, or labelling the item later would start
        # it — which is exactly the "labelling is the trigger" behaviour
        # issue-106 removes. Disarming, by contrast, must persist: a stopped
        # item must not re-spawn on the next event. `contribute` (issue-185) and
        # `do` (issue-225) are `start` at this seam in every respect — the
        # durable record's command value is what later selects their loop.
        if command in SPAWN_COMMANDS:
            if session is None:
                refusal = self._spawn_refusal(
                    routed, control_command=command, target=target
                )
                if refusal:
                    self._reject_control(command, routed, actor, refusal)
                    return
                record()
                self._on_unmatched(routed, control_command=command, target=target)
                return
            record()
            effect = "resumed" if self.registry.resume(target) is not None else "noop"
        elif command == RESUME:
            if self.registry.resume(target) is None:
                # Nothing paused to resume. Deliberately NOT recorded: resume is
                # an arming command, and an unarmed item must not be left armed.
                self._reject_control(command, routed, actor, "nothing-to-resume")
                return
            record()
            effect = "resumed"
        elif command == PAUSE:
            record()
            effect = "paused" if self.registry.pause(target) is not None else "noop"
        elif command == STOP:
            record()
            if session is None:
                effect = "noop"
            else:
                self.close_session(session, routed, reason="stopped")
                effect = "stopped"
        elif command in TEARDOWN_COMMANDS:
            # Deliberately **not** gated on a live session (issue-186 R4.1): the
            # whole point of the retroactive path is a work item whose session is
            # long gone but whose checkout is still on disk. Recorded first and
            # unconditionally, like the other disarming commands — an item whose
            # resources have been released must not re-spawn on the next event,
            # whether or not there turned out to be anything to release.
            record()
            outcome = self.cleanup_work_item(
                target, reason="cleanup requested", actor=actor, source="comment"
            )
            if not outcome.ok:
                effect = "partial"
            else:
                effect = "cleaned" if outcome.found else "nothing-to-clean"
        else:  # unreachable: parse_command only yields the declared commands
            record()
            effect = "noop"

        logger.info(
            "control command %s from %s on %s: %s",
            command,
            actor or "(unknown)",
            target.ref,
            effect,
        )
        eventlog.emit(
            "control.command",
            work_item=target.ref,
            command=command,
            source="comment",
            actor=actor or None,
            effect=effect,
            loop=loop or None,
            delivery_id=routed.delivery_id or None,
        )
        # The comment WAS the instruction — executed here, never forwarded — so
        # the delivery it arrived on is finished with (issue-270). Left unsaid,
        # the poll path counted delivery attempts for a comment nobody was
        # delivering, and a re-forward after a restart would execute the command a
        # second time (for `cleanup`, releasing local resources twice).
        self._settle(routed, SETTLED_CONTROL_EXECUTED)

    def _reject_control(
        self,
        command: str,
        routed: RoutedEvent,
        actor: str,
        reason: str,
        *,
        acknowledge: bool = True,
        detail: str = "",
    ) -> None:
        """Record a recognised command that could not be honoured (nothing runs).

        The refusal is acknowledged on the comment that carried the command
        (issue-371) — the person who typed it is inside the trust boundary
        already, so a 😕 discloses nothing that executing the command would not.
        ``acknowledge=False`` is :meth:`_refuse_scope`'s: a command this
        instance refuses as *out of its scope* leaves no mark at all.

        Since issue-393 (B2/R2.5) the reaction is not the whole story: for a
        reason with a known remedy (:data:`CONTROL_REFUSAL_REMEDIES`), one
        marked reply is posted on the work item saying *why* and *what to do*,
        so the person on the ticket or on a phone is not left to read the daemon
        log. ``detail`` carries a resolver's own specific text (e.g. the
        channel-resolver's ``ValueError``) to append; it is never posted for an
        out-of-scope refusal (``acknowledge=False``), whose owner is another
        instance.
        """
        refs = [item.ref for item in routed.work_items]
        logger.warning(
            "refusing the %s command on %s: %s",
            command,
            ", ".join(refs),
            (
                "the work item is not armed for autonomous execution "
                f"(spawnOnUnmatched={self.config.spawn_on_unmatched!r}, "
                f"labels {self.config.auto_execute_labels!r})"
                if reason == "spawn-policy"
                else reason
            ),
        )
        eventlog.emit(
            "control.rejected",
            level="warning",
            work_items=refs,
            command=command,
            source="comment",
            actor=actor or None,
            reason=reason,
            delivery_id=routed.delivery_id or None,
        )
        if acknowledge:
            self._explain_refusal(routed, reason, detail)
        # A decision about the command, not a failed delivery: retrying it would
        # reach the same answer, so the delivery is settled (issue-270).
        self._settle(routed, SETTLED_CONTROL_REJECTED, acknowledge=acknowledge)

    def _explain_refusal(self, routed: RoutedEvent, reason: str, detail: str) -> None:
        """Post one marked reply saying why a control keyword was refused (R2.5).

        Best-effort and never raises: a refusal that cannot also be explained is
        still a refusal (the reaction and the log stand). Only reasons with a
        known remedy are explained; an unknown one leaves the reaction as the
        whole acknowledgement, exactly as before.
        """
        remedy = CONTROL_REFUSAL_REMEDIES.get(reason)
        if not remedy:
            return
        body = remedy if not detail else f"{remedy}\n\n> {detail}"
        marked = mark_self_authored(f"⚠️ {body}")
        api = self.config.control.github
        for item in routed.work_items:
            try:
                ok, error = post_issue_comment(item, marked, api=api)
                if not ok:
                    logger.debug(
                        "slack: could not post the refusal explanation on %s (%s)",
                        item.ref,
                        error,
                    )
            except Exception:  # noqa: BLE001 — explaining a refusal never fails one
                logger.debug(
                    "slack: posting the refusal explanation on %s raised; "
                    "the reaction and log stand",
                    item.ref,
                )

    def close_session(
        self,
        session: Session,
        routed: Optional[RoutedEvent] = None,
        reason: str = "",
    ) -> bool:
        """End a session: registry entry, tmux/harness, workspace checkout.

        The one close path, shared by the work item's own closure (issue-94), by
        an explicit stop from a comment and by ``the-loop sessions stop``
        (issue-106) — so however execution is stopped, exactly as little is left
        behind as a merge leaves.

        ``routed`` is the event that caused it, when there is one; without it the
        repository is taken from the session's own work-item ref, which is all
        the workspace cleanup needs.

        Returns whether a workspace checkout was removed with it — the one fact
        about a close that its caller cannot observe for itself, and what lets
        ``sessions reset`` say "removed workspace" truthfully instead of
        "workspace: maybe" (issue-137). Callers that do not care ignore it.
        """
        self._keep_terminal_for_hold(session.work_item, session.cwd)
        self.registry.close(session.work_item)
        # The graph's `session: inherit` binding goes dead with the session
        # (issue-148, D6). Best-effort — a failure leaves a stale binding the
        # next spawn re-records; the registry above stays the authority.
        self.graphlink.on_close(session.work_item, session.cwd)
        if session.tmux_target:
            self._close_tmux(session)
        payload = (
            routed.payload
            if routed is not None
            else _repo_payload(session.work_item, self.cli_config)
        )
        cleaned = self._cleanup_workspace(session, payload)
        if reason:
            logger.info("closed session %s (%s)", session.work_item.ref, reason)
        return cleaned

    # -- cleanup (issue-186) -----------------------------------------------------

    def cleanup_work_item(
        self,
        work_item: WorkItemRef,
        *,
        reason: str = "",
        actor: str = "",
        source: str = "",
        keep_tmux: bool = False,
    ) -> CleanupOutcome:
        """Release everything this machine holds for ``work_item`` **locally**.

        The one teardown path, shared by the cleanup keyword, the CLI/API/MCP
        verb and an authorized closure — so however cleanup is asked for, exactly
        the same things go.

        Two things it is deliberately *not*. It is not ``close_session``: that
        transitions a record and honours the retention settings
        (``keepSessionOnClose``, ``keepCheckoutOnClose``), which answer "what
        should survive the end of the work". The **explicit** cleanup verb is the
        operator saying they are done with all of it, so it consults neither — a
        retention default that silently made this a no-op would be a verb that
        lies. And it is not ``sessions reset``: the **portable** record
        (``control``, ``poll``, ``graph``) is untouched, because persistence and
        tracking are exactly what outlive the machine.

        ``keep_tmux`` (issue-393 B11) is the one exception, and it exists for the
        **automatic** cleanup a closure triggers — not the operator's verb. When
        the graph-complete path has just *retained* the tmux session because
        ``keepSessionOnClose`` is set, the closure that follows must not turn
        round and kill it 300 ms later: the transcript issue-86 keeps is the whole
        point. With ``keep_tmux`` the endpoints' harnesses are still ended (a
        retained session is a record, not a live agent), the checkout and the
        session record still go — only the tmux pane survives, exactly as
        ``_close_tmux`` leaves it. The explicit verb passes ``False`` and kills
        it, as before.

        The graph move comes first: the ``cleanup`` node's entry chain writes
        into the checkout this call is about to delete.
        """
        record = self.registry.find_by_work_item(work_item, include_closed=True)
        cwd = record.cwd if record is not None else self.config.spawn_workdir
        # Before anything is entered or removed (issue-452): the record is a
        # copy of the checkout's state as the item left it, not as cleanup does.
        if record is not None:
            self._keep_terminal_for_hold(work_item, record.cwd)
            self._backfill_terminal(work_item, record.cwd)
        self.graphlink.on_cleanup(work_item, cwd, reason=reason)
        end_session = (
            self._retain_endpoint
            if keep_tmux and self.config.tmux.keep_session_on_close
            else self._end_endpoint
        )
        return cleanup_work_item(
            work_item,
            registry=self.registry,
            end_session=end_session,
            remove_checkout=self._remove_checkout,
            actor=actor,
            source=source,
        )

    # -- the endgame (issue-405 P2) ----------------------------------------------

    def _close_ended_session(
        self,
        session: Session,
        routed: RoutedEvent,
        reason: str,
        *,
        context: Optional[GraphContext] = None,
        waited: Optional[float] = None,
        finished: Optional[bool] = None,
        held_terminal: Optional[Dict[str, Any]] = None,
    ) -> None:
        """End a session whose work item ended — the one close, in today's order.

        ``close_session`` (registry, tmux/harness, checkout), then the closure
        stamp (issue-329 — before the cleanup, which is where the pre-stamp order
        had the two clears), the ``session.autoclosed`` record, then the cleanup
        an authorized closer earns. ``waited``/``finished`` are set when the
        closure was **held** first (issue-405 P2) and say how long and whether the
        session's completion claim ended it; a session an operator closed during
        the hold (`sessions close`, `cleanup`) is only stamped, never closed twice.

        ``merged`` is no longer ``reason == "pr-merged"`` alone: an issue closed by
        the merge that delivered it says so, from the pull request the daemon
        already recorded as merged in the work item's own state (issue-368).
        """
        ref = session.work_item.ref
        if (
            waited is not None
            and self.registry.find_by_work_item(session.work_item) is None
        ):
            logger.info(
                "%s was closed by an operator while its closure was held; stamping "
                "the closure only",
                ref,
            )
            if self.control_store.ended(session.work_item) is None:
                self._record_closure(
                    session.work_item,
                    routed,
                    reason,
                    terminal=_UNREAD if held_terminal is None else held_terminal,
                )
            return
        if context is None:
            context = self._graph_context(session)
        merged = reason == "pr-merged" or bool(
            context is not None and context.delivered_by_merge
        )
        # Read BEFORE `close_session` (issue-452): it removes the checkout unless
        # `keepCheckoutOnClose`, and the state file this copies lives there.
        terminal = self._terminal_record(session.work_item, session.cwd)
        self.close_session(session, routed)
        self._record_closure(session.work_item, routed, reason, terminal=terminal)
        logger.info("auto-closed session %s (%s)", ref, reason)
        fields: Dict[str, Any] = {
            "work_item": ref,
            "reason": reason,
            "merged": merged,
            "delivery_id": routed.delivery_id or None,
        }
        if waited is not None:
            fields["waited_seconds"] = round(waited, 1)
            fields["finished"] = bool(finished)
        eventlog.emit("session.autoclosed", **fields)
        self._cleanup_after_close(session.work_item, routed, reason)

    def _graph_context(self, session: Session) -> Optional[GraphContext]:
        """The work item's graph context, read-only — ``None`` when it cannot be
        read (no checkout, a foreign one, an unreadable state, the coupling off,
        or a fault). Every caller treats ``None`` as *cannot tell*."""
        try:
            return self.graphlink.context(session.work_item, session.cwd)
        except Exception as exc:  # noqa: BLE001 — a graph fault is "cannot tell"
            logger.debug(
                "could not read the graph for %s: %s", session.work_item.ref, exc
            )
            return None

    def _defer_close(
        self, session: Session, routed: RoutedEvent, reason: str
    ) -> Tuple[bool, Optional[GraphContext]]:
        """Whether to **hold** this closure for the session's endgame (issue-405 P2).

        Held when every one of these is true, and closed at once otherwise —
        every doubt answers *close now*, today's behaviour:

        - ``routing.tmux.finishGraceSeconds`` is positive;
        - the work item ended by completion (``issue-closed`` or ``pr-merged``),
          not by an abandoned pull request;
        - the session is live and its tmux pane is still running;
        - the graph can be read, its pointer stands on a **terminal** node, and
          that node has not been exited — the session is in `finish-tasks`,
          posting the completion summary the merge's `Closes #N` raced.

        A closure already held for the ref is a no-op (the poller re-detecting
        the same closure, a webhook redelivery). Returns the context it read so
        the immediate path need not read it twice.
        """
        grace = float(self.config.tmux.finish_grace_seconds or 0)
        ref = session.work_item.ref
        with self._closing_lock:
            if ref in self._closing:
                logger.info(
                    "%s is already closing; this %s close is a no-op", ref, reason
                )
                return True, None
        if grace <= 0 or reason not in ("issue-closed", "pr-merged"):
            return False, None
        if not session.is_live or not session.tmux_target:
            return False, None
        try:
            live = self.tmux.has_live_session(session.tmux_target)
        except Exception as exc:  # noqa: BLE001 — a tmux fault reads as not live
            logger.debug("could not probe %s: %s", session.tmux_target, exc)
            live = False
        if not live:
            return False, None
        context = self._graph_context(session)
        if context is None or not context.terminal or context.status == "complete":
            return False, context
        now = time.monotonic()
        with self._closing_lock:
            self._closing[ref] = _PendingClose(
                session=session,
                routed=routed,
                reason=reason,
                node=context.current_node,
                since=now,
                deadline=now + grace,
            )
        logger.info(
            "%s ended (%s) while its session is at %s; holding the close for up "
            "to %ss so the session can finish (routing.tmux.finishGraceSeconds)",
            ref,
            reason,
            context.current_node,
            grace,
        )
        eventlog.emit(
            "session.closing",
            work_item=ref,
            reason=reason,
            node=context.current_node,
            grace_seconds=grace,
            delivery_id=routed.delivery_id or None,
        )
        self._ensure_sweeper()
        return True, context

    def is_closing(self, ref: str) -> bool:
        """Whether a closure for ``ref`` is being held (issue-405 P2) — what lets
        the poller leave the item alone instead of re-asking every cycle."""
        with self._closing_lock:
            return ref in self._closing

    def _cancel_close(self, ref: str, source: str) -> None:
        """A reopen during the hold: the closure is dropped, the session stays."""
        with self._closing_lock:
            entry = self._closing.pop(ref, None)
        if entry is None:
            return
        logger.info("%s is open again; its held closure is cancelled", ref)
        eventlog.emit("session.closing_cancelled", work_item=ref, source=source)

    def sweep_closing(self, now: Optional[float] = None) -> int:
        """Finish every held closure whose session has claimed completion or whose
        grace has run out; returns how many are still held (issue-405 P2).

        ``now`` is a ``time.monotonic()`` reading, injectable for tests. Public
        so an embedder with a cycle of its own can drive it; the sweeper thread
        drives it otherwise.
        """
        now = time.monotonic() if now is None else now
        with self._closing_lock:
            held = list(self._closing.values())
        for entry in held:
            ref = entry.session.work_item.ref
            context = self._graph_context(entry.session)
            finished = context is not None and context.status == "complete"
            if not finished and now < entry.deadline:
                continue
            with self._closing_lock:
                if self._closing.get(ref) is not entry:
                    continue  # cancelled meanwhile
                del self._closing[ref]
            logger.info(
                "%s: %s; finishing the held close",
                ref,
                "the session claimed completion"
                if finished
                else "the finish grace ran out",
            )
            self._close_ended_session(
                entry.session,
                entry.routed,
                entry.reason,
                context=context,
                waited=now - entry.since,
                finished=finished,
                held_terminal=entry.terminal,
            )
        with self._closing_lock:
            return len(self._closing)

    def _ensure_sweeper(self) -> None:
        with self._closing_lock:
            if self._sweeper is not None and self._sweeper.is_alive():
                return
            self._sweeper_stop.clear()
            self._sweeper = threading.Thread(
                target=self._sweep_loop, name="the-loop-closing-sweeper", daemon=True
            )
            self._sweeper.start()

    def _sweep_loop(self) -> None:
        """The sweeper: ``sweep_closing`` at the interval until nothing is held or
        the dispatcher stops. A fault in one sweep is logged; the deadline still
        ends every entry on a later one."""
        while not self._sweeper_stop.wait(self.close_sweep_interval_seconds):
            try:
                if self.sweep_closing() == 0:
                    return
            except Exception:  # noqa: BLE001 — never let one sweep kill the loop
                logger.exception("sweeping held closures raised")

    def _cleanup_after_close(
        self, work_item: WorkItemRef, routed: RoutedEvent, reason: str
    ) -> None:
        """Clean up on a closure — but only when the closer can be **named**.

        The gap the ticket names: a close action need not carry the identity of
        whoever performed it (GitHub's does; a provider's, a bot's or an
        automation's may not), and the-loop's authorization rule is a *named
        allowlisted actor*. Destroying an operator's uncommitted work on an
        unattributable event is not a trade worth making, so this fails closed
        and the deferral is recorded — the remedy is a named human's
        ``the-loop cleanup``, which works on a closed work item exactly as it
        works on an open one.
        """
        actor = event_actor(routed.event, routed.payload) or ""
        if not actor or not self._actor_authorized(routed, actor):
            logger.info(
                "not cleaning up %s: the %s event names %s, so nothing is "
                "authorized to release its local resources — an authorized user "
                "can still comment %r on it at any time",
                work_item.ref,
                reason,
                f"an unauthorized actor ({actor})" if actor else "no actor",
                self.config.control.keyword(CLEANUP),
            )
            eventlog.emit(
                "cleanup.deferred",
                work_item=work_item.ref,
                reason="unauthorized-actor" if actor else "no-actor",
                actor=actor or None,
                closed_as=reason,
                delivery_id=routed.delivery_id or None,
            )
            return
        # issue-393 B11: this is the AUTOMATIC cleanup a closure triggers, not the
        # operator's explicit `the-loop cleanup`. Honour keepSessionOnClose for the
        # tmux pane so the closure does not kill the session the graph-complete path
        # just retained (the transcript is most wanted right when the work ends).
        self.cleanup_work_item(
            work_item,
            reason=reason,
            actor=actor,
            source="close-event",
            keep_tmux=True,
        )

    def _end_endpoint(self, session: Session) -> bool:
        """End ONE conversation for good: the harness first, then its tmux session.

        Unconditional, unlike :meth:`_close_tmux` — see
        :meth:`cleanup_work_item`. The harness is asked to exit before the
        session is killed so it gets its grace period rather than losing its
        pane from under it; a harness that will not go is not a reason to keep
        the tmux session, so the kill runs either way.

        Returns whether tmux had a session to end, which is what the report's
        ``tmux`` piece means.
        """
        if not session.tmux_target:
            return False
        self._terminate_harness(session)
        result = self.tmux.kill(session, timeout=self.config.dispatch_timeout_seconds)
        if not result.ok:  # already gone — best-effort, as every kill here is
            logger.info(
                "tmux session %s was already gone: %s",
                session.tmux_target,
                result.error,
            )
            return False
        logger.info(
            "killed tmux session %s (%s)", session.tmux_target, session.work_item.ref
        )
        return True

    def _retain_endpoint(self, session: Session) -> bool:
        """End the harness in ``session`` but KEEP its tmux pane (issue-393 B11).

        The retaining counterpart to :meth:`_end_endpoint`, used by the automatic
        cleanup a closure triggers when ``keepSessionOnClose`` is set. The harness
        is ended (with the grace `_close_tmux` gives it, and only when
        ``kill_harness_on_close`` is set) so the pane is a readable record rather
        than a live agent, and the session is recorded as retained — exactly what
        `_close_tmux` did moments earlier, so the two paths agree instead of the
        second undoing the first. Returns ``False``: no tmux session was removed,
        so the cleanup outcome does not claim one was.
        """
        if not session.tmux_target:
            return False
        if self.config.tmux.kill_harness_on_close:
            self._terminate_harness(session)
        logger.info(
            "keeping tmux session %s on cleanup after closing %s "
            "(routing.tmux.keepSessionOnClose) — attach: tmux attach -r -t %s",
            session.tmux_target,
            session.work_item.ref,
            session.tmux_target,
        )
        eventlog.emit(
            "session.retained",
            work_item=session.work_item.ref,
            tmux_target=session.tmux_target,
        )
        return False

    def _remove_checkout(self, work_item: WorkItemRef) -> bool:
        """Remove a work item's workspace checkout, from its ref alone.

        Keyed by the work item rather than by a session record, so a checkout
        left behind by a crash — or by a record an older version already deleted
        — is still reclaimable (issue-186 R4.2). Derives no new paths: the
        repository comes from the ref, and the layout from the same
        :class:`the_loop.workspace.Workspace` methods the spawn path uses.

        Ignores ``keepCheckoutOnClose`` on purpose (:meth:`cleanup_work_item`).
        """
        if self.workspace is None:
            return False
        target = self._repo_target(_repo_payload(work_item, self.cli_config))
        if target is None:
            return False
        try:
            removed = self.workspace.cleanup(
                target,
                work_item.slug,
                timeout=self.config.dispatch_timeout_seconds,
            )
        except WorkspaceError as exc:  # advisory, as every workspace teardown is
            logger.warning("workspace cleanup for %s failed: %s", work_item.ref, exc)
            return False
        if removed:
            logger.info(
                "removed the workspace checkout for %s — uncommitted work in it "
                "is gone",
                work_item.ref,
            )
            eventlog.emit(
                "workspace.cleaned",
                work_item=work_item.ref,
                strategy=self.workspace.strategy,
            )
        return bool(removed)

    def _close_tmux(self, session: Session) -> None:
        """Retain (default) or kill a tmux session whose work item is closing.

        Retaining is the point of issue-86: the transcript of what the agent
        did is most wanted exactly when the PR merges. What issue-94 adds is
        that a retained session is a *record*, not a live agent — the harness
        process inside it is ended, so the pane keeps its scrollback and can no
        longer be typed into. The registry entry is closed either way; only the
        tmux session's fate differs.
        """
        if self.config.tmux.keep_session_on_close:
            if self.config.tmux.kill_harness_on_close:
                self._terminate_harness(session)
            logger.info(
                "keeping tmux session %s after closing %s — attach: "
                "tmux attach -r -t %s (set routing.tmux.keepSessionOnClose: false "
                "to kill it instead)",
                session.tmux_target,
                session.work_item.ref,
                session.tmux_target,
            )
            eventlog.emit(
                "session.retained",
                work_item=session.work_item.ref,
                tmux_target=session.tmux_target,
            )
            return
        result = self.tmux.kill(session, timeout=self.config.dispatch_timeout_seconds)
        if not result.ok:  # already gone — best-effort (R7.3)
            logger.info(
                "tmux session %s already gone: %s",
                session.tmux_target,
                result.error,
            )

    def _terminate_harness(self, session: Session) -> None:
        """End the harness conversation in a retained tmux session (issue-94).

        Best-effort by contract: whatever happens here, the work item's session
        is still closed — a failure is logged, never raised.
        """
        result = self.tmux.terminate_harness(
            session,
            grace=self.config.tmux.harness_kill_grace_seconds,
            timeout=self.config.dispatch_timeout_seconds,
        )
        if result.session_missing:
            logger.info(
                "tmux session %s already gone; nothing to terminate",
                session.tmux_target,
            )
            return
        if not result.ok:
            logger.warning(
                "could not end the harness in %s: %s",
                session.tmux_target,
                result.error,
            )
        eventlog.emit(
            "session.harness_terminated",
            level="info" if result.ok else "warning",
            work_item=session.work_item.ref,
            harness=session.harness,
            tmux_target=session.tmux_target,
            ok=result.ok,
            error=result.error or None,
        )

    def _on_unmatched(
        self,
        routed: RoutedEvent,
        control_command: str = "",
        target: Optional[WorkItemRef] = None,
    ) -> None:
        """``target`` is an explicit spawn subject where the caller resolved one
        the default would not — today only ``review``'s PR-first binding
        (issue-279); everything else takes :meth:`_target_work_item`."""
        refs = ", ".join(item.ref for item in routed.work_items)
        work_item = target or self._target_work_item(routed)
        refusal = self._spawn_refusal(
            routed, control_command=control_command, target=work_item
        )
        if refusal:
            if control_command:
                # An explicit request that cannot be honoured is worth saying out
                # loud — the operator asked and deserves to know why not. (A
                # start is normally refused earlier, in _apply_control, so that
                # nothing is recorded for it; this is the belt-and-braces path.)
                self._reject_control(
                    control_command,
                    routed,
                    event_actor(routed.event, routed.payload) or "",
                    refusal,
                )
            else:
                if refusal == "awaiting-start":
                    logger.info(
                        "no session for %s and no start requested; dropping %s "
                        "(comment %r on the work item, or run `the-loop sessions "
                        "start`, to begin)",
                        refs,
                        routed.event,
                        self.config.control.keyword(START),
                    )
                else:
                    logger.info(
                        "no active session for %s; dropping %s", refs, routed.event
                    )
                eventlog.emit(
                    "dispatch.dropped",
                    reason=refusal,
                    work_items=[item.ref for item in routed.work_items],
                    gh_event=routed.event,
                    delivery_id=routed.delivery_id or None,
                )
            # Only a *policy* drop releases the delivery id for a retry (the
            # pre-issue-106 behaviour). "Awaiting a start" is a deliberate
            # refusal, not a transient failure: releasing it would have GitHub
            # redeliver — and the poller re-forward, every cycle until its retry
            # budget is spent and it logs a terminal failure — every comment on
            # every labelled work item nobody has started yet.
            if routed.delivery_id and refusal == "spawn-policy" and not control_command:
                self._release_delivery(routed.delivery_id)
            elif not control_command and refusal in SETTLED_SUPPRESSED:
                # ...and a kept id now SAYS it was kept on purpose (issue-270),
                # so the poll path resolves the comment instead of counting an
                # attempt against it forever. Membership-gated: a refusal that
                # wants a retry has to stay out of this set.
                self._settle(routed, refusal)
            return
        if work_item is None:  # unreachable: handle() drops an event with no items
            return
        if control_command:
            reason = "start requested"
        else:
            reason = (
                "labeled" if self.config.spawn_on_unmatched == "labeled" else "policy"
            )
        logger.info("no active session for %s; spawning (%s)", work_item.ref, reason)
        self._enqueue(work_item.ref, routed, spawn=True)

    def _enqueue(self, key: str, routed: RoutedEvent, spawn: bool = False) -> None:
        with self._lock:
            if key not in self._queues:
                self._queues[key] = queue.Queue()
                worker = threading.Thread(
                    target=self._worker,
                    args=(key,),
                    daemon=True,
                    name=f"dispatch-{key}",
                )
                self._workers[key] = worker
                worker.start()
            self._queues[key].put((routed, spawn))
        eventlog.emit(
            "dispatch.queued",
            work_item=key,
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
            spawn=spawn,
        )

    # -- dispatch ----------------------------------------------------------------

    def _worker(self, key: str) -> None:
        q = self._queues[key]
        while True:
            item = q.get()
            if item is None:  # stop sentinel
                return
            routed, spawn = item
            # The ownership guard (issue-566), before the acknowledging reaction:
            # the item's lock is held from this check until the delivery, start
            # or respawn it allowed is done, so `checkpoint save` waits for an
            # admitted event and admits none after it. Taken before the dispatch
            # slot, so an item being saved does not hold a slot while it waits.
            try:
                self._if_owned(
                    WorkItemRef.parse(key),
                    routed,
                    lambda: self._work(key, routed, spawn),
                    for_event=True,
                )
            except Exception:  # noqa: BLE001 — a worker never dies on one event
                logger.exception("the worker for %s failed on an event", key)

    def _work(self, key: str, routed: RoutedEvent, spawn: bool) -> None:
        """Dispatch one event the ownership guard admitted, and react to it."""
        with self._semaphore:
            # Acknowledge on the triggering entity (issue-84): 👀 when the
            # event is picked up, then 🎉/😕 from the dispatch outcome.
            # Best-effort decoration — never affects the dispatch itself.
            self.reactor.react(routed, STATE_STARTED)
            try:
                ok = self._dispatch_one(key, routed, spawn)
            except Exception as exc:
                logger.exception("dispatch failed for %s", key)
                eventlog.emit(
                    "dispatch.error",
                    level="error",
                    work_item=key,
                    gh_event=routed.event,
                    delivery_id=routed.delivery_id or None,
                    error=str(exc),
                    will_retry=bool(routed.delivery_id),
                )
                if routed.delivery_id:
                    self._release_delivery(routed.delivery_id)
                self.reactor.react(routed, STATE_ERROR)
            else:
                self.reactor.react(routed, STATE_COMPLETED if ok else STATE_ERROR)
        # What the dispatch may have changed in what this instance holds — a
        # first session, a pull request's session, a branch — goes into the
        # ownership comment (R4.1, R4.5). No provider read when nothing changed.
        self.ownership.after_act(key)

    def _ring_quiz_gate(self, routed: RoutedEvent) -> None:
        """Re-evaluate a waiting quiz gate after its box was ticked (issue-488).

        Delivery-only by construction: no prompt is rendered, nothing is pasted
        into a session, nothing spawns. The gate's own hook (`quiz-attested`)
        finds the-loop's comment on the thread and asks GitHub who ticked it —
        the event says only "look", so a forged one can make the gate look and
        nothing more. When the gate passes, the next node's entry delivers the
        assignment as for any other transition.
        """
        node = str((routed.payload.get("attestation") or {}).get("node") or "")
        for item in routed.work_items:
            session = self.registry.find_by_work_item(item.ref)
            if session is None:
                continue
            ctx = self.graphlink.context(session.work_item, session.cwd)
            if ctx is not None and node and ctx.current_node != node:
                # A box from a gate already walked (it stays ticked forever):
                # nothing to ring, and the id is kept so it is not re-read.
                continue
            if session.is_paused or ctx is None or not ctx.at_human_gate:
                # Not yet ringable — paused, unreadable, or the gate not yet
                # entered. Release the id so a later cycle rings again; quietly,
                # since this repeats each cycle until the gate is reachable.
                self._release(routed)
                return
            report = self.graphlink.on_event(session.work_item, session.cwd, routed)
            if report is None or any(
                UNVERIFIED in str(m) for m in getattr(report, "messages", [])
            ):
                # A fault, or GitHub would not say who ticked: transient, so
                # release the id and let the next cycle ring again. A refused
                # tick KEEPS its id — a re-tick is a new version, and a new id.
                self._release(routed)
            eventlog.emit(
                "dispatch.quiz_gate",
                work_item=session.work_item.ref,
                outcome=str(getattr(report, "outcome", "") or ""),
                delivery_id=routed.delivery_id or None,
            )
            return
        eventlog.emit(
            "dispatch.dropped",
            reason="no-gate",
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
        )

    # -- the quiz banner (issue-557) ---------------------------------------------

    def _quiz_integration(self) -> Any:
        if self._quiz_integration_factory is not None:
            return self._quiz_integration_factory()
        from ..graph.integrations.github import GitHubProvider

        return GitHubProvider(config=self.config.control.github)

    def _quiz_owner(self, pull_request: WorkItemRef) -> Optional[Session]:
        """The live work item ``pull_request`` DELIVERS, or ``None``.

        A pull request recorded against a work item (`the-loop pr create`,
        `sessions link-pr`) — never one inferred from a branch name or a closing
        keyword, and never a pull request that is its own work item (a review
        loop's): that one delivers nothing.
        """
        record = self.registry.record_owning(pull_request)
        if record is None or record.work_item.ref == pull_request.ref:
            return None
        return record

    def refresh_quiz_banner(self, pull_request: Union[str, WorkItemRef]) -> None:
        """Rebuild one pull request's quiz banner, if it has one. Never raises.

        What both ingresses ring when a pull request's reviewers change. A pull
        request that delivers no live work item, or on which no code quiz was
        posted, is left alone — the writer reads the record before it reads
        GitHub, so this costs nothing for every other pull request.
        """
        try:
            ref = (
                pull_request
                if isinstance(pull_request, WorkItemRef)
                else WorkItemRef.parse(str(pull_request))
            )
            owner = self._quiz_owner(ref)
            if owner is None or not self.quiz_store.get(owner.work_item, ref.ref).round:
                return
            quizbanner.refresh(
                self._quiz_integration(),
                self.quiz_store,
                owner.work_item.ref,
                ref.ref,
                keyword=self.config.control.open_keyword(QUIZ_TAKEN),
            )
        except Exception:  # noqa: BLE001 — a table refresh never costs an event
            logger.warning("could not refresh the quiz banner", exc_info=True)

    def _record_quiz_taken(self, routed: RoutedEvent) -> None:
        """Record one `quiz-taken` reply and refresh that pull request's table.

        Everything this method may do is listed here, because it is the one
        place a comment from someone who is NOT an authorized user causes the
        daemon to act: read one comment back, add one login to one record, emit
        one event, react to the comment, rewrite one marked block. It does not
        read the graph, call the runtime, find a harness, render a prompt or
        deliver anything to a session.

        Fail closed at every step — an unnamed author, a login that is not one,
        a comment GitHub does not confirm, a pull request that delivers nothing
        or has no code quiz: nothing is recorded and nothing is written.
        """
        reply = routed.payload.get("reply") or {}
        try:
            thread = WorkItemRef.parse(str(reply.get("thread") or ""))
        except ValueError:
            self._settle(routed, SETTLED_CONTROL_REJECTED, acknowledge=False)
            return

        def refuse(reason: str, acknowledge: bool = True) -> None:
            eventlog.emit(
                "graph.quiz_taken_refused",
                level="warning",
                pull_request=thread.ref,
                reason=reason,
                delivery_id=routed.delivery_id or None,
            )
            self._settle(routed, SETTLED_CONTROL_REJECTED, acknowledge=acknowledge)

        owner = self._quiz_owner(thread) if reply.get("pullRequest") else None
        if owner is None:
            # Not a pull request delivering a live work item. Silent unless the
            # thread is itself a work item this instance runs (the keyword was
            # typed on the ticket): then the person is told it did nothing.
            tracked = self.registry.find_by_work_item(thread) is not None
            if tracked:
                refuse("no-quiz")
            else:
                self._settle(routed, SETTLED_CONTROL_REJECTED, acknowledge=False)
            return
        work_item = owner.work_item.ref
        if not self.quiz_store.get(work_item, thread.ref).round:
            refuse("no-quiz")
            return
        login = valid_login(reply.get("login"))
        if not str(reply.get("login") or "").strip():
            refuse("unnamed-author", acknowledge=False)
            return
        if not login:
            refuse("bad-login", acknowledge=False)
            return
        integration = None
        if reply.get("source") == SOURCE_WEBHOOK:
            # A webhook says who wrote the comment; GitHub is asked. The comment
            # must exist on THIS thread, be by that login, still be the keyword
            # and not be the-loop's own.
            try:
                integration = self._quiz_integration()
                found = integration.call(
                    "get-comment",
                    ref=thread.ref,
                    id=(routed.payload.get("comment") or {}).get("id"),
                )
            except Exception:  # noqa: BLE001 — could not ask: record nothing
                logger.warning("could not confirm a quiz-taken reply on %s", thread.ref)
                eventlog.emit(
                    "graph.quiz_taken_refused",
                    level="warning",
                    pull_request=thread.ref,
                    reason="not-confirmed",
                    delivery_id=routed.delivery_id or None,
                )
                # Transient: release the id so a redelivery or the poller retries.
                self._release(routed)
                return
            body = str(found.get("body") or "")
            confirmed = (
                str(found.get("author") or "").lower() == login.lower()
                and str(found.get("number") or "") == str(thread.number)
                and not is_self_authored(body)
                and open_command(body, self.config.control) == QUIZ_TAKEN
            )
            if not confirmed:
                refuse("not-confirmed", acknowledge=False)
                return
        try:
            added = self.quiz_store.add(work_item, thread.ref, login)
        except ValueError:
            refuse("no-quiz")
            return
        if added:
            eventlog.emit(
                "graph.quiz_taken",
                work_item=work_item,
                pull_request=thread.ref,
                node="code-quiz",
                login=login,
                role="reviewer",
                delivery_id=routed.delivery_id or None,
            )
        # Record first, decorate second: the reaction and the table follow the
        # durable record, and neither can undo it.
        self._settle(routed, SETTLED_CONTROL_EXECUTED)
        if added:
            try:
                quizbanner.refresh(
                    integration or self._quiz_integration(),
                    self.quiz_store,
                    work_item,
                    thread.ref,
                    keyword=self.config.control.open_keyword(QUIZ_TAKEN),
                )
            except Exception:  # noqa: BLE001 — refresh() does not raise; belt and braces
                logger.warning("could not refresh the quiz banner", exc_info=True)

    def _release(self, routed: RoutedEvent) -> None:
        if routed.delivery_id:
            self.deduper.discard(routed.delivery_id)

    def _dispatch_one(self, key: str, routed: RoutedEvent, spawn: bool) -> bool:
        """Deliver/spawn for one dequeued event; True on success (issue-84).

        Behind the ownership guard (issue-566), like every method below that
        starts, respawns or types into a session: the worker was admitted for
        the item before it reacted, so the check here reads nothing — it is
        what keeps a caller that is not the worker from skipping the guard. A
        refusal is recorded as a dropped event and is not a failed dispatch.
        """
        return self._if_owned(
            WorkItemRef.parse(key),
            routed,
            lambda: self._dispatch_owned(key, routed, spawn),
            refused=True,
        )

    def _dispatch_owned(self, key: str, routed: RoutedEvent, spawn: bool) -> bool:
        """:meth:`_dispatch_one`, once the ownership guard allowed it."""
        session = self.registry.find_by_work_item(key)
        if session is None:
            if spawn:
                return self._spawn_for(WorkItemRef.parse(key), routed)
            logger.info("session %s vanished before dispatch; dropping", key)
            eventlog.emit(
                "dispatch.dropped",
                reason="session-vanished",
                work_item=key,
                gh_event=routed.event,
                delivery_id=routed.delivery_id or None,
            )
            return False
        if session.is_paused:
            # Paused between enqueue and dequeue (issue-106). Not an error — the
            # suppression is deliberate — so this reports success having done
            # nothing, rather than painting the event as a failed dispatch.
            logger.info(
                "session %s was paused before this event was dispatched; skipping",
                key,
            )
            eventlog.emit(
                "dispatch.dropped",
                reason="session-paused",
                work_item=key,
                gh_event=routed.event,
                delivery_id=routed.delivery_id or None,
            )
            # The asynchronous half of the same suppression: by now the poll path
            # has recorded an attempt for this delivery, and this is what the
            # next cycle reads instead of "still in flight" (issue-270). Not
            # acknowledged here (issue-371): this is the one settle that happens
            # INSIDE the delivered branch, whose worker has already reacted on
            # this entity and will react again from the value returned below.
            self._settle(routed, "session-paused", acknowledge=False)
            return True

        # Which conversation receives it (issue-172). The record is the work
        # item; the endpoint is the PR's own session when there is one and
        # `sessionPerPr` is on. Everything below operates on the endpoint —
        # `Session` is one type for both roles precisely so it can. Decided
        # BEFORE the graph consult, because the loops split here too: a work
        # item's events walk the OUTER loop, a PR's events walk ITS inner
        # pdlc-pr-loop, and the outer loop hears about inner ones only through
        # the checked-in state `await-inner-loops` reads.
        endpoint = self._endpoint_for(session, routed)
        inner = endpoint is not session
        adapter = self.adapters.get(endpoint.harness)
        if adapter is not None:
            native_id = adapter.resolve_session_id(
                endpoint.cwd, endpoint.harness_session_id
            )
            if native_id and native_id != endpoint.harness_session_id:
                endpoint.harness_session_id = native_id
                self.registry.save_endpoint(session.work_item, endpoint)
                eventlog.emit(
                    "session.identity_bound",
                    work_item=endpoint.work_item.ref,
                    harness=endpoint.harness,
                    harness_session_id=native_id,
                )

        # Work-item state is resolved BEFORE anything is rendered or delivered
        # (issue-148, R3.1) — and an item parked at a human gate has its gate
        # classify the event FIRST (D4), so approval and reaction cannot race.
        # Both reads/advances are best-effort: a graph fault delivers with the
        # context unknown, never not at all.
        if inner:
            ctx = self.graphlink.pr_context(
                session.work_item, endpoint.work_item, session.cwd
            )
        else:
            ctx = self.graphlink.context(session.work_item, session.cwd)
        # A person's comment or review is INPUT (issue-344, `input_received`): the
        # operator's hooks read it before the gate does and before it is rendered —
        # they may reword what the session is shown, or refuse it outright.
        received = self._input_received(
            session, endpoint, routed, str(getattr(ctx, "loop", "") or "")
        )
        if received is None:
            return True
        routed = received
        gate_report = None
        if ctx is not None and ctx.at_human_gate:
            before = str(getattr(ctx, "current_node", "") or "")
            gate_report = (
                self.graphlink.on_pr_event(
                    session.work_item, endpoint.work_item, session.cwd, routed
                )
                if inner
                else self.graphlink.on_event(session.work_item, session.cwd, routed)
            )
            refreshed = (
                self.graphlink.pr_context(
                    session.work_item, endpoint.work_item, session.cwd
                )
                if inner
                else self.graphlink.context(session.work_item, session.cwd)
            )
            ctx = refreshed or ctx
            if inner:
                self._after_inner_advance(session, endpoint, before, gate_report, ctx)
        prompt = self._render_prompt(
            routed,
            endpoint.work_item,
            self._event_template,
            graph_context=render_graph_context(
                ctx,
                spec_id_for(session.work_item) or session.work_item.ref,
                verdict=(gate_report.outcome if gate_report else ""),
                # An inner-loop prompt must address the loop the session is
                # walking: its claim command carries --pr <n> (issue-172), plus
                # --pr-repo when the pull request is in a contributing
                # repository rather than the ticket's own (issue-183).
                pr_number=endpoint.work_item.number if inner else None,
                pr_repo=(
                    _pr_repo(session.work_item, endpoint.work_item, self.cli_config)
                    if inner
                    else ""
                ),
            ),
        )
        if endpoint is not session and not endpoint.tmux_target:
            # A PR that has been recorded but never worked: its first event is
            # what spawns its session, exactly as a work item's first event is.
            return self._spawn_endpoint(session, endpoint, routed, prompt)
        if routed.delivery_id and routed.delivery_id in endpoint.recent_deliveries:
            logger.info(
                "delivery %s already processed by %s; skipping",
                routed.delivery_id,
                endpoint.work_item.ref,
            )
            return True
        if self._choice_drifted(endpoint):
            # The session is running on something other than what this work item
            # now resolves to (issue-358, R4.3) — a choice changed after the gate,
            # a declaration withdrawn, a verdict turned `refused`. Deliver by
            # RESPAWNING onto the right arguments rather than pasting into the
            # wrong ones; the respawn resumes the conversation, so nothing the
            # session knew is lost.
            #
            # With R8 in place no ordinary path reaches this: the first spawn
            # already carries the frozen choice. It stays because the cases it
            # covers are real and would otherwise be silent.
            respawned = self._respawn_tmux(
                endpoint,
                routed,
                prompt,
                advance_after=gate_report is None,
                owner=session.work_item,
            )
            if respawned:
                self._record_answer(
                    session, endpoint, routed, self._person_behind(routed)
                )
            return respawned
        result = self.tmux.deliver(
            endpoint, prompt, timeout=self.config.dispatch_timeout_seconds
        )
        if not result.ok and result.session_missing:
            # The tmux session crashed/was killed — or the record predates
            # tmux-only dispatch and never had one (issue-156). Either way a
            # *terminal* fault for that session: respawn a fresh one and
            # deliver this event into it, instead of releasing for a
            # redelivery that would hit the same missing session forever
            # (issue-80).
            respawned = self._respawn_tmux(
                endpoint,
                routed,
                prompt,
                advance_after=gate_report is None,
                owner=session.work_item,
            )
            if respawned:
                self._record_answer(
                    session, endpoint, routed, self._person_behind(routed)
                )
            return respawned
        ok, error, verb = result.ok, result.error, "delivered into tmux session"

        if ok:
            logger.info("%s %s for %s", verb, session.harness, key)
            person = self._person_behind(routed)
            eventlog.emit(
                "dispatch.succeeded",
                work_item=key,
                # Only for an authorized person's comment or review:
                # the one delivery that starts a new nudge budget.
                actor=person or None,
                # Which conversation actually got it, when that is not the work
                # item's own (issue-172).
                endpoint=(endpoint.work_item.ref if endpoint is not session else None),
                harness=session.harness,
                via="tmux",
                gh_event=routed.event,
                delivery_id=routed.delivery_id or None,
            )
            self._record_answer(session, endpoint, routed, person)
            self.registry.touch(
                key,
                delivery_id=routed.delivery_id or None,
                endpoint_ref=endpoint.work_item,
            )
            # The session has the event; now let the graph see it too
            # (issue-113) — unless a human gate already consumed it first
            # (issue-148, D4), in which case advancing again would feed the
            # same comments to the next node's chain. An endpoint's event
            # advances ITS loop, never the work item's (issue-172).
            if gate_report is None:
                if inner:
                    before = str(getattr(ctx, "current_node", "") or "")
                    report = self.graphlink.on_pr_event(
                        session.work_item, endpoint.work_item, session.cwd, routed
                    )
                    if report is not None:
                        after = self.graphlink.pr_context(
                            session.work_item, endpoint.work_item, session.cwd
                        )
                        self._after_inner_advance(
                            session, endpoint, before, report, after
                        )
                else:
                    self.graphlink.on_event(session.work_item, session.cwd, routed)
            return True
        logger.error("%s of %s for %s failed: %s", verb, session.harness, key, error)
        eventlog.emit(
            "dispatch.failed",
            level="error",
            work_item=key,
            harness=session.harness,
            via="tmux",
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
            error=error,
            will_retry=bool(routed.delivery_id),
        )
        if routed.delivery_id:
            self._release_delivery(routed.delivery_id)
        return False

    def _person_behind(self, routed: RoutedEvent) -> str:
        """The authorized user whose words ``routed`` carries; ``""`` otherwise.

        A comment or a review only: a CI status, a label and an open/close
        action carry no text of a person's. The-loop's own marked comment and an
        unauthorized author never reach the dispatcher (the router drops both).
        The allow-list is asked again here because a work-item collaborator is
        let through as input and nothing more: an answer that cancels a
        default is an authorized user's.
        """
        if event_body(routed.event, routed.payload) is None:
            return ""
        actor = event_actor(routed.event, routed.payload) or ""
        if not actor or not self._actor_authorized(routed, actor):
            return ""
        return actor

    def _record_answer(
        self, session: Session, endpoint: Session, routed: RoutedEvent, person: str
    ) -> None:
        """Write `session.ask_answered` for every open ask ``person``'s delivered
        event answers.

        An ask is logged under the ref the session named when it asked — the
        work item or one of its pull requests — while the event is delivered to
        whichever conversation routing picked. So the open asks of all three are
        closed: the session's own work item, the conversation that received the
        event, and the issue or pull request the person wrote on. A person spoke
        on this work item, and a default taken over their words is the worse
        mistake.

        Called only after a delivery succeeded. Whether an ask is open is the
        derivation's answer, read from the log this process writes; the log is
        read once, and only for a person's event, never for a CI event or a
        label.
        """
        if not person:
            return
        from ..core import sessionstate  # core imports this module

        refs = [session.work_item.ref, endpoint.work_item.ref]
        refs += [item.ref for item in routed.work_items if _item_kind(item, routed)]
        try:
            path = eventlog.current_path()
            if path is None:
                return
            grouped = sessionstate.load(path)
            now = datetime.now(timezone.utc)
            states = [
                sessionstate.derive(
                    grouped.get(ref, []),
                    now=now,
                    watchdog=self.config.watchdog,
                    asks=self.config.asks,
                    work_item=ref,
                )
                for ref in dict.fromkeys(refs)
            ]
        except Exception as exc:  # noqa: BLE001 — the answer is already delivered
            logger.warning(
                "cannot read the open asks of %s: %s", session.work_item.ref, exc
            )
            return
        for state in states:
            if state.open_ask is None:
                continue
            eventlog.emit(
                "session.ask_answered",
                work_item=state.work_item,
                ask_id=state.open_ask.ask_id,
                actor=person,
            )

    # -- the handoff pick-up (issue-517) -----------------------------------------

    def _refuse_mirror(self, work_item: WorkItemRef, routed: RoutedEvent) -> bool:
        """Refuse to arm a Jira item labelled :data:`MIRROR_LABEL` (abuse case 7).

        The label is read off the event's own payload — the Jira poller carries
        the ticket's labels on every event it builds — so no API call is made.
        A refusal is a decision, not a failed delivery: settled, never retried.
        """
        if work_item.provider != "jira":
            return False
        if not event_carries_labels(routed.payload or {}, [MIRROR_LABEL]):
            return False
        logger.info(
            "not arming %s: it is a Jira copy (%s) — its GitHub issue runs the loop",
            work_item.ref,
            MIRROR_LABEL,
        )
        eventlog.emit(
            "arm.refused",
            work_item=work_item.ref,
            reason="mirror",
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
        )
        self._settle(routed, SETTLED_MIRROR, acknowledge=False)
        return True

    def _existing_checkout(
        self, work_item: WorkItemRef, routed: RoutedEvent
    ) -> Optional[str]:
        """The checkout this work item already has, without making one.

        ``spawnWorkdir`` when no workspace is configured (it always exists); the
        work item's worktree or clone when one is on disk; ``None`` when there
        is none yet — a fresh item — or the workspace cannot say.
        """
        if self.workspace is None:
            return self.config.spawn_workdir
        target = self._repo_target(routed.payload)
        if target is None:
            return self.config.spawn_workdir
        try:
            if self.workspace.strategy == "clone":
                path = self.workspace.clone_dir(target, work_item.slug)
            else:
                path = self.workspace.worktree_dir(target, work_item.slug)
        except Exception:  # noqa: BLE001 — an embedder's workspace, an odd slug
            return None
        return str(path) if (Path(path) / ".git").exists() else None

    def _on_the_graph(self, work_item: WorkItemRef, cwd: str) -> bool:
        """Whether the work item's walk has begun in ``cwd`` — a pure read."""
        ctx = self.graphlink.context(work_item, cwd)
        return ctx is not None and bool(ctx.current_node) and ctx.status != "pending"

    def _list_issue_comments(self, work_item: WorkItemRef) -> Sequence["CommentLike"]:
        if self.comment_lister is not None:
            return self.comment_lister(work_item)
        client = resolve_client(
            self.config.control.github, None, self.config.dispatch_timeout_seconds
        )
        return client.list_issue_comments(
            work_item.owner, work_item.repo, work_item.number, host=work_item.host
        )

    def _find_handoff(
        self, work_item: WorkItemRef, routed: RoutedEvent
    ) -> Optional["HandoffRecord"]:
        """The handoff record on a GitHub issue that is not yet on the graph.

        Read only when it can matter: a GitHub **issue** (a pull request's
        checkout is its own branch), a graph that is driven, and no walk begun.
        That last check costs no API call when the item already has a checkout
        — the state lives there — so an item parked at phase-selection, which
        passes through here on every event, is never listed again. A fresh item
        has no checkout, so its comments are listed once.

        Admitted only from an authorized author, by
        :func:`~the_loop.core.handoff.find_record` (abuse case 1). The-loop's
        own records qualify because on GitHub it posts as the operator; the
        self-marker alone is never evidence, since anyone can paste it.
        Any failure to read is "no handoff" (fail closed), with a warning.
        """
        from ..core.handoff import find_record, is_valid_branch

        if work_item.provider != "github" or _pr_head_ref(routed) is not None:
            return None
        if _item_kind(work_item, routed) == "pull-request":
            return None
        config = getattr(self.graphlink, "config", None)
        if config is not None and not getattr(config, "enabled", True):
            return None
        existing = self._existing_checkout(work_item, routed)
        if existing is not None and self._on_the_graph(work_item, existing):
            return None
        try:
            comments = list(self._list_issue_comments(work_item))
        except Exception as exc:  # noqa: BLE001 — unreadable is "no handoff"
            logger.warning(
                "could not read %s's comments for a handoff record; arming it "
                "without one: %s",
                work_item.ref,
                exc,
            )
            eventlog.emit(
                "handoff.unreadable",
                level="warning",
                work_item=work_item.ref,
                error=str(exc),
            )
            return None
        authorized = list(
            getattr(self.graphlink, "gate_authorized", None)
            or self.config.authorized_users
        )
        record, reasons = find_record(
            comments,
            is_authorized=lambda login: is_authorized(login, authorized),
        )
        if record is not None and record.branch and not is_valid_branch(record.branch):
            reasons.append(f"{record.comment_url}: branch is not a the-loop/ branch")
            record = None
        if reasons:
            eventlog.emit(
                "handoff.ignored", work_item=work_item.ref, reasons=list(reasons)
            )
        return record

    def _confirm_handoff(
        self, work_item: WorkItemRef, cwd: str, handoff: Optional["HandoffRecord"]
    ) -> Optional["HandoffRecord"]:
        """Drop the record when the prepared checkout shows the walk has begun
        (a spec branch that already carries state), and say which way it went.

        ``Runtime.start`` would ignore it anyway — its guard is the real
        protection (abuse cases 3 and 6) — but the event must not claim a
        handoff was honoured when it was not.
        """
        if handoff is None:
            return None
        if self._on_the_graph(work_item, cwd):
            eventlog.emit(
                "handoff.ignored",
                work_item=work_item.ref,
                reasons=[f"{handoff.comment_url}: item already on the graph"],
            )
            return None
        eventlog.emit(
            "handoff.honoured",
            work_item=work_item.ref,
            stage=handoff.stage,
            enter=handoff.enter,
            author=handoff.author,
            carried_by=handoff.carried_by,
            branch=handoff.branch or None,
            record=handoff.comment_url,
        )
        return handoff

    def _open_conversations(self, work_item: WorkItemRef) -> None:
        """Ask every configured channel to open ``work_item``'s conversation now
        (issue-317 R1.1). Best-effort twice over: the opener never raises by
        its own contract, and a bug in it is contained here — the spawn outcome
        never depends on a channel. Handed the router's ref and nothing else:
        no payload text can reach a root."""
        if self.opener is None:
            return
        try:
            self.opener(work_item.ref)
        except Exception:  # noqa: BLE001 — a channel bug never blocks a spawn
            logger.exception("opening the conversations for %s raised", work_item.ref)

    def _spawn_for(self, work_item: WorkItemRef, routed: RoutedEvent) -> bool:
        """Start the work item's first session — behind the ownership guard
        (issue-566, R7.3): no session, no conversation and no checkout for an
        item another instance owns or this one saved. The ownership comment of
        a first start is created once the session is registered (R4.1)."""
        return self._if_owned(
            work_item,
            routed,
            lambda: self._spawn_owned(work_item, routed),
            refused=True,
        )

    def _spawn_owned(self, work_item: WorkItemRef, routed: RoutedEvent) -> bool:
        default = self._default_harness()
        if default not in self.adapters:
            logger.error(
                "no adapter for defaultHarness %r; cannot spawn",
                default,
            )
            eventlog.emit(
                "session.spawn_failed",
                level="error",
                work_item=work_item.ref,
                harness=default,
                error="no adapter for defaultHarness",
                will_retry=False,
            )
            return False
        # A Jira COPY of a GitHub issue never runs the loop (issue-517, abuse
        # case 7): the handoff labels it, and no comment or label on it arms it.
        if self._refuse_mirror(work_item, routed):
            return True
        # The operator's lifecycle hooks are asked FIRST (issue-344): a start is
        # accepted, and before a conversation opens or a checkout is made, a
        # `work_item_start` hook may refuse it. Once per arming — the durable
        # mark on the portable record is what keeps a spawn deferred at
        # `phase-selection` from asking twice when it comes back through here.
        if not self._start_permitted(work_item, routed):
            return True
        # The start is accepted — every refusal lies behind us, the adapter
        # exists — so the work item's conversations open NOW (issue-317), before
        # the checkout that can take a minute and before the harness boots. A
        # spawn that fails below leaves a thread with no replies; the retry
        # reuses it.
        self._open_conversations(work_item)
        # A handoff record on a GitHub issue not yet on the graph (issue-517,
        # design §C5): read once, here, BEFORE the checkout — its spec branch is
        # what the checkout is made on.
        handoff = self._find_handoff(work_item, routed)
        try:
            cwd = self._prepare_workspace(
                work_item, routed, branch=handoff.branch if handoff else None
            )
        except WorkspaceError as exc:
            logger.error("workspace prep for %s failed: %s", work_item.ref, exc)
            eventlog.emit(
                "session.spawn_failed",
                level="error",
                work_item=work_item.ref,
                harness=default,
                error=f"workspace: {exc}",
                will_retry=bool(routed.delivery_id),
            )
            if routed.delivery_id:
                self._release_delivery(routed.delivery_id)
            return False
        # R8 (issue-358): the graph is entered HERE, before any session exists.
        # When the pointer parks on the graph's own start node and that node is a
        # HUMAN gate — `phase-selection`, a contribution's `goal-definition` —
        # the work waiting to be done is the daemon's, not an agent's: the hook
        # posts its checklist through the CLI's github integration. Spawning now
        # would buy a tmux session and a harness process that sit at a gate, and
        # would spend them on the operator's default model before the work item
        # has said which one it wants. So: no session yet. The one that does
        # spawn, once an authorized reply unparks the pointer, already carries
        # the frozen choice.
        #
        # A deferral is a SUCCESS, not a failure: the event was handled (the gate
        # was posted, or advanced by this very comment), so the delivery is not
        # released for retry and the work item is followed with `the-loop check`
        # rather than `sessions list`.
        handoff = self._confirm_handoff(work_item, cwd, handoff)
        # Handed over only when there is one, so the call is exactly as before
        # for every item that was not handed off.
        arm_kwargs: Dict[str, Any] = {"handoff": handoff} if handoff else {}
        if self.graphlink.on_arm(work_item, cwd, routed=routed, **arm_kwargs):
            logger.info(
                "not spawning a session for %s yet: it is parked at its first "
                "human gate, which the daemon services itself — a session starts "
                "once an authorized reply answers it",
                work_item.ref,
            )
            eventlog.emit(
                "session.spawn_deferred",
                work_item=work_item.ref,
                harness=default,
                gh_event=routed.event,
                action=routed.action or None,
                delivery_id=routed.delivery_id or None,
                reason=SETTLED_START_GATE,
            )
            self._settle(routed, SETTLED_START_GATE, acknowledge=False)
            return True
        # The adapter is resolved HERE, after `on_arm` and from the prepared
        # checkout (issue-377): the reply that unparks the gate is what freezes
        # the work item's model and effort into its state file, so resolving
        # before it — as this did until issue-377 — read a choice that was not
        # yet there, and the session that R8 promised would "already carry the
        # frozen choice" carried none. Resolved once, so what is seeded for,
        # what is launched and what is recorded are the same adapter.
        #
        # The harness too (issue-440): the same reply freezes it, so it is read
        # here — never before `on_arm` — and the model and effort resolve against it.
        harness = self._harness_for(work_item, cwd)
        adapter = self._adapter_for(work_item, harness, cwd)
        if adapter is None:  # pragma: no cover — the membership check above holds
            return False
        # Reads before the spawn, writes after it (issue-148, D5): the graph
        # context is resolved from the prepared workspace so a respawned
        # mid-graph item is told to RESUME at its current node, while entering
        # the graph (`on_spawn`, the write) still only happens on success. A
        # fresh item yields no context and gets the start prompt unchanged.
        ctx = self.graphlink.context(work_item, cwd)
        prompt = self._render_prompt(
            routed,
            work_item,
            self._spawn_template,
            graph_context=render_graph_context(
                ctx, spec_id_for(work_item) or work_item.ref
            ),
        )
        # Before the runner starts the harness: make sure the harness will not
        # open on a trust dialog nobody is there to answer (issue-90).
        self._prepare_environment(adapter, work_item, cwd)
        return self._spawn_tmux(work_item, routed, adapter, prompt, cwd, harness)

    def _spawn_tmux(
        self,
        work_item: WorkItemRef,
        routed: RoutedEvent,
        adapter: HarnessAdapter,
        prompt: str,
        cwd: str,
        harness: str = "",
    ) -> bool:
        """Spawn the harness TUI in a tmux session with a pre-assigned id (R1/R2).

        ``harness`` is the one :meth:`_spawn_for` resolved for this work item
        (issue-440); the session is recorded, logged and announced as that one.
        """
        harness = harness or self._default_harness()
        if not adapter.is_available():
            # tmux new-session would "succeed" (the pane exists briefly) and
            # register a session doomed to die — fail honestly instead.
            logger.error(
                "harness CLI %r not found on PATH; cannot spawn a tmux session "
                "for %s — install it or point the %s adapter at the binary",
                adapter.binary,
                work_item.ref,
                harness,
            )
            eventlog.emit(
                "session.spawn_failed",
                level="error",
                work_item=work_item.ref,
                harness=harness,
                error=f"harness CLI {adapter.binary!r} not found on PATH",
                will_retry=bool(routed.delivery_id),
            )
            if routed.delivery_id:
                self._release_delivery(routed.delivery_id)
            return False
        # From the checkout, like the adapter was (issue-377): the record must
        # say what the argv says — and the lifecycle hooks are told the same.
        model, effort = self._resolved_choice(work_item, harness, cwd)
        launch = self._before_launch(
            work_item, work_item, adapter, prompt, cwd, model, effort, harness=harness
        )
        if not launch.proceed:
            return self._refuse_launch(work_item, routed, launch)
        prompt = launch.prompt
        session_id = str(uuid.uuid4())
        result = self.tmux.spawn(
            work_item,
            adapter,
            prompt,
            cwd=cwd,
            session_id=session_id,
            timeout=self.config.dispatch_timeout_seconds,
        )
        if not result.ok and result.session_exists:
            # A live session holds `loop-<slug>` but the registry has no session
            # for the work item — the-loop lost track of an agent (a reset or
            # lost registry, or `killHarnessOnClose: false` on a closed item).
            # There is nothing here to deliver into, so refuse **loudly** rather
            # than kill a running agent, and name the remedy (issue-146).
            target = self.tmux.target_for(work_item)
            logger.error(
                "not spawning a tmux session for %s: %s. the-loop has no "
                "registered session for this work item, so there is nothing to "
                "deliver into — inspect it with `tmux attach -r -t %s`, then "
                "either `tmux kill-session -t %s` or `the-loop sessions reset "
                "--work-item %s` to let a fresh session start",
                work_item.ref,
                result.error,
                target,
                target,
                work_item.ref,
            )
            eventlog.emit(
                "session.spawn_failed",
                level="error",
                work_item=work_item.ref,
                harness=harness,
                tmux_target=target,
                error=result.error,
                will_retry=bool(routed.delivery_id),
            )
            if routed.delivery_id:
                self._release_delivery(routed.delivery_id)
            return False
        if not result.ok:
            logger.error("tmux spawn for %s failed: %s", work_item.ref, result.error)
            eventlog.emit(
                "session.spawn_failed",
                level="error",
                work_item=work_item.ref,
                harness=harness,
                error=result.error,
                will_retry=bool(routed.delivery_id),
            )
            if routed.delivery_id:
                self._release_delivery(routed.delivery_id)
            return False
        session_id = adapter.resolve_session_id(cwd, session_id) or session_id
        session = Session(
            work_item=work_item,
            harness=harness,
            harness_session_id=session_id,
            cwd=cwd,
            tmux_target=self.tmux.target_for(work_item),
            model=model,
            effort=effort,
            harness_args=list(adapter.extra_args),
        )
        self.registry.register(session, force=True)
        self.registry.touch(work_item, delivery_id=routed.delivery_id or None)
        # After registration, never before (issue-172): a binding to a session
        # that failed to spawn is a binding to nothing. A PR event that spawned
        # against its linked issue is the clearest case there is of a decision
        # worth remembering — it is the moment the ticket describes as "when the
        # session spawned".
        self._record_pr_binding(routed, work_item)
        logger.info(
            "spawned tmux session %s (%s %s) for %s — attach: tmux attach -t %s",
            session.tmux_target,
            harness,
            session_id,
            work_item.ref,
            session.tmux_target,
        )
        eventlog.emit(
            "session.spawned",
            work_item=work_item.ref,
            harness=harness,
            harness_session_id=session_id,
            runner="tmux",
            interaction=self.config.interaction.mode,
            tmux_target=session.tmux_target,
            gh_event=routed.event,
            action=routed.action or None,
            delivery_id=routed.delivery_id or None,
            # The argv, so "was it launched with the flag?" is answerable from
            # the log alone (issue-377 R1.5).
            harness_args=session.harness_args or None,
            model=session.model or None,
            effort=session.effort or None,
        )
        # The spawned session enters the graph (issue-113/148): a failed spawn
        # must not leave a labelled ticket pointing at a node nobody stands on.
        # The spawning event rides along (issue-199): when the start node is a
        # human gate, the comment that armed this work item is an input to it —
        # `the-loop contribute` carries the goal — and it is the one comment the
        # control path never forwards, so this is its only chance to be read.
        self.graphlink.on_spawn(
            work_item, cwd, session_id=session_id, runner="tmux", routed=routed
        )
        # Tell the humans on the ticket that the session exists and how to
        # attach (issue-86). Best-effort: never affects the dispatch outcome —
        # and a `session_spawned` hook may say not to (issue-344).
        if self._after_launch(work_item, session).announce:
            self.announcer.announce(session)
        return True

    def _endpoint_cwd(
        self, record: Session, endpoint: Session, routed: RoutedEvent
    ) -> "EndpointCheckout":
        """The checkout a PR endpoint's own session would run in — and, when there
        is none, the decline code it emitted (issue-538: the work item's session is
        told which). ``cwd`` is ``None`` for a decline.

        ``None`` is the refusal that keeps the ownership rule true at the spawn
        seam (issue-253): a session is worth having only when it has a working
        tree of its own, and returning ``record.cwd`` — what this did before —
        was not a checkout for the endpoint at all but a second occupant of the
        work item's.

        A workspace resolves it honestly: the endpoint's checkout is keyed on the
        **pull request's** slug and seeded from its head branch, in a clone of
        the repository the event actually came from. A workspace failure is a
        refusal, not a raise: the event still lands, in the work item's session.

        For a **same-repository** pull request — reachable only under
        ``sessionPerPr: always`` (issue-258) — the head branch is *required*
        rather than preferred. The work item's own session already holds that
        branch, so under ``strategy: worktree`` git cannot check it out twice
        from one clone and the usual fallback would hand this endpoint a tree on
        the default branch: a distinct path (so the ``_same_path`` guard below
        passes) that is not the pull request's code. Requiring the branch turns
        that into the decline it should always have been. ``strategy: clone``
        gives the endpoint an independent clone and satisfies the requirement.
        """
        if self.workspace is None:
            logger.info(
                "not giving %s a session of its own: no routing.workspace.root, so "
                "the only checkout available is %s's own. Delivering into it instead",
                endpoint.work_item.ref,
                record.work_item.ref,
            )
            eventlog.emit(
                "session.pr_session_declined",
                reason="no-separate-checkout",
                work_item=record.work_item.ref,
                pull_request=endpoint.work_item.ref,
                gh_event=routed.event,
                delivery_id=routed.delivery_id or None,
            )
            return EndpointCheckout(None, "no-separate-checkout")
        try:
            prepared = self._prepare_workspace(
                endpoint.work_item,
                routed,
                require_branch=self._in_origin_repository(
                    endpoint.work_item, record.work_item
                ),
            )
        except WorkspaceError as exc:
            logger.warning(
                "could not prepare a checkout for %s (%s); delivering into %s's "
                "session instead",
                endpoint.work_item.ref,
                exc,
                record.work_item.ref,
            )
            eventlog.emit(
                "session.pr_session_declined",
                level="warning",
                reason="workspace-failed",
                work_item=record.work_item.ref,
                pull_request=endpoint.work_item.ref,
                error=str(exc),
                gh_event=routed.event,
                delivery_id=routed.delivery_id or None,
            )
            return EndpointCheckout(None, "workspace-failed")
        if _same_path(prepared, record.cwd):
            # `_prepare_workspace` falls back to `spawnWorkdir` for a payload
            # naming no repository, which can land on the record's own tree. The
            # rule is enforced here rather than inferred from the workspace's
            # layout: two harness sessions never share a working tree, whatever
            # produced the path.
            logger.info(
                "not giving %s a session of its own: its checkout resolved to %s's "
                "own tree (%s). Delivering into it instead",
                endpoint.work_item.ref,
                record.work_item.ref,
                prepared,
            )
            eventlog.emit(
                "session.pr_session_declined",
                reason="shared-worktree",
                work_item=record.work_item.ref,
                pull_request=endpoint.work_item.ref,
                cwd=prepared,
                gh_event=routed.event,
                delivery_id=routed.delivery_id or None,
            )
            return EndpointCheckout(None, "shared-worktree")
        return EndpointCheckout(prepared, "")

    def _spawn_endpoint(
        self,
        record: Session,
        endpoint: Session,
        routed: RoutedEvent,
        prompt: str,
    ) -> bool:
        """:meth:`_spawn_endpoint_owned`, behind the ownership guard (issue-566)."""
        return self._if_owned(
            record.work_item,
            routed,
            lambda: self._spawn_endpoint_owned(record, endpoint, routed, prompt),
            refused=True,
        )

    def _spawn_endpoint_owned(
        self,
        record: Session,
        endpoint: Session,
        routed: RoutedEvent,
        prompt: str,
    ) -> bool:
        """Give a recorded pull request its own tmux session (issue-172).

        The PR is already known — ``_record_pr_binding`` listed it when its first
        event routed — but has no conversation yet. This is where it gets one, on
        the first event that actually needs it, so a PR that is merely *linked*
        costs nothing until something happens on it.

        The spawned endpoint enters its own **inner loop** (`pdlc-pr-loop`,
        issue-172): state under the work item's `pr-loops/pr-<n>/`, never the
        outer `work-item-state.json` — so a PR walks its component-scoped subset of
        the process while the work item's own pointer is untouched until the
        `await-inner-loops` seam reads the inner states back.

        A session is given only when there is a **checkout to give it**
        (issue-253). ``_endpoint_for`` has already ruled out the work item's own
        repository; what is left is a pull request elsewhere, which needs a
        checkout of *that* repository — and only a configured workspace can
        produce one. With no workspace the alternative was the work item's own
        tree, which is both the wrong repository and already occupied, so the
        event is delivered into the work item's session instead. Two harness
        conversations never share a working tree.
        """
        adapter = self._adapter_for(record.work_item, record.harness)
        if adapter is None or not adapter.is_available():
            logger.warning(
                "cannot give %s its own session (%s unavailable); delivering into "
                "%s's session instead",
                endpoint.work_item.ref,
                record.harness,
                record.work_item.ref,
            )
            return self._decline_into(
                record, endpoint, routed, prompt, "declined", "harness-unavailable"
            )
        checkout = self._endpoint_cwd(record, endpoint, routed)
        if checkout.cwd is None:
            return self._decline_into(
                record, endpoint, routed, prompt, "declined", checkout.reason
            )
        cwd = checkout.cwd
        self._prepare_environment(adapter, endpoint.work_item, cwd)
        launch = self._before_launch(
            record.work_item,
            endpoint.work_item,
            adapter,
            prompt,
            cwd,
            harness=record.harness,
        )
        if not launch.proceed:
            # No session for the pull request, by the hook's decision — the event
            # goes where it goes when the PR has no checkout: the work item's own
            # session (issue-253's fallback, issue-344 R2.6).
            self._record_refusal(SessionSpawn.POINT, record.work_item, launch.reason)
            return self._decline_into(
                record, endpoint, routed, prompt, "declined", "hook-refused"
            )
        prompt = launch.prompt
        session_id = str(uuid.uuid4())
        result = self.tmux.spawn(
            endpoint.work_item,
            adapter,
            prompt,
            cwd=cwd,
            session_id=session_id,
            timeout=self.config.dispatch_timeout_seconds,
        )
        if not result.ok:
            logger.error(
                "spawning a session for %s failed: %s; delivering into %s's "
                "session instead so the event is not lost",
                endpoint.work_item.ref,
                result.error,
                record.work_item.ref,
            )
            eventlog.emit(
                "session.spawn_failed",
                level="warning",
                work_item=record.work_item.ref,
                endpoint=endpoint.work_item.ref,
                harness=record.harness,
                error=result.error,
                will_retry=False,
            )
            return self._decline_into(record, endpoint, routed, prompt, "spawn-failed")
        endpoint.harness_session_id = session_id
        endpoint.tmux_target = self.tmux.target_for(endpoint.work_item)
        endpoint.cwd = cwd
        self.registry.save_endpoint(record.work_item, endpoint)
        self.registry.touch(
            record.work_item,
            delivery_id=routed.delivery_id or None,
            endpoint_ref=endpoint.work_item,
        )
        logger.info(
            "spawned tmux session %s (%s %s) for pull request %s on %s — "
            "attach: tmux attach -t %s",
            endpoint.tmux_target,
            record.harness,
            session_id,
            endpoint.work_item.ref,
            record.work_item.ref,
            endpoint.tmux_target,
        )
        eventlog.emit(
            "session.pr_spawned",
            work_item=record.work_item.ref,
            pull_request=endpoint.work_item.ref,
            harness=record.harness,
            harness_session_id=session_id,
            tmux_target=endpoint.tmux_target,
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
            harness_args=list(adapter.extra_args) or None,
        )
        # The endpoint enters its inner loop (issue-172) — pdlc-pr-loop, state
        # under pr-loops/pr-<n>/. Best-effort like every graph coupling.
        self.graphlink.on_pr_spawn(
            record.work_item,
            endpoint.work_item,
            record.cwd,
            session_id=session_id,
            runner="tmux",
        )
        if self._after_launch(record.work_item, endpoint).announce:
            self.announcer.announce(endpoint)
        # The work item's own session learns who now owns this PR's work
        # (issue-538, R1.1).
        self._notify_owner(
            record.work_item,
            endpoint.work_item,
            "spawned",
            tmux_target=endpoint.tmux_target or "",
        )
        return True

    def _decline_into(
        self,
        record: Session,
        endpoint: Session,
        routed: RoutedEvent,
        prompt: str,
        transition: str,
        reason: str = "",
    ) -> bool:
        """Deliver an event for ``endpoint`` into the work item's own session,
        with the notice saying why, in ONE paste (issue-538, R1.2–R1.4).

        The event is being pasted into that session anyway — the pull request got
        no session of its own — so the notice goes ahead of it rather than as a
        second paste racing the first. A failed paste is the EVENT's failure and
        is handled by :meth:`_deliver_into` exactly as before (released for
        redelivery); the notice records its own outcome beside it.
        """
        fields = {
            "work_item": record.work_item.ref,
            "pull_request": endpoint.work_item.ref,
            "transition": transition,
        }
        try:
            notice = prnotice.render(
                transition, record.work_item, endpoint.work_item, reason=reason
            )
        except Exception as exc:  # noqa: BLE001 — the event still lands
            eventlog.emit(
                "session.pr_notice_failed", level="warning", error=str(exc), **fields
            )
            return self._deliver_into(record, record, routed, prompt)
        ok = self._deliver_into(record, record, routed, f"{notice}\n\n---\n\n{prompt}")
        if ok:
            eventlog.emit("session.pr_notice_delivered", via="with-event", **fields)
        else:
            eventlog.emit(
                "session.pr_notice_failed",
                level="warning",
                error="the event it rode with was not delivered",
                **fields,
            )
        return ok

    def _deliver_into(
        self,
        record: Session,
        endpoint: Session,
        routed: RoutedEvent,
        prompt: str,
    ) -> bool:
        """:meth:`_deliver_into_owned`, behind the ownership guard (issue-566)."""
        return self._if_owned(
            record.work_item,
            routed,
            lambda: self._deliver_into_owned(record, endpoint, routed, prompt),
            refused=True,
        )

    def _deliver_into_owned(
        self,
        record: Session,
        endpoint: Session,
        routed: RoutedEvent,
        prompt: str,
    ) -> bool:
        """Paste ``prompt`` into ``endpoint``, recording the delivery on it."""
        result = self.tmux.deliver(
            endpoint, prompt, timeout=self.config.dispatch_timeout_seconds
        )
        if not result.ok:
            logger.error(
                "delivery into %s failed: %s", endpoint.work_item.ref, result.error
            )
            eventlog.emit(
                "dispatch.failed",
                level="error",
                work_item=record.work_item.ref,
                harness=record.harness,
                via="tmux",
                gh_event=routed.event,
                delivery_id=routed.delivery_id or None,
                error=result.error,
                will_retry=bool(routed.delivery_id),
            )
            if routed.delivery_id:
                self._release_delivery(routed.delivery_id)
            return False
        self.registry.touch(
            record.work_item,
            delivery_id=routed.delivery_id or None,
            endpoint_ref=endpoint.work_item,
        )
        return True

    def _respawn_tmux(
        self,
        session: Session,
        routed: RoutedEvent,
        prompt: str,
        advance_after: bool = True,
        owner: Optional[WorkItemRef] = None,
    ) -> bool:
        """:meth:`_respawn_owned`, behind the ownership guard (issue-566, R7.3):
        a session of an item this instance no longer holds is not brought back."""
        return self._if_owned(
            owner or self._owner_ref(session),
            routed,
            lambda: self._respawn_owned(
                session, routed, prompt, advance_after=advance_after, owner=owner
            ),
            refused=True,
        )

    def _respawn_owned(
        self,
        session: Session,
        routed: RoutedEvent,
        prompt: str,
        advance_after: bool = True,
        owner: Optional[WorkItemRef] = None,
    ) -> bool:
        """Respawn a crashed/killed tmux session and deliver the pending event.

        ``advance_after`` is False when a human gate already consumed this
        event on the consult-first path (issue-148, D4) — the occupant
        delivery must not advance the graph a second time for it.

        Reuses the dead session's own recorded fields (harness, cwd, tmux
        target) — nothing new is derived from the untrusted payload. The event
        ``prompt`` becomes the new TUI's boot prompt, so the event that found
        the session dead is delivered rather than dropped (issue-80).

        The respawn first tries to **resume** the dead session's conversation
        (issue-89) so the agent keeps everything it knew about the work item;
        anything doubtful about that resume falls back to a fresh conversation,
        which is exactly the pre-issue-89 behaviour. Fails closed (release the
        delivery for retry, emit a failure record) when no respawn can proceed.

        Before replacing anything it asks tmux whether the target name is still
        held by a **live** session (issue-146). It can be: a busy or attached
        tmux server can fail the delivery's liveness probe while the harness is
        perfectly alive, and respawning then destroys a working agent — or, when
        tmux refuses with ``duplicate session``, fails identically on every
        later event. A live occupant is delivered into instead.
        """
        work_item = session.work_item
        # A pull request's endpoint is respawned on behalf of its work item: the
        # work item's own session hears how that went (issue-538, R1.8).
        endpoint_owner = (
            owner if owner is not None and owner.ref != work_item.ref else None
        )
        target = self.tmux.target_for(work_item)
        if self.tmux.session_state(target) == SESSION_LIVE:
            return self._deliver_into_occupant(
                session, routed, prompt, target, advance_after=advance_after
            )
        # Re-resolved from the frozen record, never from the arguments the dead
        # session happened to carry (issue-358, R4.2): a respawn is the moment a
        # changed choice takes effect, and it already re-derives everything else
        # this way.
        adapter = self._adapter_for(work_item, session.harness)
        if adapter is None or not adapter.is_available():
            detail = (
                f"no adapter for harness {session.harness!r}"
                if adapter is None
                else f"harness CLI {adapter.binary!r} not found on PATH"
            )
            logger.error(
                "cannot respawn tmux session for %s: %s; releasing for retry",
                work_item.ref,
                detail,
            )
            eventlog.emit(
                "dispatch.failed",
                level="error",
                work_item=work_item.ref,
                harness=session.harness,
                via="tmux",
                gh_event=routed.event,
                delivery_id=routed.delivery_id or None,
                error=f"respawn: {detail}",
                will_retry=bool(routed.delivery_id),
            )
            if routed.delivery_id:
                self._release_delivery(routed.delivery_id)
            if endpoint_owner is not None:
                self._notify_owner(endpoint_owner, work_item, "respawn-failed")
            return False
        # The recorded checkout may be gone — `sessions cleanup` deletes it and
        # a later event still finds the record. Make it again the way
        # a first spawn does, or stop here: started in a missing directory, the
        # harness lands in $HOME and stalls at its folder-trust prompt.
        cwd = self._respawn_checkout(session, routed, owner or work_item)
        if cwd is None:
            if endpoint_owner is not None:
                self._notify_owner(endpoint_owner, work_item, "respawn-failed")
            return False
        if cwd != session.cwd:
            session = replace(session, cwd=cwd)
        # Before EITHER respawn path starts a harness process — the resume
        # attempt below included — give it the same pre-flight a first spawn
        # gets, so the one path that recovers a dead session is not the one
        # that stalls on a dialog (issue-90).
        self._prepare_environment(adapter, work_item, session.cwd)
        model, effort = self._resolved_choice(work_item, session.harness, session.cwd)
        launch = self._before_launch(
            owner or work_item,
            work_item,
            adapter,
            prompt,
            session.cwd,
            model,
            effort,
            respawn=True,
            harness=session.harness,
        )
        if not launch.proceed:
            if endpoint_owner is not None:
                self._notify_owner(endpoint_owner, work_item, "respawn-failed")
            return self._refuse_launch(work_item, routed, launch)
        prompt = launch.prompt
        resumed_id = self._try_resume(session, adapter, prompt)
        session_id = resumed_id or str(uuid.uuid4())
        if resumed_id is None:
            result = self.tmux.spawn(
                work_item,
                adapter,
                prompt,
                cwd=session.cwd,
                session_id=session_id,
                timeout=self.config.dispatch_timeout_seconds,
            )
            if not result.ok and result.session_exists:
                # The name was taken after all — the opening probe and tmux
                # raced, or the probe went unanswered and `new-session` reported
                # the collision (issue-146). Same two outcomes as above: route
                # into a live occupant, or skip rather than loop.
                if result.session_live:
                    return self._deliver_into_occupant(
                        session, routed, prompt, target, advance_after=advance_after
                    )
                if endpoint_owner is not None:
                    self._notify_owner(endpoint_owner, work_item, "respawn-failed")
                return self._skip_occupied(session, routed, target, result.error)
            if not result.ok:
                logger.error(
                    "respawn of tmux session for %s failed: %s",
                    work_item.ref,
                    result.error,
                )
                eventlog.emit(
                    "dispatch.failed",
                    level="error",
                    work_item=work_item.ref,
                    harness=session.harness,
                    via="tmux",
                    gh_event=routed.event,
                    delivery_id=routed.delivery_id or None,
                    error=f"respawn: {result.error}",
                    will_retry=bool(routed.delivery_id),
                )
                if routed.delivery_id:
                    self._release_delivery(routed.delivery_id)
                if endpoint_owner is not None:
                    self._notify_owner(endpoint_owner, work_item, "respawn-failed")
                return False
        respawned = Session(
            work_item=work_item,
            harness=session.harness,
            harness_session_id=session_id,
            cwd=session.cwd,
            tmux_target=self.tmux.target_for(work_item),
            # Carry the processed-delivery history so restart-surviving dedup
            # still holds after a respawn.
            recent_deliveries=list(session.recent_deliveries),
            # …and what it was relaunched as (issue-377), so the drift net
            # compares the next event against this launch, not the dead one's.
            model=model,
            effort=effort,
            harness_args=list(adapter.extra_args),
        )
        # `owner` names the record this endpoint belongs to (issue-172): the work
        # item itself for its own session, and the *issue* for a PR's endpoint —
        # which is why this goes through `save_endpoint` rather than `register`,
        # so respawning a PR's conversation does not mint a second record.
        owner_ref = owner or work_item
        self.registry.save_endpoint(owner_ref, respawned)
        self.registry.touch(
            owner_ref,
            delivery_id=routed.delivery_id or None,
            endpoint_ref=work_item,
        )
        logger.info(
            "respawned tmux session %s (%s %s) for %s after it was found dead; "
            "%s and delivered the pending event as its boot prompt — attach: "
            "tmux attach -t %s",
            respawned.tmux_target,
            session.harness,
            session_id,
            work_item.ref,
            (
                "resumed the existing conversation"
                if resumed_id
                else "started a fresh conversation"
            ),
            respawned.tmux_target,
        )
        eventlog.emit(
            "session.respawned",
            work_item=work_item.ref,
            harness=session.harness,
            harness_session_id=session_id,
            runner="tmux",
            tmux_target=respawned.tmux_target,
            resumed=resumed_id is not None,
            gh_event=routed.event,
            action=routed.action or None,
            delivery_id=routed.delivery_id or None,
            harness_args=respawned.harness_args or None,
            model=respawned.model or None,
            effort=respawned.effort or None,
        )
        # The respawned session is the new inheritance target for any
        # `session: inherit` gate (issue-148, D6). `on_spawn` is pointer-
        # idempotent, so this only re-records the binding.
        self.graphlink.on_spawn(
            work_item, session.cwd, session_id=session_id, runner="tmux"
        )
        # No announcement here (owner decision, PR #87): a respawn reuses the
        # same loop-<slug> name, so the attach command already on the ticket is
        # still correct and a second comment would only add noise. The hooks are
        # still told a session exists (issue-344); their `announce` has nothing
        # to gate here.
        self._after_launch(owner_ref, respawned, respawn=True)
        if endpoint_owner is not None:
            self._notify_owner(
                endpoint_owner,
                work_item,
                "respawned",
                tmux_target=respawned.tmux_target or "",
            )
        return True

    def _respawn_checkout(
        self, session: Session, routed: RoutedEvent, owner: WorkItemRef
    ) -> Optional[str]:
        """:meth:`_respawn_checkout_owned`, behind the ownership guard
        (issue-566): no checkout is made again for an item this instance no
        longer holds. A refusal is ``None``, as a checkout that cannot be had."""
        return self._if_owned(
            owner,
            routed,
            lambda: self._respawn_checkout_owned(session, routed, owner),
            refused=None,
        )

    def _respawn_checkout_owned(
        self, session: Session, routed: RoutedEvent, owner: WorkItemRef
    ) -> Optional[str]:
        """The directory a respawn of ``session`` runs in, or None.

        An existing recorded checkout is returned untouched. A missing one is
        prepared again by the workspace, exactly as a first spawn prepares it:
        same repository, same slug, so the path — and the harness transcript a
        resume looks up by it — matches. The repository is the session's own
        ref's, never the event's: an event from a pull request in another
        repository can reach this session. The event's head branch is used only
        when the event is in that same repository.

        None means the checkout cannot be had; the failure is already recorded
        and the work item told (:meth:`_respawn_without_checkout`).
        """
        if session.cwd and os.path.isdir(session.cwd):
            return session.cwd
        if self.workspace is None:
            return self._respawn_without_checkout(
                session, routed, owner, "no-workspace", ""
            )
        target = self._repo_target(_repo_payload(session.work_item, self.cli_config))
        if target is None:
            return self._respawn_without_checkout(
                session, routed, owner, "no-repository", ""
            )
        event_target = self._repo_target(routed.payload)
        same_repository = event_target is not None and (
            event_target.rel_path.as_posix().lower()
            == target.rel_path.as_posix().lower()
        )
        branch = _pr_head_ref(routed) if same_repository else None
        # A pull request's own session must sit on that pull request's branch
        # when it is in its work item's repository: there a sibling worktree may
        # already hold the branch, and the default-branch fallback would hand
        # the session code that is not the pull request's. A first spawn of the
        # endpoint refuses that fallback the same way.
        require_branch = (
            session.work_item.ref != owner.ref
            and self._in_origin_repository(session.work_item, owner)
        )
        try:
            checkout = str(
                self.workspace.prepare(
                    target,
                    session.work_item.slug,
                    branch=branch,
                    require_branch=require_branch,
                    timeout=self.config.dispatch_timeout_seconds,
                )
            )
        except (WorkspaceError, OSError) as exc:
            # OSError too: making the checkout's parent directories can fail on
            # a full or read-only disk, and that must take the same visible
            # path rather than escape to the worker as a retryable crash.
            return self._respawn_without_checkout(
                session, routed, owner, "workspace-failed", str(exc)
            )
        if not os.path.isdir(checkout):
            return self._respawn_without_checkout(
                session,
                routed,
                owner,
                "workspace-failed",
                f"the workspace returned {checkout!r}, which does not exist",
            )
        logger.info(
            "the checkout of %s at %s was gone; prepared it again at %s before "
            "respawning its session",
            session.work_item.ref,
            session.cwd,
            checkout,
        )
        eventlog.emit(
            "workspace.prepared",
            work_item=session.work_item.ref,
            strategy=self.workspace.strategy,
            checkout=checkout,
            branch=branch or None,
            respawn=True,
        )
        return checkout

    def _respawn_without_checkout(
        self,
        session: Session,
        routed: RoutedEvent,
        owner: WorkItemRef,
        reason: str,
        error: str,
    ) -> None:
        """Record a respawn that has no checkout to run in, and tell the work item.

        Nothing is spawned. Like :meth:`_skip_occupied` the delivery id stays
        claimed: a retry would post the same comment again, and a person's next
        event is the retry. The comment is best-effort and never raises; on a
        work item that is not on GitHub it is not posted, and the event stands.
        """
        logger.error(
            "cannot respawn the session of %s: its checkout %s is gone and could "
            "not be prepared again (%s%s). Nothing was started",
            session.work_item.ref,
            session.cwd,
            reason,
            f": {error}" if error else "",
        )
        eventlog.emit(
            "session.respawn_failed",
            level="error",
            work_item=session.work_item.ref,
            harness=session.harness,
            cwd=session.cwd,
            reason=reason,
            error=error or None,
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
            will_retry=False,
        )
        body = strings.t(
            "webhook.dispatcher.respawn.checkout-missing",
            ref=session.work_item.ref,
            cwd=session.cwd,
            # Keyed by the event's `reason`: no-workspace | no-repository |
            # workspace-failed.
            why=strings.section("webhook.dispatcher.respawn.why")[reason],
            # git's error can repeat a branch name a fork's author chose. It is
            # shown fenced, where no mention or link renders, and it cannot
            # close the fence early.
            error=(
                strings.t(
                    "webhook.dispatcher.respawn.error",
                    error=error.replace("```", "'''"),
                )
                if error
                else ""
            ),
            recovery=(
                strings.t("webhook.dispatcher.respawn.recovery.retry", ref=owner.ref)
                if reason == "workspace-failed"
                else strings.t(
                    "webhook.dispatcher.respawn.recovery.reset", ref=owner.ref
                )
            ),
        )
        try:
            ok, failure = post_issue_comment(
                owner, mark_self_authored(body), api=self.config.control.github
            )
            if not ok:
                logger.warning(
                    "could not tell %s that its checkout is gone: %s",
                    owner.ref,
                    failure,
                )
        except Exception:  # noqa: BLE001 — the event above already stands
            logger.exception(
                "posting the missing-checkout comment on %s raised", owner.ref
            )
        return None

    def _deliver_into_occupant(
        self,
        session: Session,
        routed: RoutedEvent,
        prompt: str,
        target: str,
        advance_after: bool = True,
    ) -> bool:
        """:meth:`_deliver_into_occupant_owned`, behind the ownership guard
        (issue-566)."""
        return self._if_owned(
            self._owner_ref(session),
            routed,
            lambda: self._deliver_into_occupant_owned(
                session, routed, prompt, target, advance_after=advance_after
            ),
            refused=True,
        )

    def _deliver_into_occupant_owned(
        self,
        session: Session,
        routed: RoutedEvent,
        prompt: str,
        target: str,
        advance_after: bool = True,
    ) -> bool:
        """The tmux session is alive after all: paste into it, don't replace it.

        The registry already points at ``target``, so there is nothing to
        re-register — this is an ordinary delivery that the liveness probe
        mis-read, and its tail is an ordinary delivery's (mark processed, drive
        the graph link). Deliberately does **not** fall back to a respawn if the
        paste fails: that failure is transient, so it is released for retry, and
        respawning is the loop issue-146 exists to remove.
        """
        result = self.tmux.deliver(
            session, prompt, timeout=self.config.dispatch_timeout_seconds
        )
        if result.ok:
            logger.info(
                "tmux session %s for %s was alive after all; delivered the "
                "pending event into it instead of respawning",
                target,
                session.work_item.ref,
            )
            eventlog.emit(
                "session.respawn_averted",
                work_item=session.work_item.ref,
                harness=session.harness,
                tmux_target=target,
                gh_event=routed.event,
                action=routed.action or None,
                delivery_id=routed.delivery_id or None,
            )
            self.registry.touch(
                session.work_item, delivery_id=routed.delivery_id or None
            )
            if advance_after:
                self.graphlink.on_event(session.work_item, session.cwd, routed)
            return True
        logger.error(
            "tmux session %s for %s is alive but would not take the event: %s",
            target,
            session.work_item.ref,
            result.error,
        )
        eventlog.emit(
            "dispatch.failed",
            level="error",
            work_item=session.work_item.ref,
            harness=session.harness,
            via="tmux",
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
            error=result.error,
            will_retry=bool(routed.delivery_id),
        )
        if routed.delivery_id:
            self._release_delivery(routed.delivery_id)
        return False

    def _skip_occupied(
        self, session: Session, routed: RoutedEvent, target: str, error: str
    ) -> bool:
        """A dead session holds the name and cannot be cleared — skip, don't loop.

        The one case where nothing can be done with the event: there is no live
        harness to deliver into and the leftover will not go away. Recorded as a
        **skipped** dispatch rather than a failed one, and the delivery id is
        deliberately kept — releasing it is what made every later cycle re-run
        the identical collision (issue-146). Loud (error level, its own reason,
        the 😕 reaction) so it is visible rather than merely quiet.
        """
        logger.error(
            "skipping this event for %s: %s. Nothing was spawned and the "
            "delivery will NOT be retried — it could only collide again. "
            "Inspect with `tmux attach -r -t %s`, then `tmux kill-session -t %s`",
            session.work_item.ref,
            error,
            target,
            target,
        )
        eventlog.emit(
            "dispatch.dropped",
            level="error",
            reason="session-occupied",
            work_item=session.work_item.ref,
            harness=session.harness,
            tmux_target=target,
            gh_event=routed.event,
            delivery_id=routed.delivery_id or None,
            error=error,
            will_retry=False,
        )
        return False

    def _try_resume(
        self, session: Session, adapter: HarnessAdapter, prompt: str
    ) -> Optional[str]:
        """Respawn ``session`` **resuming** its conversation; the id, or None.

        None means "spawn a fresh session instead" — the caller's fallback, and
        the pre-issue-89 behaviour. Every doubt lands there rather than in an
        exception or a half-registered session: the operator opted out, there is
        no recorded id, the id is not shaped like one the-loop wrote, the
        harness cannot resume interactively (anything but Claude Code today),
        tmux refused, or the resumed TUI died on the spot — which is what an
        unresumable id looks like (``claude --resume <unknown>`` exits 1
        immediately), and the reason the spawn is probed rather than trusted.
        """
        if not self.config.tmux.resume_on_respawn:
            return None
        session_id = adapter.resolve_session_id(session.cwd, session.harness_session_id)
        if not session_id:
            return self._resume_failed(
                session,
                session.harness_session_id,
                "no positively identified harness conversation",
            )
        if not _SESSION_ID_RE.match(session_id):
            # Registry files are local state the-loop wrote (a uuid4), but the
            # id lands in an argv — validate before use, as announce.py does.
            return self._resume_failed(
                session, session_id, "the recorded harness session id is malformed"
            )
        try:
            adapter.interactive_resume_argv(prompt, session_id)
        except UnsupportedRunnerError as exc:
            return self._resume_failed(session, session_id, str(exc))
        result = self.tmux.spawn(
            session.work_item,
            adapter,
            prompt,
            cwd=session.cwd,
            session_id=session_id,
            timeout=self.config.dispatch_timeout_seconds,
            resume=True,
        )
        if result.session_exists:
            # Not a resume problem: a session already holds the target name
            # (issue-146). Say nothing about the conversation — the caller's
            # fresh-spawn attempt meets the same collision and reports it as what
            # it is, rather than this looking like an unresumable transcript.
            return None
        if not result.ok:
            return self._resume_failed(session, session_id, result.error)
        if not self.tmux.survived(
            self.tmux.target_for(session.work_item),
            self.config.tmux.resume_probe_seconds,
        ):
            return self._resume_failed(
                session,
                session_id,
                "the resumed harness exited immediately — the conversation "
                "could not be resumed (no transcript for that session id?)",
            )
        return session_id

    def _resume_failed(self, session: Session, session_id: str, reason: str) -> None:
        """Log/record an abandoned resume attempt; the caller spawns fresh."""
        logger.warning(
            "could not resume %s session %s for %s (%s); respawning a fresh "
            "conversation instead",
            session.harness,
            session_id,
            session.work_item.ref,
            reason,
        )
        eventlog.emit(
            "session.resume_failed",
            level="warning",
            work_item=session.work_item.ref,
            harness=session.harness,
            harness_session_id=session_id,
            error=reason,
        )
        return None

    def delivery_outcome(self, delivery_id: Optional[str]) -> str:
        """Why this delivery is settled, or ``""`` (issue-270).

        One of :data:`SETTLED_OUTCOMES` once :meth:`_settle` has recorded it. The
        poll path reads it to say — in its own record — *why* a comment was
        resolved without being delivered, without owning a second vocabulary.
        """
        if not delivery_id:
            return ""
        return self.deduper.outcome(delivery_id)

    def delivery_status(
        self, delivery_id: Optional[str], refs: List[WorkItemRef]
    ) -> str:
        """Outcome of a delivery id for poll-path retry accounting (issue-80).

        Reuses the existing at-most-once machinery rather than a parallel
        channel: ``"done"`` when the id is in a matched session's durable
        ``recent_deliveries`` (written only on a successful dispatch),
        ``"settled"`` when the dispatcher recorded that it is finished with the
        event (issue-270: suppressed on purpose, or consumed as a control
        command — nothing more is coming, so the caller must resolve it rather
        than wait), ``"inflight"`` when it is still in the in-memory dedup cache
        (enqueued or processing — a long resume can outlast several poll cycles,
        so it must not be counted a failure), else ``"unhandled"`` (the dispatch
        failed and discarded the id, or it was never sent).

        The order is the contract: a delivery that **happened** outranks a
        settlement, because an event can be delivered into a work item's session
        while a second endpoint of the same record is paused.

        Resolves each ref the way dispatch did — through a stored binding when
        the ref has no session of its own (issue-172), and by the **work item's
        own** ``sessionPerPr`` (issue-260), not the operator's default. Both
        halves answer the same failure: reporting a delivery that *succeeded* as
        ``unhandled`` makes the poller re-forward the same comment until its
        retry budget is spent. A pull request that was merely linked has a live
        endpoint with no conversation, so asking with splitting on for a work
        item that chose ``never`` would look straight past the session that
        actually recorded the delivery.
        """
        if not delivery_id:
            return "unhandled"
        for ref in refs:
            owner = self.registry.record_owning(ref)
            tmux = self._tmux_for(owner.work_item) if owner else self.config.tmux
            existing = self.registry.session_for(
                ref, session_per_pr=tmux.splits_pull_requests
            )
            if existing is not None and delivery_id in existing.recent_deliveries:
                return "done"
        if self.deduper.outcome(delivery_id):
            return "settled"
        if delivery_id in self.deduper:
            return "inflight"
        return "unhandled"

    # -- pre-spawn harness preparation (issue-90) -------------------------------

    def _trust_root(self) -> Optional[str]:
        """The workspace root to trust wholesale, or None for per-directory trust.

        ``scope: workspace-root`` (the default, owner decision on PR #92) trusts
        the root the operator already dedicated to the-loop, so every checkout
        under it is covered — including folders the-loop never spawned into.
        Returns None, i.e. falls back to trusting just the spawn directory, when:

        * the scope is ``directory``;
        * no workspace root is configured (legacy ``spawnWorkdir`` setups have
          no root to speak of — the spawn directory *is* the scope);
        * the root is broad enough to be meaningless (``/`` or the home
          directory itself), which would blanket-trust the whole machine.

        The store additionally ignores a root that does not contain the spawn
        directory, so a misconfigured root can never trust an unrelated tree.
        """
        if not self.config.harness_trust.roots_allowed or self.workspace is None:
            return None
        root = str(self.workspace.root)
        if is_too_broad(root):
            logger.warning(
                "routing.workspace.root (%s) is too broad to trust wholesale; "
                "falling back to per-directory trust for this spawn (set "
                "routing.harnessTrust.scope: directory to silence this)",
                root,
            )
            return None
        return root

    def _prepare_environment(
        self, adapter: HarnessAdapter, work_item: WorkItemRef, cwd: str
    ) -> None:
        """Let the adapter pre-seed its harness's config for ``cwd``.

        Best-effort by design (like reactions/announce): a config-write hiccup
        must not fail the dispatch, because a failed dispatch is retried
        forever and buries the work item — while an open failure degrades to
        exactly the pre-issue-90 behaviour and is loud in both logs and the
        event log. Never raises.
        """
        harness = adapter.name or adapter.binary
        if not os.path.isdir(cwd):
            # Nothing is trusted for a path that does not exist, and the audit
            # trail must not say it was: a `workspace.trusted` for a deleted
            # checkout is what made a stalled respawn look healthy.
            result = TrustResult(
                ok=False, error=f"the directory {cwd!r} does not exist"
            )
        else:
            try:
                result = adapter.prepare_environment(cwd, self._trust_root())
            except Exception as exc:  # an adapter bug must not wedge a work item
                result = TrustResult(ok=False, error=str(exc))
        if not result.ok:
            logger.warning(
                "could not prepare the %s environment for %s: %s — the session "
                "may stop on an interactive dialog",
                harness,
                work_item.ref,
                result.error,
            )
            eventlog.emit(
                "workspace.trust_failed",
                level="warning",
                work_item=work_item.ref,
                harness=harness,
                cwd=cwd,
                error=result.error,
            )
            return
        if not result.applied:
            logger.debug(
                "%s environment for %s already prepared; nothing written",
                harness,
                work_item.ref,
            )
            return
        logger.info(
            "prepared the %s environment for %s: %s",
            harness,
            work_item.ref,
            "; ".join(result.applied),
        )
        eventlog.emit(
            "workspace.trusted",
            work_item=work_item.ref,
            harness=harness,
            cwd=cwd,
            applied=result.applied,
        )

    # -- workspace (clone + worktree, issue-76) ---------------------------------

    def _repo_target(self, payload: dict) -> Optional[RepoTarget]:
        ws = self.config.workspace
        return repo_target_from_payload(
            payload,
            protocol=ws.clone_protocol,
            default_host=ws.default_host,
        )

    def _prepare_workspace(
        self,
        work_item: WorkItemRef,
        routed: RoutedEvent,
        *,
        require_branch: bool = False,
        branch: Optional[str] = None,
    ) -> str:
        """Resolve the cwd a spawned session runs in.

        Legacy (no ``routing.workspace.root``): the static ``spawnWorkdir``.
        Enabled: clone the event's repo under the workspace root and hand back a
        per-work-item git worktree. Raises :class:`WorkspaceError` on a git
        failure so the caller can fail the spawn and let redelivery retry.

        ``require_branch`` (issue-258) makes "the checkout is not on the pull
        request's branch" one of those git failures — see
        :meth:`Workspace.ensure_worktree`.

        ``branch`` (issue-517) is a handoff record's spec branch, used only when
        the event names no pull request head — a PR's own branch always wins.
        The caller has already checked it against ``the-loop/`` and
        ``git check-ref-format``.
        """
        if self.workspace is None:
            return self.config.spawn_workdir
        target = self._repo_target(routed.payload)
        if target is None:
            logger.warning(
                "workspace enabled but %s carries no repository; using spawnWorkdir",
                work_item.ref,
            )
            return self.config.spawn_workdir
        branch = _pr_head_ref(routed) or branch
        checkout = self.workspace.prepare(
            target,
            work_item.slug,
            branch=branch,
            require_branch=require_branch,
            timeout=self.config.dispatch_timeout_seconds,
        )
        eventlog.emit(
            "workspace.prepared",
            work_item=work_item.ref,
            strategy=self.workspace.strategy,
            checkout=str(checkout),
            branch=branch or None,
        )
        return str(checkout)

    def _cleanup_workspace(self, session: Session, payload: dict) -> bool:
        """Remove a work item's worktree when its session ends (best-effort).

        Returns whether a checkout was actually removed — advisory as ever (a
        git failure is warned about, never raised), but now *reported*, because
        a reset has to tell the operator that uncommitted work went with it.
        """
        if self.workspace is None or self.config.workspace.keep_checkout_on_close:
            return False
        target = self._repo_target(payload)
        if target is None:
            return False
        try:
            removed = self.workspace.cleanup(
                target,
                session.work_item.slug,
                timeout=self.config.dispatch_timeout_seconds,
            )
        except WorkspaceError as exc:  # cleanup is advisory — never break close
            logger.warning(
                "workspace cleanup for %s failed: %s", session.work_item.ref, exc
            )
            return False
        if removed:
            logger.info("cleaned workspace for %s", session.work_item.ref)
            eventlog.emit(
                "workspace.cleaned",
                work_item=session.work_item.ref,
                strategy=self.workspace.strategy,
            )
        return bool(removed)

    def _render_prompt(
        self,
        routed: RoutedEvent,
        work_item: WorkItemRef,
        template: Template,
        graph_context: str = "",
    ) -> str:
        repository = (routed.payload.get("repository") or {}).get("full_name", "")
        # Where the event came from (issue-475): a Jira event names no GitHub
        # repository, so the line carries the work item's origin repository.
        on_jira = event_provider(routed) == "jira"
        if on_jira and not repository:
            from ..sessions.refs import origin_repository

            try:
                repository = origin_repository(work_item, self.cli_config)
            except UnknownJiraProject:
                repository = "-"
        directive = self.config.interaction.directive
        rendered = template.safe_substitute(
            event_source="Jira" if on_jira else "GitHub webhook",
            event_origin="Jira" if on_jira else "GitHub",
            work_item=work_item.ref,
            event=routed.event,
            action=routed.action or "-",
            repository=repository,
            delivery_id=routed.delivery_id or "-",
            payload_excerpt=event_excerpt(routed.event, routed.payload),
            interaction_directive=directive,
            graph_context=graph_context,
        )
        # A template that never declared the placeholder would drop the rule in
        # silence — safe_substitute does not complain (issue-134).
        rendered = apply_directive(rendered, template.template, directive)
        # The files the event's comment or body attached (issue-416), fetched
        # and named AFTER the template — outside the excerpt's JSON, outside the
        # template's own placeholders — so a custom promptTemplate that never
        # heard of attachments still carries them, and an event with none
        # renders byte-identically to before.
        # A failing check's CI section (issue-462) goes last, for the same reason.
        return rendered + self._attachments_section(routed, work_item) + routed.ci_note

    def _attachments_section(self, routed: RoutedEvent, work_item: WorkItemRef) -> str:
        """The Attachments section for the asset URLs in the event's bodies — the
        comment's, the review's, the issue's, the pull request's — or the empty
        string when there are none (issue-416 R4). Best-effort by contract: a
        failure to fetch is a line naming the URL, never a failed delivery."""
        from ..ghhost import github_host
        from .. import ghhost
        from ..channels import attachments

        payload = routed.payload or {}
        bodies: List[str] = []
        for container in ("comment", "review", "issue", "pull_request"):
            body = (payload.get(container) or {}).get("body")
            if isinstance(body, str) and body:
                bodies.append(body)
        if not bodies:
            return ""
        hosts: List[str] = []
        try:
            host = github_host(self.cli_config)
        except Exception:  # noqa: BLE001 — a host resolver is a nicety here
            host = ghhost.DEFAULT_GITHUB_HOST
        if host and host != ghhost.DEFAULT_GITHUB_HOST:
            hosts.append(host)
        urls = attachments.github_attachment_urls("\n".join(bodies), hosts=hosts)
        if not urls:
            return ""
        try:
            dest = (
                Path(layout_from_config(self.cli_config or {}).attachments_dir)
                / work_item.slug
            )
            attached = attachments.github_attachments(
                urls, token=self._github_token(), dest_dir=dest, hosts=hosts
            )
        except Exception as exc:  # noqa: BLE001 — never a failed delivery
            logger.warning(
                "attachments for %s not fetched: %s", work_item.ref, type(exc).__name__
            )
            return ""
        eventlog.emit(
            "dispatch.attachments",
            work_item=work_item.ref,
            gh_event=routed.event,
            count=len(attached),
            fetched=sum(1 for a in attached if a.path),
        )
        return "\n" + attachments.render_section(attached) + "\n"

    def _github_token(self) -> str:
        """The daemon's own GitHub credential for an asset fetch: the first set
        variable of ``integrations.github.api.tokenEnv`` (default ``GH_TOKEN``,
        then ``GITHUB_TOKEN``), else nothing — an anonymous fetch serves a public
        repository's asset and is refused for a private one, which the section
        then says."""
        api = (
            ((self.cli_config or {}).get("integrations") or {}).get("github") or {}
        ).get("api") or {}
        names = api.get("tokenEnv") or ["GH_TOKEN", "GITHUB_TOKEN"]
        if isinstance(names, str):
            names = [names]
        for name in names:
            value = os.environ.get(str(name)) or ""
            if value:
                return value
        return ""

    # -- lifecycle ----------------------------------------------------------------

    def stop(self, timeout: float = 10.0) -> List[str]:
        """Drain: signal every worker and join (used by tests and shutdown).

        Returns the delivery ids of events that were still **queued** when the
        join gave up — events this process accepted and will never deliver
        (issue-159) — together with the events whose deferred intake was not
        finished and the events whose worker was still waiting for its item's
        lock (issue-566). They used to be dropped on the floor, which mattered on the
        poll path: the poller counts an attempt when it enqueues and reads the
        outcome on a later cycle, so an abandoned event silently spent one of
        its ``polling.maxRetries``. Reporting them lets the poller hand that
        budget back (:meth:`the_loop.poller.Poller.release_abandoned`).

        The sentinel goes at the *tail* of each queue, so a graceful stop still
        delivers everything already queued; only what the timeout cuts off is
        reported here. Callers that do not care ignore the return value.
        """
        # The closing sweeper (issue-405 P2) goes first; a closure it still holds
        # is left unfinished on purpose — see `_PendingClose`.
        self._sweeper_stop.set()
        sweeper = self._sweeper
        if sweeper is not None and sweeper.is_alive():
            sweeper.join(timeout=timeout)
        # The deferred intakes (issue-566) go first: what they let through is
        # queued for the workers below, so a graceful stop finishes them too.
        with self._lock:
            intakes = list(self._intake_threads.values())
        for intake in intakes:
            intake.join(timeout=timeout)
        abandoned: List[str] = []
        with self._lock:
            # From here nothing that is reported is done: an intake thread
            # still checking, and a worker still waiting for its item's lock,
            # both look at `_stopping` before they act.
            self._stopping.set()
            unfinished = [
                routed for backlog in self._intake.values() for routed in backlog
            ] + list(self._lock_waiting.values())
            for backlog in self._intake.values():
                backlog.clear()
            items = list(self._workers.items())
        for key, _ in items:
            self._queues[key].put(None)
        for _, worker in items:
            worker.join(timeout=timeout)
        with self._lock:
            # Events a worker turned away while it was joined: it met a held
            # lock after `_stopping` was set.
            unfinished += self._turned_away or []
            self._turned_away = None
        for routed in unfinished:
            if routed.delivery_id and routed.delivery_id not in abandoned:
                abandoned.append(routed.delivery_id)
        for key, _ in items:
            queue_ = self._queues[key]
            while True:
                try:
                    pending = queue_.get_nowait()
                except queue.Empty:
                    break
                if pending is None:  # the stop sentinel, not an event
                    continue
                routed, _spawn = pending
                if routed.delivery_id:
                    abandoned.append(routed.delivery_id)
        if abandoned:
            logger.warning(
                "shut down with %d event(s) still queued; they were not "
                "delivered and will be retried by the next start: %s",
                len(abandoned),
                ", ".join(abandoned),
            )
            eventlog.emit(
                "dispatch.abandoned",
                level="warning",
                count=len(abandoned),
                delivery_ids=abandoned,
            )
        return abandoned
