"""The poller's run loop, out from under the removed ``poll`` command (issue-228).

``the-loop poll start`` used to be both the operator surface and the only
implementation of "run the poller". issue-228 removes the command — the operator
surface is now ``the-loop start|stop|status|restart``, composed per the CLI
config's ``enabled`` flags — so the run loop itself lives here, where
:mod:`the_loop.daemon_entry` (what the control plane and ``the-loop start``
spawn, and the cron/systemd foreground form) drives it directly.

What ran is unchanged (issue-34/63/159/191): the single-instance ``RunLock``
that doubles as the pidfile, the dependency checks, the heartbeat written
before the first cycle, config hot-reload per cycle, and the same
router/dispatcher/registry stack the webhook receiver uses. What is gone is the
detach machinery (``--daemon``'s double-fork + ready handshake): every remaining
detached start is a ``Popen(start_new_session=True)`` with the logfile on fds
1/2, and ``the-loop start`` proves liveness by waiting for this lock instead
(decision-084).

Spec: docs/specs/issue-228/design.md §D2.
"""

from __future__ import annotations

import logging
import signal
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, List, Mapping, Optional, Sequence

from .. import cli_config, eventlog, lifecycle, strings
from ..authz import resolve_authorized_users
from ..channels.publishers import comment_publisher
from ..ghhost import github_host
from ..pollclocks import PollClockStore
from ..runlock import RunLock
from ..state import StateLayout, layout_from_config, legacy_layout
from ..workitem import WorkItemStore

if TYPE_CHECKING:  # pragma: no cover
    from .base import PollProvider

logger = logging.getLogger("the-loop.poll")

_DEFAULTS = {
    "intervalSeconds": 60,
    "maxRetries": 3,
}


@dataclass
class PollerOptions:
    """Everything :func:`run` needs, resolved from the CLI config."""

    interval: int
    max_retries: int
    state_dir: str
    pidfile: str
    status_file: str
    once: bool = False
    #: Where this machine's poll clocks go (issue-382). Empty means "beside the
    #: portable directory", which is where :class:`~the_loop.state.StateLayout`
    #: puts them — the one case that matters is a `state_dir` pointed somewhere
    #: unusual, where the clocks must follow the records they date.
    clock_file: str = ""


def _config_path() -> Path:
    """Resolved per call, never cached at import: a ``--config`` override set by
    :mod:`the_loop.cli`'s pre-scan (or a test's env var) must always win."""
    return cli_config.default_cli_config_path()


def _load_polling_config() -> dict:
    """Best-effort read of ``polling`` from the CLI config (or ``{}``)."""
    return cli_config.load_cli_config(_config_path(), strict=False).get("polling") or {}


def _build_providers(
    data: Mapping[str, Any], *, default_labels: Sequence[str]
) -> "List[PollProvider]":
    """Every source in the CLI config ``data``, bound to the resolved host (issue-331)
    and to the instance's declared repositories (issue-348).

    The one loaded config answers all three questions: what to poll (the top-level
    ``repositories`` — the same list that bounds the webhook receiver), how to poll it
    (``polling.sources``: provider, labels, monitor), and where a bare
    ``OWNER/REPO`` is — ``ghhost.github_host`` over that same mapping and ``$GH_HOST``,
    with no checkout to consult: a daemon runs outside any. The pre-flight, the first
    plan and every hot reload come through here, so an edit to ``repositories`` takes
    effect exactly as an edit to ``polling.sources[].repos`` did. Raises
    :class:`ProviderError` as ``build_provider`` does.

    Each entry is passed as the operator **declared** it, not normalized: what reaches
    the listing stays their own grammar (issue-311). ``integrations.github.api`` —
    where the token is (issue-442) — travels with them.
    """
    from ..ghapi import GitHubApiConfig
    from ..repos import declared_repositories
    from . import PollConfig, build_provider

    default_host = github_host(data)
    repositories = [entry.declared for entry in declared_repositories(data)]
    api = GitHubApiConfig.from_cli_config(data)
    return [
        build_provider(
            source,
            default_labels=default_labels,
            default_host=default_host,
            repositories=repositories,
            api=api,
            # The whole document (issue-475): a jira source reads its site,
            # projects and credential names from `integrations.jira`.
            config=data,
        )
        for source in PollConfig.from_mapping(data.get("polling") or {}).sources
    ]


def _state_layout() -> StateLayout:
    """``state.root`` from the CLI config — the root of everything generated."""
    return layout_from_config(cli_config.load_cli_config(_config_path()))


def default_options(once: bool = False) -> PollerOptions:
    """The options the removed ``poll start`` parser would have defaulted to."""
    layout = _state_layout()
    polling = _load_polling_config()
    return PollerOptions(
        interval=int(polling.get("intervalSeconds") or _DEFAULTS["intervalSeconds"]),
        max_retries=int(polling.get("maxRetries") or _DEFAULTS["maxRetries"]),
        state_dir=str(layout.portable_dir),
        pidfile=str(layout.poll_pidfile),
        status_file=str(layout.poll_status),
        once=once,
        clock_file=str(layout.poll_clocks),
    )


def _build_dispatcher(
    routing_map: Optional[dict],
    layout: Optional[StateLayout] = None,
    cli_config_getter: Optional[Callable[[], dict]] = None,
):
    """Compose the same registry + adapters + dispatcher the receiver uses.

    ``cli_config_getter`` is where the dispatcher's conversation opener
    (issue-317) reads the CLI config from, per call: the daemon leaves it unset
    and the file at the resolved path is read; the core facade passes the config
    it was handed, so a caller's explicit config is never overruled by disk.
    """
    from ..channels.publishers import conversation_opener, lifecycle_publisher
    from ..harness import build_adapters
    from ..sessions import SessionRegistry
    from ..webhook.dispatcher import Dispatcher, RoutingConfig

    from ..modelchoice import launch_args

    routing = RoutingConfig.from_mapping(routing_map or {}, layout or _state_layout())
    getter = cli_config_getter or (lambda: cli_config.load_cli_config(_config_path()))
    whole = getter() or {}
    dispatcher = Dispatcher(
        registry=SessionRegistry(routing.registry_dir),
        # Launched on the resolved launch arguments — `harnesses[].args`, else the
        # deprecated `routing.harnessArgs` — through the one resolver every
        # builder uses (issue-377). Until then this read the deprecated key alone,
        # so an operator who had moved to the new home got bare sessions.
        adapters=build_adapters(
            launch_args(whole, routing.harness_args),
            routing.harness_trust,
            routing.harness_plugins,
        ),
        config=routing,
        opener=conversation_opener(getter),
        # The lifecycle (issue-378): a closure is announced on every channel.
        lifecycle=lifecycle_publisher(getter),
        # The three top-level choice sections (issue-358) — see the receiver's
        # copy of this call: the poller composes the same dispatcher, so a work
        # item's model resolves identically whichever ingress found it.
        cli_config=whole,
    )
    return dispatcher, routing


def age(timestamp: str) -> str:
    """``timestamp`` as "how long ago", or ``""`` when it cannot be read.

    Rendered beside the timestamp rather than instead of it: the absolute time is
    what an operator correlates with the log, and the relative one is what
    answers "is it stuck?" at a glance.
    """
    try:
        then = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except (TypeError, ValueError):
        return ""
    seconds = int((datetime.now(timezone.utc) - then).total_seconds())
    if seconds < 0:
        return strings.t("poller.daemon.age.future")
    if seconds < 60:
        return strings.t("poller.daemon.age.seconds", n=seconds)
    if seconds < 3600:
        return strings.t("poller.daemon.age.minutes", n=seconds // 60)
    if seconds < 86400:
        return strings.t("poller.daemon.age.hours", n=seconds // 3600)
    return strings.t("poller.daemon.age.days", n=seconds // 86400)


def describe_cycle(counters: dict) -> str:
    """The last cycle's counters as one line, mentioning only what happened."""
    parts = [
        strings.t("poller.daemon.cycle.items", n=int(counters.get("itemsSeen") or 0)),
        strings.t("poller.daemon.cycle.spawns", n=int(counters.get("spawns") or 0)),
        strings.t(
            "poller.daemon.cycle.comments-forwarded",
            n=int(counters.get("commentsForwarded") or 0),
        ),
    ]
    for key, label in (
        ("closures", lambda n: strings.t("poller.daemon.cycle.closures", n=n)),
        ("failures", lambda n: strings.t("poller.daemon.cycle.failures", n=n)),
        ("errors", lambda n: strings.t("poller.daemon.cycle.errors", n=n)),
    ):
        value = int(counters.get(key) or 0)
        if value:
            parts.append(label(value))
    if counters.get("interrupted"):
        parts.append(strings.t("poller.daemon.cycle.interrupted"))
    return ", ".join(parts)


def heartbeat_lines(beat, running: bool) -> list:
    """The poller's progress as lines of text, for ``the-loop status``.

    Enrichment only (issue-191): an absent heartbeat loses these lines and
    nothing more — liveness is the lock, reported by the caller.
    """
    if beat is None:
        return [strings.t("poller.daemon.heartbeat.none")]
    lines = []
    if beat.started_at:
        lines.append(
            strings.t(
                "poller.daemon.heartbeat.started",
                started_at=beat.started_at,
                age=age(beat.started_at),
            )
        )
    if not beat.last_cycle_at:
        lines.append(strings.t("poller.daemon.heartbeat.no-cycle"))
        return lines
    suffix = "" if running else strings.t("poller.daemon.heartbeat.stopped-suffix")
    lines.append(
        strings.t(
            "poller.daemon.heartbeat.last-cycle",
            at=beat.last_cycle_at,
            age=age(beat.last_cycle_at),
            suffix=suffix,
            cycle=describe_cycle(beat.last_cycle),
        )
    )
    lines.extend(degraded_lines(beat.last_cycle))
    return lines


def degraded_lines(counters: dict) -> list:
    """One ``degraded:`` line per scope the last cycle could not poll (issue-315).

    A repository that could not be listed used to be a bare ``1 error(s)`` on
    the line above — and when it took the whole source down with it, nothing
    said that zero repositories were being polled. Each failed scope is named
    with its error and whether it is retried; each skipped scope with the
    standing reason; and a cycle in which no scope answered says so in words.
    """
    failed = [s for s in (counters.get("scopesFailed") or []) if isinstance(s, dict)]
    skipped = [s for s in (counters.get("scopesSkipped") or []) if isinstance(s, dict)]
    lines = []
    if (failed or skipped) and not int(counters.get("scopesPolled") or 0):
        lines.append(strings.t("poller.daemon.degraded.nothing-polled"))
    for entry in failed:
        how = (
            strings.t("poller.daemon.degraded.permanent")
            if entry.get("permanent")
            else strings.t("poller.daemon.degraded.retried")
        )
        lines.append(
            strings.t(
                "poller.daemon.degraded.listing-failed",
                scope=entry.get("scope"),
                how=how,
                error=entry.get("error"),
            )
        )
    for entry in skipped:
        lines.append(
            strings.t(
                "poller.daemon.degraded.skipped",
                scope=entry.get("scope"),
                error=entry.get("error"),
            )
        )
    return lines


def _clear_stale_pidfile(pidfile: Path) -> None:
    """Remove a pidfile no live poller holds, and say so (issue-191, R3.2).

    ``flock`` already makes a stale pidfile harmless — it is simply
    *unlocked*, so the next start takes it — but leaving it there means every
    `ps`/`cat` cross-check an operator does answers with a dead pid. Removing
    it is safe against the one race it has: a poller taking the lock between
    the probe and the unlink gets its file removed from under it, and
    :meth:`RunLock._open_locked` detects exactly that (a stale inode) and
    retries.
    """
    if not pidfile.is_file():
        return
    lock = RunLock(pidfile, name="poller")
    if lock.is_held():
        return
    holder = lock.holder()
    try:
        pidfile.unlink()
    except OSError:  # someone else got there first — nothing to clean up
        return
    logger.info(
        "removed a stale pidfile %s (pid %s is not running)",
        pidfile,
        holder or "unknown",
    )


def run(
    options: Optional[PollerOptions] = None,
    stop_event: Optional[threading.Event] = None,
    install_signal_handlers: bool = True,
) -> int:
    """Run the poller in this process until stopped (or once, under cron).

    The one startup sequence every path converges on (NFR1): lock acquisition,
    dependency checks, heartbeat, hot reload, the run loop.

    ``stop_event``/``install_signal_handlers`` exist for the **hosted** form
    (issue-231): the control-plane service runs this loop on a background
    thread, where installing signal handlers is impossible (POSIX allows them
    on the main thread only) and shutdown arrives as an event set by the
    service's lifespan instead of a signal.
    """
    options = options or default_options()
    # A no-op when the hosting process (uvicorn, issue-231) configured logging.
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    eventlog.configure_from_file("poll")
    # The operator's lifecycle hooks load once, here, and a declaration that
    # cannot load stops the daemon (issue-344, R3.6) — the same posture as an
    # unknown poll provider below: refuse to run rather than run without a gate.
    try:
        lifecycle.configure_from_file()
    except Exception as exc:  # noqa: BLE001 — every load failure is fatal here
        logger.error("lifecycle hooks: %s", exc)
        return 1

    # Config validation happens BEFORE the lock. `the-loop start` proves a
    # daemon started by seeing its lock held, so a poller doomed by its own
    # config (an unknown provider) must exit without ever holding it —
    # transiently taking the lock and dying during validation reads as a
    # successful start to a caller that samples at the wrong moment. This
    # pre-flight is pure (parse + construct, nothing touched), so it does not
    # loosen the lock-first rule below, which exists to fence *side effects*.
    from . import ProviderError

    try:
        _build_providers(
            cli_config.load_cli_config(_config_path(), strict=False),
            default_labels=(),
        )
    except ProviderError as exc:
        logger.error("%s", exc)
        return 1

    _clear_stale_pidfile(Path(options.pidfile))

    # At most one poller per state root (issue-159). Taken BEFORE anything
    # else is built: a second poller must not get as far as checking
    # dependencies or binding the ttyd web terminal, and above all must not
    # touch the ledger — two pollers reading a work-item record on first
    # touch and writing it back later interleave read-modify-write and
    # re-forward each other's comments, which is exactly what makes a
    # restart observable. `--once` takes it too, so two overlapping cron
    # invocations cannot interleave either. The lock IS the pidfile, so
    # "who is running" and "how do I signal them" cannot disagree.
    lock = RunLock(options.pidfile, name="poller")
    try:
        acquired = lock.acquire()
    except OSError as exc:
        logger.error("cannot use the poller lockfile %s: %s", options.pidfile, exc)
        return 1
    if not acquired:
        holder = lock.holder()
        logger.error(
            "another poller is already running (pid %s, pidfile %s); not "
            "starting a second one against the same state — stop it first "
            "with `the-loop stop`",
            holder or "unknown",
            options.pidfile,
        )
        eventlog.emit(
            "poller.blocked",
            level="error",
            pidfile=str(options.pidfile),
            holder=holder or None,
        )
        return 1
    try:
        return _run_locked(
            options,
            stop_event=stop_event,
            install_signal_handlers=install_signal_handlers,
        )
    finally:
        lock.release()


def _run_locked(
    options: PollerOptions,
    stop_event: Optional[threading.Event] = None,
    install_signal_handlers: bool = True,
) -> int:
    """The poll run itself, with the single-instance lock already held."""
    from . import (
        PollConfig,
        Poller,
        PollHeartbeat,
        PollPlan,
        PollState,
        ProviderError,
        Reloader,
    )

    from ..webhook.router import jira_linkage
    from .github import GitHubPollProvider

    dispatcher, routing = _build_dispatcher(
        cli_config.load_routing_config(_config_path())
    )
    # Before the first poll (issue-566, R7.3): every work item this instance
    # holds a session for is checked against its ownership comment, read in
    # full. An item another instance took while this machine was away is stood
    # down here, before any event can reach it. Never raises: an item whose
    # ownership cannot be read is simply not acted on until a check succeeds.
    dispatcher.ownership.check_all()

    # Rebuilds the mutable plan (providers + interval) from the config file.
    # Used once for the initial plan and again by the Reloader on each edit,
    # so a hot reload and a cold start go through exactly the same code.
    def build_plan() -> PollPlan:
        data = cli_config.load_cli_config(_config_path(), strict=False)
        cfg = PollConfig.from_mapping(data.get("polling") or {})
        providers = _build_providers(data, default_labels=routing.auto_execute_labels)
        # A polled PR naming a registered Jira key routes to it (issue-475, §C9).
        linkage = jira_linkage(data, dispatcher.registry)
        for provider in providers:
            if isinstance(provider, GitHubPollProvider):
                provider.jira_linkage = linkage
        return PollPlan(
            providers=providers, interval_seconds=cfg.interval_seconds, ci=cfg.ci
        )

    try:
        plan = build_plan()
    except ProviderError as exc:
        logger.error("%s", exc)
        return 1
    if not plan.providers:
        logger.error(
            "no polling sources configured — add entries under "
            f"polling.sources in the CLI config ({_config_path()}, e.g. "
            "provider: github)"
        )
        return 1

    from ..runner import check_dependencies, start_web_terminal, stop_web_terminal

    missing = [line for p in plan.providers for line in p.check_dependencies()]
    missing += check_dependencies(routing.web_terminal.enabled)
    if missing:
        for line in missing:
            logger.error(line)
        return 1

    web_proc = None
    if routing.web_terminal.enabled:
        web_proc = start_web_terminal(routing.web_terminal)

    config = PollConfig.from_mapping(_load_polling_config())
    config.interval_seconds = options.interval  # option overrides until a config edit
    config.max_retries = max(1, int(options.max_retries))
    authorized = resolve_authorized_users(routing.authorized_users)
    if not authorized:
        logger.warning(
            "no authorizedUsers configured — the poller will act on NO items "
            "or comments until you set routing.authorizedUsers in the CLI "
            "config (prompt-injection guard)"
        )
    # The heartbeat is written before the first cycle too, so `the-loop status`
    # can answer "started, no cycle yet" rather than "never ran" during the
    # first interval.
    heartbeat = PollHeartbeat(
        options.status_file or _state_layout().poll_status,
        interval_seconds=config.interval_seconds,
    )
    heartbeat.record(None)
    poller = Poller(
        providers=plan.providers,
        registry=dispatcher.registry,
        dispatcher=dispatcher,
        config=config,
        state=PollState(
            WorkItemStore(options.state_dir, legacy=legacy_layout(_state_layout())),
            clocks=PollClockStore(options.clock_file) if options.clock_file else None,
        ),
        reloader=Reloader(_config_path(), build_plan),
        authorized_users=authorized,
        heartbeat=lambda summary: heartbeat.record(
            summary, interval_seconds=config.interval_seconds
        ),
        # The bus (issue-309): accepted and agent comments go to the subscribed
        # channels. Reads the config per call, so a reload is honoured.
        publisher=comment_publisher(lambda: cli_config.load_cli_config(_config_path())),
    )
    providers = plan.providers

    stop_event = stop_event if stop_event is not None else threading.Event()

    # Self-diagnosis (issue-242, opt-in): a background scanner over the event
    # log, bounded by this daemon's lifetime. None unless the operator enabled it.
    from ..core import selfdiagnosis

    selfdiagnosis.start_watcher(cli_config.load_cli_config(_config_path()), stop_event)

    # Channel replies (issue-245, opt-in): a background reader over the bound
    # Slack threads, bounded by this daemon's lifetime. None unless the
    # operator enabled channels.slack with read.mode: poll.
    from ..channels import watcher as channels_watcher

    channels_watcher.start_watcher(
        cli_config.load_cli_config(_config_path()), stop_event
    )

    # The outbox (issue-409, opt-in with channels): the events no channel
    # accepted, re-posted until one does. Either daemon may be the only one a
    # deployment runs, so both drain; a cycle claims its entries under the
    # file's lock, so two drainers never post the same one twice.
    from ..channels import outbox as channels_outbox

    channels_outbox.start_drainer(
        cli_config.load_cli_config(_config_path()), stop_event
    )

    if install_signal_handlers:

        def _shutdown(signum, _frame):
            logger.info("received signal %s, stopping poller", signum)
            stop_event.set()

        signal.signal(signal.SIGTERM, _shutdown)
        signal.signal(signal.SIGINT, _shutdown)

    logger.info(
        "poll: %s every %ss (spawnOnUnmatched=%s, labels=%s, state=%s)",
        "; ".join(p.describe() for p in providers),
        config.interval_seconds,
        routing.spawn_on_unmatched,
        routing.auto_execute_labels,
        options.state_dir,
    )
    if routing.control.enabled and routing.control.require_start_command:
        logger.info(
            "a labelled work item is armed, not started: an authorized user "
            "starts it by commenting %r (or running `the-loop sessions "
            "start`) — set routing.control.requireStartCommand: false for "
            "the pre-issue-106 label-alone behaviour",
            routing.control.keyword("start"),
        )
    eventlog.emit(
        "poller.started",
        interval_seconds=config.interval_seconds,
        sources=[p.describe() for p in providers],
        once=options.once,
    )
    try:
        poller.run(once=options.once, stop_event=stop_event)
    finally:
        # Whatever the dispatcher could not deliver before it shut down had
        # an attempt spent on it that never reached a session; hand that
        # budget back so restarting does not accumulate toward
        # `polling.maxRetries` (issue-159). The pidfile goes with the lock,
        # released by the caller.
        poller.release_abandoned(dispatcher.stop())
        stop_web_terminal(web_proc)
        eventlog.emit("poller.stopped")
    return 0
