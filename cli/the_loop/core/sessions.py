"""Core capability: sessions — the work-item ↔ harness-session registry (issue-161).

This module owns the **whole** session surface, reads and control verbs alike.
The control logic (apply locally → record on the portable record → report on
the ticket) lives here rather than in the CLI command: the CLI, the HTTP API
and the MCP tools all reach it through this one implementation, which is what
R1.1–R1.4 ask for. Nothing here shells out to the-loop's own CLI.

Output discipline: core never prints. Each verb returns the human-readable
lines it would have printed as ``messages`` (each tagged ``out`` or ``err``)
plus the exit code the CLI should use, so the command layer stays a renderer
and the API/MCP surfaces get the same words.
"""

from __future__ import annotations

import getpass
import json
import logging
import os
import re
import shutil
import unicodedata
import uuid
from collections import deque
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

from .. import cli_config, durations, envstate, eventlog, lifecycle, prompts
from .. import ownership_local, strings
from ..authz import mark_self_authored
from ..cleanup import SESSION, TMUX, WORKSPACE
from ..comments import post_issue_comment, post_issue_comment_with_url
from ..control import (
    CLEANUP,
    PAUSE,
    RESUME,
    START,
    STOP,
    ControlConfig,
    ControlStore,
    command_comment,
)
from ..harness import ClaudeCodeAdapter, CodexAdapter, CursorAgentAdapter
from ..harness.base import UnsupportedRunnerError
from ..codex_support import native_session_id, rollout_path, transcript_entry
from ..instance import INSTANCE_LOCKED, LOCKED, InstanceConfig
from ..runner import TmuxRunner
from ..sessions.refs import origin_repository
from ..sessions.registry import RegistryError, Session, SessionRegistry
from ..state import layout_from_config, legacy_layout
from ..webhook.dispatcher import SETTLED_START_GATE, TmuxConfig
from ..webhook.router import RoutedEvent
from ..watchconfig import AsksConfig, WatchdogConfig
from ..workitem import WorkItemRef
from . import sessionstate

logger = logging.getLogger("the-loop.core.sessions")

CONTROL_VERBS = (START, PAUSE, RESUME, STOP, CLEANUP)

#: The harness CLIs a registration may name, and the binary each one needs.
HARNESS_BINARIES = {
    "claude": ClaudeCodeAdapter.default_binary,
    "codex": CodexAdapter.default_binary,
    "cursor": CursorAgentAdapter.default_binary,
}


def _layout(config: Optional[dict] = None):
    return layout_from_config(config or {})


def _routing(config: Optional[dict]) -> dict:
    """``routing`` out of the config this call was given, not off disk.

    Core is handed the operator's config by whichever surface called it, so
    re-reading the file here would let a caller's explicit config be silently
    overruled by whatever the default path happens to hold — and would make the
    facade unable to serve two configurations in one process.
    """
    if config:
        return (config.get("routing") or {}) if isinstance(config, dict) else {}
    return cli_config.load_routing_config()


def _registry_dir(config: Optional[dict], override: str = "") -> str:
    if override:
        return override
    return str(_routing(config).get("registryDir") or _layout(config).local_dir)


def _control_store(config: Optional[dict], portable_dir: str = "") -> ControlStore:
    layout = _layout(config)
    return ControlStore(
        portable_dir or layout.portable_dir, legacy=legacy_layout(layout)
    )


def _tmux_config(config: Optional[dict] = None) -> TmuxConfig:
    """``routing.tmux`` — retention/termination policy (issue-86, issue-94)."""
    return TmuxConfig.from_mapping(_routing(config).get("tmux") or {})


def _control_config(config: Optional[dict] = None) -> ControlConfig:
    routing = _routing(config)
    # The declared graphs too (issue-343): the operator's own command words and
    # the loops they select, as the dispatcher parses them.
    graphs = (config or {}).get("graphs")
    return ControlConfig.from_mapping(
        routing.get("control") or {},
        graphs=graphs if graphs is not None else routing.get("_graphs"),
    )


def _instance(config: Optional[dict]) -> InstanceConfig:
    """This instance's identity (issue-322), read as the dispatcher reads it."""
    from .instance import instance_config

    return (
        instance_config(config)
        if config
        else InstanceConfig.from_mapping(_routing(config).get("_instance") or {})
    )


def _local_actor() -> str:
    """Who invoked this — recorded for the audit trail, never trusted as auth."""
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 — no controlling user (container/cron)
        return ""


def _dispatcher_for(config: Optional[dict], registry_dir: str, portable_dir: str):
    """The daemon's own dispatcher, pointed at the dirs this call names."""
    from ..poller.daemon import _build_dispatcher

    routing = dict(_routing(config))
    routing["registryDir"] = registry_dir
    # The config this call was given, never the default path (the `_routing`
    # rule): the opener (issue-317) reads it per call through the getter.
    dispatcher, resolved = _build_dispatcher(
        routing,
        _layout(config),
        cli_config_getter=(lambda: dict(config)) if config else None,
    )
    dispatcher.control_store = _control_store(config, portable_dir)
    return dispatcher, resolved


# -- refusing a verb for an item this instance does not own -------------------------
#
# Two checks. The local record refuses a saved or stood-down item at no cost.
# For the verbs that make a session act (reply, restart, start, resume) the
# ownership guard then reads the ticket, because the local record of an
# instance that has seen no event since another one took the item still says
# "owner".


class OwnershipRefusal(ValueError):
    """A verb refused because this instance saved the item, or stood down from it.

    A ``ValueError`` on purpose: it travels the road the other refusals travel
    — a 400 from the API, an error from the MCP tool, a non-zero exit from the
    CLI — and ``checkpoint resume`` on this instance is the one way to end it
    (R5.4, R5.5, R7.6).
    """

    def __init__(
        self,
        message: str,
        record: ownership_local.OwnershipRecord,
        *,
        standing: str = "",
    ) -> None:
        super().__init__(message)
        #: ``saved`` or ``stood-down``; or, for a refusal the ticket could not
        #: settle, why: ``ownership-unreadable`` or ``item-busy``.
        self.standing = standing or record.standing
        self.owner = record.owner
        self.since = record.changed_at


#: The refusal of a verb whose ownership check could not be made.
UNCONFIRMED = "ownership-unreadable"
#: The refusal of a verb while another operation holds the item's lock.
BUSY = "item-busy"

#: How long an operator's verb waits for a work item's lock. `checkpoint save`
#: holds it for its whole run; the operator is told, not kept waiting.
VERB_LOCK_WAIT_SECONDS = 10.0


def _ownership_hold(
    registry: SessionRegistry, work_item: WorkItemRef
) -> Optional[Tuple[WorkItemRef, ownership_local.OwnershipRecord]]:
    """The item and its local record when this instance is silent for it.

    Decided from the local record alone, as the guard decides it: no ticket is
    read. A pull request's ref is held with the work item whose record carries
    it, because the standing is the item's.
    """
    owning = registry.record_owning(work_item)
    item = owning.work_item if owning is not None else work_item
    record = ownership_local.load(registry, item)
    if record.standing in (ownership_local.SAVED, ownership_local.STOOD_DOWN):
        return (item, record)
    return None


def _hold_reason(item: WorkItemRef, record: ownership_local.OwnershipRecord) -> str:
    """Why the item is held, and the verb that takes it up again."""
    if record.standing == ownership_local.SAVED:
        return strings.t(
            "core.sessions.ownership.saved", ref=item.ref, time=record.changed_at
        )
    return strings.t(
        "core.sessions.ownership.stood-down", ref=item.ref, owner=record.owner
    )


def _refuse_held(registry: SessionRegistry, work_item: WorkItemRef) -> None:
    """Raise :class:`OwnershipRefusal` for a saved or stood-down item."""
    hold = _ownership_hold(registry, work_item)
    if hold is not None:
        raise OwnershipRefusal(_hold_reason(*hold), hold[1])


@contextmanager
def _confirmed_owner(
    registry: SessionRegistry,
    work_item: WorkItemRef,
    config: Optional[dict],
    *,
    hold: bool = True,
) -> Iterator[None]:
    """Run the body holding the item's lock, once the ticket confirmed that
    this instance owns the item; raise :class:`OwnershipRefusal` otherwise.

    The ownership guard's own check (the known comment and what changed since:
    a normal read, not a full one), made as the daemon makes it before an
    event: finding another instance's name stands this one down — the record
    is written and the item's sessions are paused — and nothing is written to
    the ticket. A lease that cannot be read, or a lock that is not free in
    time, refuses too: the verb pastes or relaunches, so it fails closed.

    ``hold=False`` releases the lock before the body: for a body that hands
    the act to another thread which takes the lock itself (a session start
    goes through the dispatcher's worker, which checks ownership again under
    the lock). Holding it here would make that thread wait for this one.

    A work item on a ticket system that keeps no ownership comment is not
    checked, and the body runs as it always did.
    """
    from . import ownership_guard

    _refuse_held(registry, work_item)
    owning = registry.record_owning(work_item)
    item = owning.work_item if owning is not None else work_item
    if item.provider not in ownership_guard.LEASE_PROVIDERS:
        yield
        return
    guard = ownership_guard.guard_for(config, registry=registry)
    with guard.acting(
        item, wait=VERB_LOCK_WAIT_SECONDS, settle=False, retry=True
    ) as decision:
        if not decision.act:
            raise _refusal(registry, item, decision)
        if hold:
            yield
            return
    yield


def _refusal(registry: SessionRegistry, item: WorkItemRef, decision: Any) -> ValueError:
    """The refusal for a guard decision that is not "act"."""
    from . import ownership_guard

    record = ownership_local.load(registry, item)
    if decision.busy:
        return OwnershipRefusal(
            strings.t("core.sessions.ownership.busy", ref=item.ref),
            record,
            standing=BUSY,
        )
    if decision.outcome == ownership_guard.UNREADABLE:
        return OwnershipRefusal(
            strings.t(
                "core.sessions.ownership.unconfirmed",
                ref=item.ref,
                reason=decision.detail or "-",
            ),
            record,
            standing=UNCONFIRMED,
        )
    if decision.outcome == ownership_guard.SAVED_HERE:
        return OwnershipRefusal(
            strings.t(
                "core.sessions.ownership.saved",
                ref=item.ref,
                time=record.changed_at or "-",
            ),
            record,
            standing=ownership_local.SAVED,
        )
    refusal = OwnershipRefusal(
        strings.t(
            "core.sessions.ownership.stood-down",
            ref=item.ref,
            owner=decision.owner or record.owner or "-",
        ),
        record,
        standing=ownership_local.STOOD_DOWN,
    )
    refusal.owner = decision.owner or record.owner
    return refusal


def _ownership_view(
    registry: SessionRegistry, work_item: WorkItemRef
) -> Dict[str, Any]:
    """``{"ownership": …}`` for a held item's listing row; nothing for any other."""
    try:
        record = ownership_local.load(registry, work_item)
    except Exception:  # noqa: BLE001 — a listing never fails on this decoration
        logger.debug("could not read the ownership of %s", work_item, exc_info=True)
        return {}
    if record.standing not in (ownership_local.SAVED, ownership_local.STOOD_DOWN):
        return {}
    return {
        "ownership": {
            "standing": record.standing,
            "owner": record.owner,
            "since": record.changed_at,
        }
    }


# -- reads ---------------------------------------------------------------------


def list_sessions(
    status: Optional[str] = None,
    config: Optional[dict] = None,
    registry_dir: str = "",
    portable_dir: str = "",
    states: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Every registered session, with its last recorded control command.

    Each entry is the registry's own record verbatim (so ``workItem`` is the
    parsed object, as it is on disk) plus two additions: ``ref``, the flat
    string every caller actually keys on, and ``control``, the control record
    or ``None``. Nothing is projected away — the CLI, the API and the MCP tools
    all read one shape, and a field added to a session shows up in all three.

    Each entry also carries ``session``, what the session is doing: the
    object `the-loop check` reports, `not-watched` for a session with no turn
    record. The event log is read once for the whole listing; a caller that
    has read it already passes its ``states``.

    An item this instance saved or stood down from also carries ``ownership``
    (issue-566): the ``standing``, the ``owner`` last read from the ticket and
    ``since``, when the standing was taken. Any other item carries no such key.
    """
    registry = SessionRegistry(_registry_dir(config, registry_dir))
    control = _control_store(config, portable_dir)
    boundary, live_pids = _credential_view(config)
    try:
        from .sessionsurface import Reader, pull_request_refs

        # The pull requests' own sessions are named from the registry that is
        # listed here, which a caller may have pointed somewhere else.
        states = states or Reader(
            config, pull_requests=pull_request_refs(registry.list_sessions())
        )
    except Exception:  # noqa: BLE001 — a listing never fails on this decoration
        logger.debug("could not read the sessions' state", exc_info=True)
        states = None
    sessions = []
    for session in registry.list_sessions(status=status):
        record = control.get(session.work_item)
        target = session.tmux_target
        sessions.append(
            {
                "ref": session.work_item.ref,
                **session.to_dict(),
                **({"session": states.view(session.work_item.ref)} if states else {}),
                "control": record.to_dict() if record else None,
                # issue-533, R7.1: name → fingerprint, only for a live session.
                "credentials": (
                    _held_credentials(boundary, live_pids.get(target, []))
                    if boundary is not None and target
                    else {}
                ),
                **_ownership_view(registry, session.work_item),
            }
        )
    return sessions


def _credential_view(
    config: Optional[dict],
) -> Tuple[Optional[envstate.SessionEnvironment], Mapping[str, List[int]]]:
    """The configured credentials and the live panes, or ``(None, {})`` when no
    credential is configured — so an unconfigured ``list`` reads no process."""
    env_block = (config or {}).get("env")
    if not isinstance(env_block, Mapping) or not env_block.get("sessionCredentials"):
        return (None, {})
    try:
        declared = _declared_environment(config)
        if declared is None or not declared[0].credentials:
            return (None, {})
        return (declared[0], TmuxRunner().live_pane_pids_by_session())
    except Exception:  # noqa: BLE001 — a listing never fails on this decoration
        logger.debug("could not read the sessions' credentials", exc_info=True)
        return (None, {})


def get_session(
    ref: str,
    config: Optional[dict] = None,
    registry_dir: str = "",
    portable_dir: str = "",
) -> Dict[str, Any]:
    """One work item's session, or ``LookupError``."""
    parsed = WorkItemRef.parse(ref)
    for session in list_sessions(
        config=config, registry_dir=registry_dir, portable_dir=portable_dir
    ):
        if session["ref"] == parsed.ref:
            return session
    raise LookupError(f"no session registered for {ref}")


# -- transcript (issue-209) ----------------------------------------------------


def _claude_projects_root() -> Path:
    """Where Claude Code keeps per-project session transcripts.

    ``CLAUDE_CONFIG_DIR`` is honoured because it is the *harness's* own
    relocation mechanism — the-loop reads what the harness reads, and adds no
    config key of its own (NFR2).
    """
    base = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    return Path(base) / "projects"


def _project_dir_name(cwd: str) -> str:
    """``cwd`` as Claude Code spells its project directory.

    Every character outside ``[A-Za-z0-9]`` becomes ``-``, one for one —
    verified against a real installation's layout (``/home/user/the-loop`` →
    ``-home-user-the-loop``); consecutive non-alphanumerics are NOT collapsed
    into one dash.
    """
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def _transcript_endpoint(
    registry: SessionRegistry, work_item: WorkItemRef
) -> Optional[Session]:
    """The endpoint whose transcript ``work_item`` names — closed included.

    Unlike dispatch resolution (``record_owning``), a **closed** session is a
    valid answer here: the transcript file outlives the registration, and
    reading what a finished agent did is the review use case (R1.4). Same
    cheapest-first shape: the ref's own record by path, then the scan for a
    record holding it as a pull-request endpoint.
    """
    record = registry.find_by_work_item(work_item, include_closed=True)
    if record is not None:
        endpoint = record.endpoint_for(work_item)
        if endpoint is not None:
            return endpoint
    for record in registry.list_sessions():
        endpoint = record.endpoint_for(work_item)
        if endpoint is not None:
            return endpoint
    return None


def _resolve_transcript(root: Path, candidate: Path, sid: str) -> Optional[Path]:
    """The real file to serve, or ``None`` — fail-closed containment (R2.1).

    The resolved path (symlinks followed) must sit inside the resolved projects
    root, so a crafted registry record or a symlink planted in the root reads
    as "no transcript", indistinguishable from a missing file. When the derived
    directory misses, the root's immediate subdirectories are scanned for the
    session's file (R1.2): a munge-scheme drift between harness versions
    degrades to one directory listing, not a 404. Session ids are UUIDs, so a
    collision across projects is not a practical concern.
    """
    try:
        resolved_root = root.resolve()
    except OSError:  # pragma: no cover — an unresolvable HOME
        return None
    candidates = [candidate]
    if not candidate.is_file() and root.is_dir():
        candidates += sorted(
            child / f"{sid}.jsonl" for child in root.iterdir() if child.is_dir()
        )
    for option in candidates:
        if not option.is_file():
            continue
        resolved = option.resolve()
        if resolved.is_relative_to(resolved_root) and resolved.is_file():
            return resolved
    return None


def _tail_lines(path: Path, tail: int) -> Tuple[int, List[str]]:
    """``(total non-blank lines, the last ``tail`` of them)`` in one pass.

    The deque is the only buffer (NFR3): ``tail: 0`` means keep everything, and
    is the sole way the whole file ends up in memory. Undecodable bytes are
    replaced rather than failing the read — the transcript is another tool's
    output, and refusing to serve it over one byte helps nobody.
    """
    total = 0
    kept: "deque[str]" = deque(maxlen=tail or None)
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.rstrip("\n")
            if not line.strip():
                continue
            total += 1
            kept.append(line)
    return total, list(kept)


def _transcript_target(
    ref: str,
    config: Optional[dict] = None,
    registry_dir: str = "",
) -> Tuple[Any, Path]:
    """The endpoint whose transcript this is, and where the file is (issue-209).

    the-loop runs the harness as a CLI in tmux, so a session's turns and tool
    calls are the harness's file, not the service's: for Claude Code,
    ``<projects root>/<munged cwd>/<harnessSessionId>.jsonl`` — both halves
    recorded at registration, so the path is derived, never asked for.

    Fail-closed by design: the plane serves transcripts, not the filesystem. The
    session id is validated before any filesystem touch (a registry record is
    writable through ``POST /sessions/register``), and only a regular
    ``<id>.jsonl`` resolving inside the projects root is ever returned. Every
    refusal is a :class:`LookupError` naming the reason, which the route maps to
    404.

    Split out of :func:`get_transcript` for the stream's transcript watch
    (issue-239), which needs to **stat** this file every tick without reading it.
    One derivation, one set of refusals: a second copy in the broker would be a
    second place for this boundary to be got wrong.
    """
    work_item = WorkItemRef.parse(ref)  # ValueError on a malformed ref
    registry = SessionRegistry(_registry_dir(config, registry_dir))
    endpoint = _transcript_endpoint(registry, work_item)
    if endpoint is None:
        raise LookupError(
            f"no session registered for {work_item.ref}, so no transcript can "
            "be resolved"
        )
    if endpoint.harness == "codex":
        path = rollout_path(endpoint.cwd, endpoint.harness_session_id)
        if path is None:
            raise LookupError(
                "no positively identified Codex rollout for this session yet"
            )
        endpoint.harness_session_id = native_session_id(path)
        return endpoint, path
    if endpoint.harness != "claude":
        raise LookupError(
            f"no derivable transcript for harness {endpoint.harness!r} — only "
            "Claude Code's JSONL location is documented (Cursor keeps chats in "
            "an undocumented SQLite store)"
        )
    sid = endpoint.harness_session_id
    if not sid:
        # A PR endpoint is linked before its first dispatch assigns it a
        # conversation (issue-172) — a normal state, not a bad record.
        raise LookupError(
            f"no harness conversation recorded for {work_item.ref} yet — the "
            "session id is assigned on first dispatch, so there is no "
            "transcript to resolve"
        )
    if "/" in sid or "\\" in sid or ".." in sid:
        raise LookupError(
            f"the recorded session id for {work_item.ref} is not a derivable "
            "transcript file name"
        )
    root = _claude_projects_root()
    candidate = root / _project_dir_name(endpoint.cwd) / f"{sid}.jsonl"
    path = _resolve_transcript(root, candidate, sid)
    if path is None:
        raise LookupError(
            f"no transcript at {candidate} — the session may not have written one yet"
        )
    return endpoint, path


def transcript_path(
    ref: str,
    config: Optional[dict] = None,
    registry_dir: str = "",
) -> Path:
    """Where a work item's transcript file is, with every refusal above applied.

    The stream's transcript watch (issue-239) needs to **stat** this file every
    tick without reading it, and must not re-derive the path: one derivation, one
    set of refusals, so the boundary cannot be got wrong in a second place.
    """
    return _transcript_target(ref, config=config, registry_dir=registry_dir)[1]


def get_transcript(
    ref: str,
    tail: int = 200,
    config: Optional[dict] = None,
    registry_dir: str = "",
) -> Dict[str, Any]:
    """The harness's own transcript for a work item's session (issue-209).

    The path — and every refusal that can stop one being derived — is
    :func:`transcript_path`; this adds the tail and the envelope.

    A read like :func:`get_session` — no ``messages``/``exitCode`` envelope.
    """
    if tail < 0:
        raise ValueError("tail must be >= 0 (0 means the whole file)")
    work_item = WorkItemRef.parse(ref)  # ValueError on a malformed ref
    endpoint, path = _transcript_target(ref, config=config, registry_dir=registry_dir)
    total, lines = _tail_lines(path, tail)
    entries: List[Dict[str, Any]] = []
    for line in lines:
        try:
            parsed = json.loads(line)
        except ValueError:
            parsed = None
        # A line that is not a JSON object is served, flagged, in place —
        # dropped data is worse than ugly data (R1.1).
        entry = parsed if isinstance(parsed, dict) else {"malformed": line}
        entries.append(
            transcript_entry(entry) if endpoint.harness == "codex" else entry
        )
    return {
        "workItem": work_item.ref,
        "harness": endpoint.harness,
        "harnessSessionId": endpoint.harness_session_id,
        "path": str(path),
        "totalLines": total,
        "truncated": total > len(entries),
        "entries": entries,
    }


# -- registration --------------------------------------------------------------


def register_session(
    ref: str,
    harness: str,
    harness_session_id: str,
    cwd: str = ".",
    force: bool = False,
    config: Optional[dict] = None,
    registry_dir: str = "",
) -> Dict[str, Any]:
    """Link a work item to the harness session working it (issue-15, R2.2).

    A missing harness binary is a **warning**, not a refusal: the registration
    is a fact about who is working the item, and dispatch hard-errors later if
    the binary is still absent when an event arrives.
    """
    work_item = WorkItemRef.parse(ref)  # ValueError on a malformed ref
    if harness not in HARNESS_BINARIES:
        raise ValueError(
            f"unknown harness {harness!r} (one of {sorted(HARNESS_BINARIES)})"
        )
    messages: List[Dict[str, str]] = []
    binary = HARNESS_BINARIES[harness]
    if shutil.which(binary) is None:
        messages.append(
            {
                "stream": "err",
                "text": strings.t(
                    "core.sessions.register.no-binary",
                    binary=binary,
                    ref=work_item.ref,
                ),
            }
        )
    session = Session(
        work_item=work_item,
        harness=harness,
        harness_session_id=harness_session_id,
        cwd=str(Path(cwd).resolve()),
    )
    registry = SessionRegistry(_registry_dir(config, registry_dir))
    try:
        registry.register(session, force=force)
    except RegistryError as exc:
        # A caller mistake (an active registration already exists), so the
        # surfaces map it the same way they map a malformed ref.
        raise ValueError(f"{exc} (pass force to replace)") from exc
    messages.append(
        {
            "stream": "out",
            "text": strings.t(
                "core.sessions.register.done",
                ref=work_item.ref,
                harness=harness,
                session=harness_session_id,
            ),
        }
    )
    return {
        "workItem": work_item.ref,
        "harness": harness,
        "harnessSessionId": harness_session_id,
        "exitCode": 0,
        "messages": messages,
    }


#: A pull request named by number alone, with or without GitHub's ``#``.
_PR_NUMBER_RE = re.compile(r"^#?(\d+)$")


def pull_request_ref(work_item: WorkItemRef, given: str) -> WorkItemRef:
    """``given`` as a ref: a bare number is the work item's own repository.

    A bare number is what a session that has just run ``gh pr create`` has to
    hand, and it is resolved against the **work item's** owner/repo/host rather
    than the checkout's — the work item is the thing being linked, and it is the
    only coordinate this call is sure of. A pull request in another repository
    (the multi-repo shape, issue-183) is named by its full ref, which says where
    it belongs and is therefore used unchanged.
    """
    match = _PR_NUMBER_RE.match((given or "").strip())
    if match is None:
        return WorkItemRef.parse(given)  # ValueError on anything else
    number = int(match.group(1))
    if number <= 0:
        raise ValueError(f"pull-request number must be positive, not {number}")
    return replace(work_item, number=number)


def _record_pull_request_in_state(
    work_item: WorkItemRef,
    pr: WorkItemRef,
    config: Optional[dict],
    registry: SessionRegistry,
) -> None:
    """Record ``pr`` in ``work_item``'s checked-in state (issue-368, R2.1).

    Through the same :class:`~the_loop.graphlink.GraphLink` the daemon uses, so
    the write goes through one set of guards — the checkout belongs to this work
    item, the spec directory is inside it, the state lock is held — whichever
    side records the pull request. The checkout is the session record's: a work
    item with no session on this machine has no checkout to write into, so
    nothing is recorded — since issue-370 this is the **only** writer of that
    list, and it would rather record nothing than record a guess.

    Best-effort by contract, like every other GraphLink call: the registry write
    above already made routing work.
    """
    record = registry.find_by_work_item(work_item, include_closed=True)
    if record is None or not record.cwd:
        return
    from ..graphlink import GraphLink, GraphLinkConfig

    link = GraphLink(
        GraphLinkConfig.from_mapping((_routing(config).get("graph")) or {}),
        # The control config carries the operator's declared loops (issue-343):
        # without it a work item walking one would resolve to the default here.
        _control_config(config),
        control_store=_control_store(config),
        cli_config=config,
    )
    link.on_pr_linked(work_item, pr, record.cwd)


def _refresh_ownership(
    work_item: WorkItemRef, config: Optional[dict], registry: SessionRegistry
) -> None:
    """Bring the ownership comment's checkout list up to date (issue-566, R4.5).

    A pull request is linked by the session that just opened it, which is also
    the moment its branch exists. Only the owner writes: the guard checks first,
    and an instance that saved the item or lost it to another changes nothing.
    Best-effort, like the state entry above — a ticket that cannot be reached
    never fails the link.
    """
    from . import ownership_guard

    try:
        ownership_guard.guard_for(config, registry=registry).after_act(work_item)
    except Exception:  # noqa: BLE001 — the link is recorded either way
        logger.exception("could not refresh the ownership comment of %s", work_item.ref)


def link_pull_request(
    ref: str,
    pull_request: str,
    config: Optional[dict] = None,
    registry_dir: str = "",
) -> Dict[str, Any]:
    """Record that ``pull_request`` delivers ``ref``'s work item (issue-274).

    The binding the router prefers over every inference, written by the one
    component that knows it for certain: the session that just opened the pull
    request. Until this existed the only writer was
    :meth:`~the_loop.webhook.dispatcher.Dispatcher._record_pr_binding`, which
    runs when a routing decision is made — and therefore only once the linkage is
    *already* derivable from the payload. A pull request the-loop authors itself
    carries none of the three derivations (no closing reference, because a spec
    pull request must not close its ticket; ``loop/<id>-…`` rather than the
    ``issue-<n>`` branch convention; a bare mention rather than a closing
    keyword), so its events resolved to the pull request as a work item of its
    own and were refused as unstarted.

    Idempotent, because the authoring step is re-run: a pull request already
    listed is reported and exits 0. A work item with no session record on this
    machine exits 1 and writes nothing — recording an endpoint for a record that
    does not exist would invent a work item.
    """
    work_item = WorkItemRef.parse(ref)  # ValueError on a malformed ref
    pr = pull_request_ref(work_item, pull_request)
    if pr.ref == work_item.ref:
        raise ValueError(
            f"{work_item.ref} does not deliver itself; name the pull request "
            "that delivers it"
        )
    registry = SessionRegistry(_registry_dir(config, registry_dir))
    if registry.find_by_work_item(work_item) is None:
        return {
            "workItem": work_item.ref,
            "pullRequest": pr.ref,
            "linked": False,
            "exitCode": 1,
            "messages": [
                {
                    "stream": "err",
                    "text": strings.t(
                        "core.sessions.link-pr.no-session", ref=work_item.ref
                    ),
                }
            ],
        }
    linked = registry.link_pull_request(work_item, pr) is not None
    # The same fact in the work item's OWN file (issue-368): the registry entry
    # is what routes this pull request's events on this machine, and the state
    # entry is the pull request itself — repository, number, URL, inner-loop
    # directory, upstream state — recorded where it travels and where a reviewer
    # reads it. Best-effort and idempotent: the session that opened the pull
    # request re-runs this step, and a second call writes nothing.
    _record_pull_request_in_state(work_item, pr, config, registry)
    _refresh_ownership(work_item, config, registry)
    text = (
        strings.t("core.sessions.link-pr.linked", pr=pr.ref, ref=work_item.ref)
        if linked
        else strings.t(
            "core.sessions.link-pr.already-linked", pr=pr.ref, ref=work_item.ref
        )
    )
    return {
        "workItem": work_item.ref,
        "pullRequest": pr.ref,
        "linked": linked,
        "exitCode": 0,
        "messages": [{"stream": "out", "text": text}],
    }


def close_session(
    ref: str,
    keep_tmux: Optional[bool] = None,
    config: Optional[dict] = None,
    registry_dir: str = "",
) -> Dict[str, Any]:
    """Close a work item's registration and settle its tmux session.

    ``keep_tmux`` defaults to ``routing.tmux.keepSessionOnClose``. Keeping the
    session retains the transcript while still ending the harness inside it
    (unless ``killHarnessOnClose`` is false), so nothing can be typed into a
    closed work item's terminal (issue-94).
    """
    work_item = WorkItemRef.parse(ref)
    registry = SessionRegistry(_registry_dir(config, registry_dir))
    session = registry.find_by_work_item(work_item)
    messages: List[Dict[str, str]] = []
    if not registry.close(work_item):
        messages.append(
            {
                "stream": "err",
                "text": strings.t("core.sessions.close.no-session", ref=work_item.ref),
            }
        )
        return {
            "workItem": work_item.ref,
            "closed": False,
            "exitCode": 1,
            "messages": messages,
        }
    if session is not None and session.tmux_target:
        tmux = _tmux_config(config)
        keep = tmux.keep_session_on_close if keep_tmux is None else keep_tmux
        if keep:
            if tmux.kill_harness_on_close:
                result = TmuxRunner().terminate_harness(
                    session, grace=tmux.harness_kill_grace_seconds
                )
                if result.ok and not result.session_missing:
                    messages.append(
                        {
                            "stream": "out",
                            "text": strings.t(
                                "core.sessions.close.harness-ended",
                                target=session.tmux_target,
                            ),
                        }
                    )
                elif not result.ok:
                    messages.append(
                        {
                            "stream": "err",
                            "text": strings.t(
                                "core.sessions.note", detail=result.error
                            ),
                        }
                    )
            messages.append(
                {
                    "stream": "out",
                    "text": strings.t(
                        "core.sessions.close.tmux-kept", target=session.tmux_target
                    ),
                }
            )
        else:
            result = TmuxRunner().kill(session)  # best-effort (R7.2/R7.3)
            messages.append(
                {
                    "stream": "out",
                    "text": (
                        strings.t(
                            "core.sessions.close.tmux-killed",
                            target=session.tmux_target,
                        )
                        if result.ok
                        else strings.t(
                            "core.sessions.close.tmux-gone",
                            target=session.tmux_target,
                        )
                    ),
                }
            )
    messages.append(
        {
            "stream": "out",
            "text": strings.t("core.sessions.close.done", ref=work_item.ref),
        }
    )
    return {
        "workItem": work_item.ref,
        "closed": True,
        "exitCode": 0,
        "messages": messages,
    }


# -- ask & reply (issue-208) -----------------------------------------------------

#: A default answer is posted on the thread and pasted back into the session, so
#: it is capped.
MAX_DEFAULT_LENGTH = 600

#: The longest wait before a default is taken: 7 days. A longer one is a typing
#: mistake more often than a plan, and a wait without bound has no time a clock
#: can hold.
MAX_DEFAULT_WAIT_SECONDS = 7 * 24 * 3600


def printable(text: Optional[str], keep: str = "", replacement: str = "") -> str:
    """``text`` with every character that does not print replaced.

    The one rule for a session's own words wherever a terminal will draw them
    or a pane will be typed them: a declared wait's condition, a status line,
    an ask's default. A character prints when ``str.isprintable`` says so,
    which leaves out the C0 and C1 controls, DEL, the format characters (the
    bidirectional overrides and the zero-width ones among them) and the line
    and paragraph separators. Each becomes ``replacement``, except the
    characters in ``keep``. A space that is not the ASCII one becomes a space
    whatever ``replacement`` is, so that dropping never joins two words.
    """

    def shown(char: str) -> str:
        if char in keep or char.isprintable():
            return char
        return " " if unicodedata.category(char) == "Zs" else replacement

    return "".join(shown(char) for char in text or "")


#: What a default keeps beside its printable characters: it may be several
#: lines, and it is pasted into the session inside a fence.
DEFAULT_KEEPS = "\n\t"


def check_default(default_answer: str, after_seconds: Optional[int]) -> str:
    """The default answer, cleaned and trimmed, once it and its wait are
    acceptable.

    The default is pasted back into the session when it is taken. An escape
    sequence in it could end the paste early, and what follows would be typed
    as input of its own, so every character that does not print is dropped;
    line breaks and tabs stay (:func:`printable`).

    ``ValueError`` — with the sentence the session is shown — for a default over
    :data:`MAX_DEFAULT_LENGTH`, a wait that is not a whole number of seconds
    from 1 to :data:`MAX_DEFAULT_WAIT_SECONDS`, and a wait with no default to
    take. The command runs this before it sends anything, and :func:`ask_session`
    runs it again: the service is not obliged to trust its caller.
    """
    default_answer = printable(default_answer, keep=DEFAULT_KEEPS).strip()
    if len(default_answer) > MAX_DEFAULT_LENGTH:
        raise ValueError(
            strings.t(
                "core.sessions.ask.default-too-long",
                length=len(default_answer),
                limit=MAX_DEFAULT_LENGTH,
            )
        )
    if after_seconds is None:
        return default_answer
    if (
        isinstance(after_seconds, bool)
        or not isinstance(after_seconds, int)
        or after_seconds < 1
    ):
        raise ValueError(strings.t("core.sessions.ask.wait-not-positive"))
    if after_seconds > MAX_DEFAULT_WAIT_SECONDS:
        raise ValueError(
            strings.t(
                "core.sessions.ask.wait-too-long",
                limit=durations.in_words(MAX_DEFAULT_WAIT_SECONDS),
            )
        )
    if not default_answer:
        raise ValueError(strings.t("core.sessions.ask.after-needs-default"))
    return default_answer


def _timed_ask_refusal(ref: str, config: Optional[dict]) -> str:
    """Why ``ref`` may not ask with a deadline right now; ``""`` when it may.

    A default lets a session go on without a person, once. Two reasons refuse
    another: a default was already taken at the step the work item is on, or a
    question with a deadline is still open. Either would let a session go on
    without a person for as long as it keeps asking, so the next question has
    to wait for an answer. Read from the log this process writes; a log that
    cannot be read refuses nothing, because a question must always be askable.
    """
    try:
        path = eventlog.current_path()
        if path is None:
            return ""
        routing = _routing(config)
        state = sessionstate.derive(
            sessionstate.load(path, work_item=ref).get(ref, []),
            now=datetime.now(timezone.utc),
            watchdog=WatchdogConfig.from_mapping(routing.get("watchdog") or {}),
            asks=AsksConfig.from_mapping(routing.get("asks") or {}),
            work_item=ref,
        )
    except Exception as exc:  # noqa: BLE001 — never a reason to refuse a question
        logger.warning("cannot read whether a default was taken for %s: %s", ref, exc)
        return ""
    if state.default_spent:
        return strings.t("core.sessions.ask.default-spent")
    if any(ask.default_at and not ask.legacy for ask in state.open_asks):
        return strings.t("core.sessions.ask.default-open")
    return ""


def ask_session(
    ref: str,
    question: str,
    config: Optional[dict] = None,
    summary: str = "",
    default_answer: str = "",
    actor: str = "",
    default_after_seconds: Optional[int] = None,
) -> Dict[str, Any]:
    """Post an agent's question on its work item and record the wait.

    ``default_after_seconds`` is how long a person has before
    ``default_answer`` is taken. It needs a default, and a wait under the
    operator's ``routing.asks.minDefaultWaitSeconds`` is raised to it: the
    question, the record and this call's answer all state the time that is used.

    ``actor`` is who asked, for the audit trail; empty means this process's own
    user. The service is handed the CLI's (issue-482): a question asked through it
    is still the session's, not the service account's.

    The point of the verb (issue-208): the loop-prevention marker is stamped
    **centrally** (:func:`~the_loop.authz.mark_self_authored`, idempotent)
    instead of each agent being trusted to remember it, and the wait becomes a
    first-class ``session.awaiting_input`` event instead of something the
    control plane infers.

    The event is emitted on the failure path too (at ``warning``): the agent is
    waiting whether or not GitHub was reachable, and when the comment never
    landed, the control plane's reply route is the only surface that can carry
    the answer. The exit code still says the post failed.
    """
    work_item = WorkItemRef.parse(ref)  # ValueError on a malformed ref
    if not question or not question.strip():
        raise ValueError("the question is empty; nothing to ask")
    default_answer = check_default(default_answer, default_after_seconds)
    requested = default_after_seconds
    wait: Optional[int] = None
    if requested is not None:
        minimum = AsksConfig.from_mapping(
            _routing(config).get("asks") or {}
        ).min_default_wait_seconds
        wait = durations.clamp(requested, minimum)
        refusal = _timed_ask_refusal(work_item.ref, config)
        if refusal:
            raise ValueError(refusal)
    control = _control_config(config)
    actor = actor or _local_actor()
    # One event on the bus (issue-309): the ledger records it FIRST — the record
    # IS the question comment, marked and enveloped — and then every subscribed
    # channel gets it, best-effort by contract (R1.2): the result computed below
    # never depends on what any channel did. The ledger is built over this
    # verb's own writer so the token config resolved here is the one used.
    from ..channels.base import Event, load_channels
    from ..channels.bodies import default_block
    from ..channels.bus import publish as bus_publish
    from ..channels.github import GitHubLedger

    # issue-393 (B6/R3.2): a session whose resolved config names no channel that
    # takes this event reaches GitHub only — the room is never told the loop is
    # waiting. That is exactly the silent failure the e2e run hit (the daemon's
    # `--config` was not inherited into the session, so `ask` resolved the empty
    # default bus). Detect it here and say so, rather than leaving the operator
    # to discover the missing question on GitHub. A channel that IS configured
    # but declines/fails is reported separately below, per-channel.
    try:
        _subscribers = [
            ch
            for ch in load_channels(dict(config or {}))
            if ch.name != "cli" and ch.subscribes("session.awaiting_input")
        ]
    except Exception:  # noqa: BLE001 — a channel-load fault never fails the ask
        _subscribers = []
    _bus_is_silent = not _subscribers

    # The work item's own tracker records it (issue-475): Jira for a Jira ref.
    from ..channels.jira import ledger_for_ref

    ledger = ledger_for_ref(
        work_item.ref,
        dict(config or {}),
        lambda: GitHubLedger(
            dict(config or {}),
            post_comment=lambda item, body, api=None: post_issue_comment_with_url(
                item, body, api=control.github
            ),
        ),
    )
    # The operator's lifecycle hooks see the question before anyone else does
    # (issue-344): `waiting_for_input` may reword it or its summary — a policy
    # adds its tag, an enterprise its template — and what they leave is what is
    # posted, on the ledger and on every channel alike.
    from ..lifecycle import WaitingForInput, WorkItem

    asked = lifecycle.run(
        WaitingForInput(
            work_item=WorkItem.from_ref(work_item),
            kind="question",
            actor=actor,
            question=question,
            summary=summary or "",
        )
    )
    question, summary = asked.question or question, asked.summary
    channel_results = []
    ok, error, url = False, "", ""
    # The ask's own id: a default being taken closes the ask it names and
    # no other.
    ask_id = uuid.uuid4().hex
    default_at = ""
    detail = {"actor": actor, "ask_id": ask_id}
    if default_answer:
        detail["default"] = default_answer
    if wait is not None:
        # The event log's own timestamp form, which the derivation parses back.
        default_at = sessionstate._stamp(
            datetime.now(timezone.utc) + timedelta(seconds=wait)
        )
        detail["default_at"] = default_at
        # For the channels' wording only; the record states the time itself.
        detail["default_after"] = str(wait)
        if wait != requested:
            detail["default_requested"] = str(requested)
    event = Event(
        event_type="session.awaiting_input",
        work_item=work_item.ref,
        text=question,
        detail=detail,
        source="cli",
        summary=summary or "",
    )
    try:
        published = bus_publish(event, dict(config or {}), ledger=ledger)
        record = published.record
        ok = bool(record and record.ok)
        error = (record.error if record else "") or ""
        url = (record.url if record else "") or ""
        channel_results = published.posts
    except Exception as exc:  # noqa: BLE001 — a channel bug never fails the ask
        logger.warning("channel broadcast failed: %s", exc)
        if not ok and work_item.provider == "jira":
            from .tickets import post_on_ticket

            ok, error, url = post_on_ticket(
                work_item, mark_self_authored(question + default_block(event)), config
            )
        elif not ok:
            ok, error, url = post_issue_comment_with_url(
                work_item,
                mark_self_authored(question + default_block(event)),
                api=control.github,
            )
    # How many channels took the question (issue-409). `ok` is still the record's
    # answer alone — a channel outage must not fail the ask (R4.4) — but a count
    # of zero means no human was paged, and until now that fact lived only in a
    # `debug` line in this checkout's event log.
    channels_posted = sum(1 for posted in channel_results if posted.ok)
    # A default stands in for an answer nobody gave. When the question reached
    # neither the tracker nor a channel, nobody could have given one, so the
    # ask is recorded without a time and its default is never taken.
    unheard = wait is not None and not ok and not channels_posted
    if unheard:
        default_at = ""
    eventlog.emit(
        "session.awaiting_input",
        level="info" if ok else "warning",
        work_item=work_item.ref,
        question=question,
        actor=actor,
        comment_url=url or None,
        comment_posted=ok,
        channels_posted=channels_posted,
        ask_id=ask_id,
        default=default_answer or None,
        default_at=default_at or None,
    )
    messages: List[Dict[str, str]] = []
    if ok:
        where = f" — {url}" if url else ""
        messages.append(
            {
                "stream": "out",
                "text": strings.t("core.sessions.ask.asked", ref=work_item.ref) + where,
            }
        )
        for posted in channel_results:
            if not posted.ok and not channels_posted:
                continue  # the one line below says it once, and says it properly
            messages.append(
                {
                    "stream": "out" if posted.ok else "err",
                    "text": (
                        strings.t(
                            "core.sessions.ask.also-asked", channel=posted.channel
                        )
                        if posted.ok
                        else strings.t(
                            "core.sessions.ask.channel-refused",
                            channel=posted.channel,
                            error=posted.error,
                        )
                    ),
                }
            )
        if channel_results and not channels_posted:
            # Every configured channel refused it (issue-409): the bus has queued
            # the question for redelivery, so say so plainly rather than leave the
            # session believing a human heard it.
            refused = "; ".join(
                f"{posted.channel}: {posted.error}"
                for posted in channel_results
                if not posted.ok
            )
            messages.append(
                {
                    "stream": "err",
                    "text": strings.t("core.sessions.ask.no-channel", refused=refused),
                }
            )
        if _bus_is_silent:
            messages.append(
                {
                    "stream": "err",
                    "text": strings.t("core.sessions.ask.github-only"),
                }
            )
        messages.append(
            {
                "stream": "out",
                # With a deadline the session carries on; without one it waits.
                "text": (
                    strings.t("core.sessions.ask.recorded-wait")
                    if wait is None
                    else strings.t("core.sessions.ask.recorded-with-default")
                ),
            }
        )
    else:
        messages.append(
            {
                "stream": "err",
                "text": strings.t(
                    "core.sessions.ask.post-failed", ref=work_item.ref, error=error
                ),
            }
        )
        for posted in channel_results:
            if posted.ok:
                messages.append(
                    {
                        "stream": "out",
                        "text": strings.t(
                            "core.sessions.ask.still-asked", channel=posted.channel
                        ),
                    }
                )
        messages.append(
            {
                "stream": "err",
                "text": strings.t("core.sessions.ask.recorded-wait-anyway"),
            }
        )
    if unheard:
        messages.append(
            {"stream": "err", "text": strings.t("core.sessions.ask.default-unheard")}
        )
    elif wait is not None:
        # Said whether or not the comment landed, as long as a channel took it:
        # the time is recorded either way.
        if wait != requested:
            messages.append(
                {
                    "stream": "out",
                    "text": strings.t(
                        "core.sessions.ask.wait-raised",
                        requested=durations.in_words(requested or 0),
                        wait=durations.in_words(wait),
                    ),
                }
            )
        messages.append(
            {
                "stream": "out",
                "text": strings.t(
                    "core.sessions.ask.default-at",
                    default_at=default_at,
                    wait=durations.in_words(wait),
                ),
            }
        )
    return {
        "workItem": work_item.ref,
        "asked": ok,
        "commentUrl": url,
        "askId": ask_id,
        "defaultAt": default_at or None,
        "defaultAfterSeconds": None if unheard else wait,
        "exitCode": 0 if ok else 1,
        "messages": messages,
    }


def reply_session(
    ref: str,
    text: str,
    actor: str = "",
    comment: bool = True,
    config: Optional[dict] = None,
    registry_dir: str = "",
    portable_dir: str = "",
    kind: str = "reply",
    detail: Optional[Mapping[str, str]] = None,
    *,
    authorized_actor: str = "",
) -> Dict[str, Any]:
    """Deliver an operator's answer into a waiting session's tmux pane (issue-208).

    The ref resolves the way dispatch resolves it (issue-230): the ref's own
    record first, else the record holding it as a **pull-request endpoint** —
    so an inner loop's chat bar reaches that PR's pane, not a 404. A closed PR
    endpoint falls back to the record's own session, the same rule
    ``SessionRegistry.session_for`` applies to events.

    Fail-closed by design: a reply answers an agent that is waiting, so it must
    never *create* one — no session, a paused session, or a dead/absent pane are
    refusals (``LookupError``/``ValueError``, mapped to 404/400 by the API), and
    the dispatcher's respawn machinery is deliberately not invoked.

    ``actor`` is whatever the caller claims — recorded on the event and the
    ticket for the audit trail, never trusted as authentication (the service's
    boundary stays the exposure guard and the deploying gateway, decision-059).

    ``kind`` selects the frame typed into the pane (issue-389 R3.7): ``reply``
    (the default, every existing caller's), ``context`` (a thread handed over
    as context — the session appends it to ``context.md``) or ``decision`` (a
    decision — the session writes the decision record); ``detail`` carries the
    frame's fields (the person, the count, the thread's link, the record's URL,
    the kind, the rationale). Every frame names the text as untrusted data.

    ``authorized_actor`` is the person the caller itself checked against an
    allow-list before it called. Only such a caller passes it: the inbound
    channel pipeline does, after its own check. The API route, the MCP tool,
    the SDK and the CLI verb have no parameter for it, because none of them
    authenticates its caller. The record carries it, and it is what lets a
    reply start a new window for the watcher's nudges and an ask's default;
    a reply without it still closes the open asks.
    """
    work_item = WorkItemRef.parse(ref)  # ValueError on a malformed ref
    if not text or not text.strip():
        raise ValueError("the reply text is empty; nothing to deliver")
    registry = SessionRegistry(_registry_dir(config, registry_dir))
    # A saved or stood-down item is silent here, to an operator's reply too
    # (issue-566 R5.4, R7.6) — said before "paused", which names the wrong way back.
    _refuse_held(registry, work_item)
    if registry.record_owning(work_item) is None:
        raise _no_session_to_reply_to(work_item)  # before the ticket is asked
    # The ticket is asked next: this instance's record may still say "owner"
    # of an item another instance took while no event came by. The lock is
    # held until the paste and its report on the ticket are done.
    with _confirmed_owner(registry, work_item, config):
        return _deliver_reply(
            registry,
            work_item,
            text,
            actor,
            comment,
            config,
            kind,
            detail,
            authorized_actor,
        )


def _no_session_to_reply_to(work_item: WorkItemRef) -> LookupError:
    return LookupError(
        f"no session registered for {work_item.ref} — a reply never spawns "
        "one; answer on the ticket, or start the work item first"
    )


def _deliver_reply(
    registry: SessionRegistry,
    work_item: WorkItemRef,
    text: str,
    actor: str,
    comment: bool,
    config: Optional[dict],
    kind: str,
    detail: Optional[Mapping[str, str]],
    authorized_actor: str,
) -> Dict[str, Any]:
    """:func:`reply_session`, once ownership is confirmed and the lock is held."""
    record = registry.record_owning(work_item)
    if record is None:
        raise _no_session_to_reply_to(work_item)
    if record.is_paused:
        raise ValueError(
            f"the session for {work_item.ref} is paused and delivery is held; "
            "resume it first"
        )
    session = record.endpoint_for(work_item)
    if session is None or not session.is_live:
        # A PR whose endpoint closed with its pull request falls back to the
        # work item's own session — still the one that owns the work.
        session = record
    if session.is_paused:
        raise ValueError(
            f"the session for {work_item.ref} is paused and delivery is held; "
            "resume it first"
        )
    # The operator's lifecycle hooks hear the answer first (issue-344,
    # `input_received`): they may reword it, or refuse it to the caller.
    from ..lifecycle import InputReceived, WorkItem

    received = lifecycle.run(
        InputReceived(
            work_item=WorkItem.from_ref(work_item),
            kind="answer",
            actor=actor,
            source="verb",
            endpoint=WorkItem.from_ref(
                session.work_item,
                kind="pull-request" if session.work_item != work_item else "",
            ),
            text=text,
        )
    )
    if not received.proceed:
        eventlog.emit(
            "hooks.refused",
            level="warning",
            point=InputReceived.POINT,
            work_item=work_item.ref,
            reason=received.reason or None,
        )
        raise ValueError(
            f"a lifecycle hook refused the reply: {received.reason or 'no reason given'}"
        )
    text = received.text or text
    prompt = (
        framed_record(kind, work_item, text, actor, detail or {})
        if kind in FRAMES
        else _framed_reply(work_item, text, actor)
    )
    result = TmuxRunner().deliver(session, prompt)
    if result.session_missing:
        raise LookupError(
            f"the session for {work_item.ref} has no live tmux pane to paste "
            "into — a reply never respawns one; answer on the ticket, or "
            "start/resume the work item first"
        )
    messages: List[Dict[str, str]] = []
    if not result.ok:
        # Transient tmux trouble (busy server, timeout): the caller may retry.
        messages.append(
            {
                "stream": "err",
                "text": strings.t(
                    "core.sessions.reply.deliver-failed", error=result.error
                ),
            }
        )
        return {
            "workItem": work_item.ref,
            "delivered": False,
            "exitCode": 1,
            "messages": messages,
        }
    vouched = {"authorized_actor": authorized_actor} if authorized_actor else {}
    eventlog.emit(
        "session.reply_sent", work_item=work_item.ref, actor=actor or None, **vouched
    )
    messages.append(
        {
            "stream": "out",
            "text": strings.t(
                "core.sessions.reply.delivered", target=session.tmux_target
            ),
        }
    )
    if comment:
        if work_item.provider == "jira":
            from .tickets import post_on_ticket

            posted, error, _ = post_on_ticket(
                work_item, _reply_report(text, actor), config
            )
        else:
            posted, error = post_issue_comment(
                work_item,
                _reply_report(text, actor),
                api=_control_config(config).github,
            )
        if posted:
            messages.append(
                {
                    "stream": "out",
                    "text": strings.t(
                        "core.sessions.reply.recorded", ref=work_item.ref
                    ),
                }
            )
        else:
            messages.append(
                {
                    "stream": "err",
                    "text": strings.t(
                        "core.sessions.reply.record-failed",
                        ref=work_item.ref,
                        error=error,
                    ),
                }
            )
    return {
        "workItem": work_item.ref,
        "delivered": True,
        "exitCode": 0,
        "messages": messages,
    }


#: The two record frames (issue-389 R3.7): fixed words, the ref, counts and
#: links from ``detail`` — and the text below the line, named as data.
FRAMES: Dict[str, str] = {
    kind: prompts.load(f"sessions/frame-{kind}", inline=True)
    for kind in ("context", "decision")
}


def framed_record(
    kind: str,
    work_item: WorkItemRef,
    text: str,
    actor: str,
    detail: Mapping[str, str],
) -> str:
    """The pasted prompt for a recorded act — one of :data:`FRAMES` — with the
    text under a rule, so the data and the framing are visibly two things."""
    who = str(
        detail.get("person")
        or actor
        or prompts.load("sessions/frame-default-person", inline=True)
    )
    thread = str(detail.get("thread") or "")
    rationale = str(detail.get("rationale") or "").strip()
    kind_word = str(detail.get("kind") or "")
    head = FRAMES[kind].format(
        person=who,
        count=str(detail.get("count") or "?"),
        thread=thread or prompts.load("sessions/frame-no-thread", inline=True),
        ref=work_item.ref,
        url=str(
            detail.get("url") or prompts.load("sessions/frame-no-url", inline=True)
        ),
        kind=(
            prompts.render("sessions/frame-kind", inline=True, kind=kind_word)
            if kind_word
            else ""
        ),
        rationale=(
            prompts.render("sessions/frame-rationale", inline=True, rationale=rationale)
            if rationale
            else ""
        ),
    )
    return f"{head}\n\n---\n\n{text}"


def _framed_reply(work_item: WorkItemRef, text: str, actor: str) -> str:
    """The pasted prompt: the operator's text under a short provenance header."""
    who = f" ({actor})" if actor else ""
    head = prompts.render("sessions/reply", inline=True, who=who, ref=work_item.ref)
    return f"{head}\n\n{text}"


def _reply_report(text: str, actor: str) -> str:
    """The ticket's record of the delivery — the-loop's own report, marked.

    The marker is licensed here because the-loop composed this comment (a
    delivery report, quoting the operator the way control-verb comments quote
    their actor) — and it is load-bearing: an unmarked copy of the answer would
    be forwarded by the poller into the very session the reply route already
    delivered it to.
    """
    who = strings.t("core.sessions.reply-report.from", actor=actor) if actor else ""
    quoted = "\n".join(f"> {line}" for line in (text.splitlines() or [""]))
    return mark_self_authored(
        strings.t("core.sessions.reply-report.head", who=who) + quoted
    )


# -- control verbs -------------------------------------------------------------


def control_session(
    ref: str,
    verb: str,
    comment: bool = True,
    config: Optional[dict] = None,
    registry_dir: str = "",
    portable_dir: str = "",
) -> Dict[str, Any]:
    """Apply one control verb to a work item, end to end.

    Order matters and is preserved from the CLI implementation this replaces:
    the local effect first, the control record with it, and the ticket comment
    last — the comment is a *report* of what happened, so a failing ``gh``
    never leaves the ticket claiming something the-loop did not do.

    A **disarming** verb (pause/stop/cleanup) is recorded whether or not there
    was anything to act on, so a stopped or torn-down work item does not
    re-spawn on the next event. An **arming** one (start/resume) is recorded only
    when it actually acted (owner decision on PR #107).
    """
    if verb not in CONTROL_VERBS:
        raise ValueError(f"unknown control verb {verb!r} (one of {CONTROL_VERBS})")
    work_item = WorkItemRef.parse(ref)  # ValueError on a malformed ref

    registry_dir = _registry_dir(config, registry_dir)
    store = _control_store(config, portable_dir)
    actor = _local_actor()
    instance = _instance(config)

    # An item this instance saved or stood down from stays silent until
    # `checkpoint resume` (issue-566 R5.4, R5.5, R7.6): the arming verbs refuse
    # before a hook hears them and before anything is recorded or posted. The
    # disarming ones go on — they are how its sessions are paused or removed.
    # The local record is not enough for them: the ticket is asked too, and the
    # item's lock is held until the verb is done, as the daemon holds it.
    if verb in (START, RESUME):
        try:
            arming = SessionRegistry(registry_dir)
            with _confirmed_owner(
                arming,
                work_item,
                config,
                # With a session to resume the verb acts on this thread. With
                # none, a start is handed to the dispatcher's worker.
                hold=arming.record_owning(work_item) is not None,
            ):
                return _control_confirmed(
                    verb,
                    work_item,
                    comment,
                    config,
                    registry_dir,
                    portable_dir,
                    store,
                    actor,
                    instance,
                )
        except OwnershipRefusal as refusal:
            eventlog.emit(
                "control.rejected",
                level="warning",
                work_items=[work_item.ref],
                command=verb,
                source="cli",
                actor=actor,
                reason=refusal.standing,
            )
            raise
    return _control_confirmed(
        verb,
        work_item,
        comment,
        config,
        registry_dir,
        portable_dir,
        store,
        actor,
        instance,
    )


def _control_confirmed(
    verb: str,
    work_item: WorkItemRef,
    comment: bool,
    config: Optional[dict],
    registry_dir: str,
    portable_dir: str,
    store: ControlStore,
    actor: str,
    instance: InstanceConfig,
) -> Dict[str, Any]:
    """:func:`control_session`, past the ownership refusal of an arming verb."""
    messages: List[Dict[str, str]] = []
    # The operator's lifecycle hooks hear the verb first (issue-344,
    # `input_received`): a refusal stops it before anything is recorded or said.
    from ..lifecycle import InputReceived, WorkItem

    received = lifecycle.run(
        InputReceived(
            work_item=WorkItem.from_ref(work_item),
            kind="command",
            actor=actor,
            source="verb",
            command=verb,
        )
    )
    if not received.proceed:
        eventlog.emit(
            "hooks.refused",
            level="warning",
            point=InputReceived.POINT,
            work_item=work_item.ref,
            reason=received.reason or None,
        )
        raise ValueError(
            f"a lifecycle hook refused {verb}: {received.reason or 'no reason given'}"
        )

    # A start typed ON an instance is addressed to it (issue-322 R2.7) — except on
    # a locked one, whose only door is the config: refused before anything is
    # recorded or posted, so nothing stands and nothing is said on the ticket.
    if (
        verb == START
        and instance.mode == LOCKED
        and not _managed_here(work_item, instance, registry_dir, store)
    ):
        messages.append(
            {
                "stream": "err",
                "text": strings.t(
                    "core.sessions.start.instance-locked",
                    instance=instance.name
                    or strings.t("core.sessions.start.instance-unnamed"),
                    ref=work_item.ref,
                ),
            }
        )
        eventlog.emit(
            "control.rejected",
            level="warning",
            work_items=[work_item.ref],
            command=verb,
            source="cli",
            actor=actor,
            reason=INSTANCE_LOCKED,
        )
        return {
            "verb": verb,
            "workItem": work_item.ref,
            "effect": INSTANCE_LOCKED,
            "exitCode": 1,
            "messages": messages,
            "output": "\n".join(m["text"] for m in messages),
        }

    if verb in (PAUSE, STOP, CLEANUP):
        store.record(work_item, verb, source="cli", actor=actor, instance=instance.name)

    effect, code = _apply(verb, work_item, config, registry_dir, portable_dir, messages)

    if verb in (START, RESUME) and effect in ("resumed", "running"):
        store.record(work_item, verb, source="cli", actor=actor, instance=instance.name)

    eventlog.emit(
        "control.command",
        work_item=work_item.ref,
        command=verb,
        source="cli",
        actor=actor,
        effect=effect,
    )
    if comment:
        _announce(work_item, verb, actor, messages, config)

    return {
        "verb": verb,
        "workItem": work_item.ref,
        "effect": effect,
        "exitCode": code,
        "messages": messages,
        # Kept for callers that only rendered the flat text before.
        "output": "\n".join(m["text"] for m in messages),
    }


def _managed_here(
    work_item: WorkItemRef,
    instance: InstanceConfig,
    registry_dir: str,
    store: ControlStore,
) -> bool:
    """The dispatcher's managed-set reading (design §3), for the CLI path."""
    if instance.declares(work_item.ref):
        return True
    if SessionRegistry(registry_dir).record_owning(work_item) is not None:
        return True
    return store.get(work_item) is not None


def _apply(
    verb: str,
    work_item: WorkItemRef,
    config: Optional[dict],
    registry_dir: str,
    portable_dir: str,
    messages: List[Dict[str, str]],
) -> Tuple[str, int]:
    """``(effect, exit code)`` of applying ``verb`` — the local half."""
    registry = SessionRegistry(registry_dir)
    session = registry.find_by_work_item(work_item)

    if verb in (START, RESUME):
        if session is not None and session.is_paused:
            registry.resume(work_item)
            messages.append(
                {
                    "stream": "out",
                    "text": strings.t("core.sessions.resumed", ref=work_item.ref),
                }
            )
            return "resumed", 0
        if verb == RESUME:
            messages.append(
                {
                    "stream": "err",
                    "text": (
                        strings.t("core.sessions.resume.not-paused", ref=work_item.ref)
                        if session is not None
                        else strings.t(
                            "core.sessions.resume.no-session", ref=work_item.ref
                        )
                    ),
                }
            )
            return "noop", 1
        if session is not None:
            messages.append(
                {
                    "stream": "out",
                    "text": strings.t(
                        "core.sessions.already-running",
                        ref=work_item.ref,
                        harness=session.harness,
                    ),
                }
            )
            return "running", 0
        return _spawn_for_start(work_item, config, registry_dir, portable_dir, messages)

    if verb == PAUSE:
        if registry.pause(work_item) is None:
            messages.append(
                {
                    "stream": "err",
                    "text": strings.t(
                        "core.sessions.pause.no-session", ref=work_item.ref
                    ),
                }
            )
            return "noop", 1
        messages.append(
            {
                "stream": "out",
                "text": strings.t("core.sessions.paused", ref=work_item.ref),
            }
        )
        return "paused", 0

    if verb == CLEANUP:
        return _cleanup(work_item, config, registry_dir, portable_dir, messages)

    # STOP
    if session is None:
        messages.append(
            {
                "stream": "err",
                "text": strings.t("core.sessions.stop.no-session", ref=work_item.ref),
            }
        )
        return "noop", 1
    dispatcher, _ = _dispatcher_for(config, registry_dir, portable_dir)
    try:
        dispatcher.close_session(session, reason="stopped from the CLI")
    finally:
        dispatcher.stop(timeout=5)
    messages.append(
        {
            "stream": "out",
            "text": strings.t("core.sessions.stopped", ref=work_item.ref),
        }
    )
    return "stopped", 0


def _cleanup(
    work_item: WorkItemRef,
    config: Optional[dict],
    registry_dir: str,
    portable_dir: str,
    messages: List[Dict[str, str]],
) -> Tuple[str, int]:
    """Release the work item's local resources, through the *daemon's* dispatcher.

    Not a second teardown implementation: the graph transition, the tmux kills
    and the workspace removal behave exactly as they do for a cleanup issued by
    comment. Reports each irreversible fact on its own line — losing a checkout
    means losing whatever was uncommitted in it, and that is not something an
    operator should have to infer from a summary count.

    Exit code 0 even when nothing was found (issue-186 R4.3): "there is nothing
    of this work item left on this machine" is the state the verb asks for, not
    a failure.
    """
    dispatcher, routing = _dispatcher_for(config, registry_dir, portable_dir)
    try:
        outcome = dispatcher.cleanup_work_item(
            work_item,
            reason="cleanup requested from the CLI",
            actor=_local_actor(),
            source="cli",
        )
    finally:
        dispatcher.stop(timeout=5)

    if TMUX in outcome.removed:
        messages.append(
            {
                "stream": "out",
                "text": strings.t(
                    "core.sessions.cleanup.tmux", endpoints=", ".join(outcome.endpoints)
                ),
            }
        )
    if WORKSPACE in outcome.removed:
        messages.append(
            {
                "stream": "out",
                "text": strings.t(
                    "core.sessions.cleanup.workspace", root=routing.workspace.root
                ),
            }
        )
    if SESSION in outcome.removed:
        messages.append(
            {"stream": "out", "text": strings.t("core.sessions.cleanup.session")}
        )
    for error in outcome.errors:
        messages.append(
            {"stream": "err", "text": strings.t("core.sessions.error", error=error)}
        )
    if not outcome.found:
        messages.append(
            {
                "stream": "err",
                "text": strings.t("core.sessions.cleanup.nothing", ref=work_item.ref),
            }
        )
        return "nothing-to-clean", 0
    messages.append(
        {
            "stream": "out",
            "text": strings.t("core.sessions.cleanup.done", ref=work_item.ref),
        }
    )
    return ("cleaned" if outcome.ok else "partial"), (0 if outcome.ok else 1)


def _spawn_for_start(
    work_item: WorkItemRef,
    config: Optional[dict],
    registry_dir: str,
    portable_dir: str,
    messages: List[Dict[str, str]],
) -> Tuple[str, int]:
    """Spawn a session for a start, through the *daemon's* dispatcher.

    Not a second spawn implementation: the workspace checkout, the harness
    trust pre-flight, the configured runner and the session announcement all
    behave exactly as they do for a start issued by comment. The synthesised
    event is marked ``labeled=True`` — local/API access to the control plane is
    a strictly higher privilege than commenting on an issue.

    The control record is armed *before* the spawn (the dispatcher's gate reads
    it) and cleared again on a failed spawn, so a start that could not run
    leaves nothing standing (owner decision on PR #107). An accepted start
    waiting at the first human gate stays armed without a harness session.
    """
    store = _control_store(config, portable_dir)
    dispatcher, routing = _dispatcher_for(config, registry_dir, portable_dir)
    if routing.spawn_on_unmatched == "never":
        messages.append(
            {
                "stream": "err",
                "text": strings.t("core.sessions.start.spawn-never"),
            }
        )
        dispatcher.stop(timeout=5)
        return "rejected", 1

    store.record(
        work_item,
        START,
        source="cli",
        actor=_local_actor(),
        instance=_instance(config).name,
    )
    routed = RoutedEvent(
        event="issues",
        action="control-start",
        delivery_id=f"cli-start-{uuid.uuid4()}",
        work_items=[work_item],
        payload={
            "action": "control-start",
            "repository": {"full_name": origin_repository(work_item, config)},
            "issue": {"number": work_item.number},
        },
        labeled=True,
    )
    messages.append(
        {
            "stream": "out",
            "text": strings.t("core.sessions.start.starting", ref=work_item.ref),
        }
    )
    try:
        dispatcher.handle(routed)
    finally:
        # Drains the work item's queue so the spawn runs to completion before
        # the registry is read back.
        dispatcher.stop(timeout=routing.dispatch_timeout_seconds)

    session = SessionRegistry(registry_dir).find_by_work_item(work_item)
    if session is None:
        if dispatcher.delivery_outcome(routed.delivery_id) == SETTLED_START_GATE:
            messages.append(
                {
                    "stream": "out",
                    "text": strings.t(
                        "core.sessions.start.waiting-gate", ref=work_item.ref
                    ),
                }
            )
            return "waiting", 0
        # Nothing came up, so leave nothing armed.
        store.clear(work_item)
        messages.append(
            {
                "stream": "err",
                "text": strings.t("core.sessions.start.failed", ref=work_item.ref),
            }
        )
        return "failed", 1
    messages.append(
        {
            "stream": "out",
            "text": strings.t(
                "core.sessions.start.started",
                harness=session.harness,
                ref=work_item.ref,
                target=session.tmux_target,
            ),
        }
    )
    return "spawned", 0


def _announce(
    work_item: WorkItemRef,
    verb: str,
    actor: str,
    messages: List[Dict[str, str]],
    cli_conf: Optional[dict] = None,
) -> None:
    """Record the action on the ticket (best-effort — never fails the action)."""
    config = _control_config(cli_conf)
    body = command_comment(verb, config, actor=actor, address=_instance(cli_conf).name)
    if work_item.provider == "jira":
        # The record on the Jira ticket (issue-475). Not a relay:
        # `command_comment` is already self-marked (the action was applied
        # locally), so `post_on_ticket` stamps it the-loop's own and both
        # ingresses ignore it — `relay=True` does not change that.
        from .tickets import post_on_ticket

        ok, error, _ = post_on_ticket(work_item, body, cli_conf, relay=True)
    else:
        ok, error = post_issue_comment(work_item, body, api=config.github)
    if ok:
        messages.append(
            {
                "stream": "out",
                "text": strings.t(
                    "core.sessions.commented",
                    keyword=config.keyword(verb),
                    ref=work_item.ref,
                ),
            }
        )
        eventlog.emit("control.announced", work_item=work_item.ref, command=verb)
        return
    messages.append(
        {
            "stream": "err",
            "text": strings.t(
                "core.sessions.comment-failed", ref=work_item.ref, error=error
            ),
        }
    )
    eventlog.emit(
        "control.announce_failed",
        level="warning",
        work_item=work_item.ref,
        command=verb,
        error=error,
    )


# -- environment refresh (issue-410) ---------------------------------------------

#: What an operator's relaunched agent is told, submitted into the resumed TUI. The
#: session's whole context survives the respawn, so this says only what changed —
#: and says it plainly, because an agent that cannot tell a relaunch from a crash
#: will spend a turn working out which one it was.
RESTART_NOTICE = prompts.load("sessions/restart-notice", inline=True)

#: The harness conversation ids the-loop itself writes (a uuid4). Validated before
#: it reaches an argv, the rule the dispatcher's resume path already applies.
_RESTART_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _declared_environment(
    config: Optional[dict],
) -> Optional[Tuple[envstate.SessionEnvironment, Tuple[int, ...]]]:
    """The session boundary right now (issue-482), or ``None`` when nothing is
    configured: what a pane is given, what it must not hold, and the env file's
    malformed line numbers."""
    return envstate.session_environment_and_lines(
        config or {}, cli_config.default_cli_config_path()
    )


def _restart_adapter(session: Session, config: Optional[dict]):
    """The adapter that reproduces ``session``'s own launch argv.

    Built from the arguments the registry **recorded at launch** rather than from
    a fresh read of the model/effort config: a relaunch refreshes the environment
    and nothing else, so a session must come back on the command line it went down
    on. Re-resolving the choice here would fold issue-410 into the separate
    frozen-launch-flags work item, silently.

    The interaction mode is not a recorded argument: like the dispatcher's own
    launches, the relaunch takes it from the config (issue-426), so a
    ``work-item``-mode session never comes back able to open a question menu.
    """
    from ..harness import build_adapters
    from ..harness_plugins import PluginConfig
    from ..interaction import InteractionConfig
    from ..trust import TrustConfig

    routing = _routing(config)
    adapters = build_adapters(
        harness_args={session.harness: list(session.harness_args)},
        trust=TrustConfig.from_mapping(routing.get("harnessTrust") or {}),
        plugins=PluginConfig.from_mapping(routing.get("harnessPlugins") or {}),
    )
    adapter = adapters.get(session.harness)
    if adapter is None:
        return None
    interaction = InteractionConfig.from_mapping(routing.get("interaction") or {})
    return adapter.with_unattended(interaction.unattended)


def _environment_row(
    session: Session,
    declared_values: envstate.SessionEnvironment,
    live_pids: Mapping[str, List[int]],
) -> Dict[str, Any]:
    """One session's environment as it stands: live pids, verdict, differing names.

    ``verdict`` is ``fresh``/``stale``/``unverified``/``not-running``. A session
    with several live panes is ``stale`` when **any** of them is: they all belong
    to the same work item, and one pane on a retired credential is the whole
    session broken.

    ``credentials`` (issue-533, R7.1) names each opted-in credential the first live
    pane holds, by fingerprint only.
    """
    # Each session is held to its own boundary: what its work item may inherit.
    declared_values = declared_values.for_work_item(session.work_item.ref)
    target = session.tmux_target
    pids = list(live_pids.get(target, [])) if target else []
    if not pids:
        return {
            "ref": session.work_item.ref,
            "tmuxTarget": target,
            "verdict": "not-running",
            "stale": [],
            "pids": [],
            "credentials": {},
        }
    verdicts: List[str] = []
    differing: List[str] = []
    for pid in pids:
        verdict, names = envstate.environ_matches_declared(declared_values, pid)
        verdicts.append(verdict)
        differing += [name for name in names if name not in differing]
    if "stale" in verdicts:
        overall = "stale"
    elif "fresh" in verdicts:
        # At least one pane answered and matched; an unreadable sibling pane is
        # not evidence of drift, and claiming drift the-loop has not observed is
        # exactly what R3.4 forbids.
        overall = "fresh"
    else:
        overall = "unverified"
    return {
        "ref": session.work_item.ref,
        "tmuxTarget": target,
        "verdict": overall,
        "stale": sorted(differing),
        "pids": pids,
        "credentials": _held_credentials(declared_values, pids),
    }


def _held_credentials(
    declared_values: envstate.SessionEnvironment, pids: Sequence[int]
) -> Dict[str, str]:
    """``{name: fingerprint}`` of the opted-in credentials a session's pane holds.

    Empty, with no ``/proc`` read, when no credential is configured (issue-533).
    """
    if not declared_values.credentials or not pids:
        return {}
    actual = envstate.process_environ(pids[0]) or {}
    return envstate.held_credentials(declared_values, actual)


def environment_drift(
    config: Optional[dict] = None,
    registry_dir: str = "",
    portable_dir: str = "",
) -> Dict[str, Any]:
    """How the running sessions compare with the environment the config declares.

    The read half of the restart (issue-410), with no side effect at all: what
    ``env.file`` says now, what each live pane actually holds, and the names where
    the two differ. ``the-loop status`` and ``sessions restart --dry-run`` are both
    renderings of this one answer.

    ``configured`` is false when no ``env.file`` is named — there is then nothing to
    compare against, every count is zero, and no caller may read that as "clean".
    """
    declared = _declared_environment(config)
    if declared is None:
        return {
            "configured": False,
            "running": 0,
            "stale": 0,
            "unverified": 0,
            "sessions": [],
        }
    declared_values = declared[0]
    # One tmux call for the whole fleet, not one per session: `status` calls this
    # on every invocation and is used as a keepalive primitive.
    live_pids = TmuxRunner().live_pane_pids_by_session()
    rows: List[Dict[str, Any]] = []
    registry = SessionRegistry(_registry_dir(config, registry_dir))
    for session in registry.list_sessions(status="active"):
        rows.append(_environment_row(session, declared_values, live_pids))
    running = [row for row in rows if row["verdict"] != "not-running"]
    return {
        "configured": True,
        "running": len(running),
        "stale": len([row for row in running if row["verdict"] == "stale"]),
        "unverified": len([row for row in running if row["verdict"] == "unverified"]),
        "sessions": rows,
    }


def _restart_selection(
    registry: SessionRegistry, refs: Sequence[str], all_sessions: bool
) -> Tuple[List[Session], List[Dict[str, Any]]]:
    """The sessions to act on, and a ``skipped`` row for each ref that has none."""
    if all_sessions:
        return (list(registry.list_sessions(status="active")), [])
    selected: List[Session] = []
    missing: List[Dict[str, Any]] = []
    for ref in refs:
        work_item = WorkItemRef.parse(ref)
        session = registry.find_by_work_item(work_item)
        if session is None:
            missing.append(
                {
                    "ref": work_item.ref,
                    "tmuxTarget": "",
                    "outcome": "skipped",
                    "detail": strings.t("core.sessions.restart.no-session"),
                    "stale": [],
                }
            )
            continue
        selected.append(session)
    return (selected, missing)


def _restart_held(
    registry: SessionRegistry, selected: Sequence[Session], all_sessions: bool
) -> Tuple[List[Session], List[Dict[str, Any]]]:
    """Take the saved and stood-down items out of a restart, with a row for each.

    A relaunch would make a silent item's session act again (issue-566 R5.4,
    R7.6). An item the operator named is ``refused``; under ``--all`` it is
    ``skipped`` and the rest of the fleet still rolls. ``--all`` selects running
    sessions only, so a held item's paused sessions are looked up here: the
    operator is told about every item the roll left alone for this reason.
    """
    candidates = list(selected)
    if all_sessions:
        candidates += registry.list_sessions(status="paused")
    kept: List[Session] = []
    rows: List[Dict[str, Any]] = []
    for session in candidates:
        hold = _ownership_hold(registry, session.work_item)
        if hold is None:
            if session in selected:
                kept.append(session)
            continue
        rows.append(
            {
                "ref": session.work_item.ref,
                "tmuxTarget": session.tmux_target,
                "outcome": "skipped" if all_sessions else "refused",
                "detail": _hold_reason(*hold),
                "stale": [],
            }
        )
    return (kept, rows)


def _restart_confirmed(
    registry: SessionRegistry,
    session: Session,
    declared_values: envstate.SessionEnvironment,
    config: Optional[dict],
    runner: TmuxRunner,
    dry_run: bool,
    all_sessions: bool,
) -> Tuple[Dict[str, Any], bool]:
    """:func:`_restart_one`, once the ticket confirmed this instance owns the
    item, with the item's lock held for the relaunch. ``(row, unconfirmed)``.

    :func:`_restart_held` took out the items the local record holds. This is
    for the item whose record still says "owner" after another instance took
    it: a relaunch there would wake a session that must stay silent. The row
    is the one a held item gets — ``refused`` when named, ``skipped`` under
    ``--all``.

    ``unconfirmed`` is true when the item was left alone because ownership
    could not be settled — the ticket could not be read, or another operation
    held the item — rather than because another instance owns it. The first
    is a failure of the run; the second is an answer.

    A dry run changes nothing, so it asks nothing: the check reads the ticket
    and, finding another owner, stands this instance down.
    """
    if dry_run:
        return _restart_one(session, declared_values, config, runner, dry_run), False
    try:
        with _confirmed_owner(registry, session.work_item, config):
            return (
                _restart_one(session, declared_values, config, runner, dry_run),
                False,
            )
    except OwnershipRefusal as refusal:
        row = {
            "ref": session.work_item.ref,
            "tmuxTarget": session.tmux_target,
            "outcome": "skipped" if all_sessions else "refused",
            "detail": str(refusal),
            "stale": [],
        }
        return row, refusal.standing in (UNCONFIRMED, BUSY)


def _restart_one(
    session: Session,
    declared_values: envstate.SessionEnvironment,
    config: Optional[dict],
    runner: TmuxRunner,
    dry_run: bool,
) -> Dict[str, Any]:
    """Relaunch one session in place and say what became of it.

    The order is the design's: a pane that is not running is left to ``start``, a
    conversation that cannot be resumed is left running rather than replaced with a
    blank one (R1.5 — losing twenty conversations is worse than a stale token), and
    only then is the pane respawned, probed and verified.
    """
    # Verified against this session's own boundary (issue-533): the runner resolves
    # the same one when it respawns, from the unresolved `declared_values`.
    resolved = declared_values.for_work_item(session.work_item.ref)
    row: Dict[str, Any] = {
        "ref": session.work_item.ref,
        "tmuxTarget": session.tmux_target,
        "outcome": "",
        "detail": "",
        "stale": [],
    }
    target = session.tmux_target
    if not target or not runner.live_pane_pids(target):
        row.update(
            outcome="skipped",
            detail=strings.t("core.sessions.restart.not-running"),
        )
        return row
    session_id = session.harness_session_id
    if not session_id or not _RESTART_SESSION_ID_RE.match(session_id):
        row.update(
            outcome="skipped",
            detail=strings.t("core.sessions.restart.not-resumable"),
        )
        return row
    adapter = _restart_adapter(session, config)
    if adapter is None:
        row.update(
            outcome="skipped",
            detail=strings.t(
                "core.sessions.restart.unknown-harness", harness=session.harness
            ),
        )
        return row
    try:
        adapter.interactive_resume_argv(RESTART_NOTICE, session_id)
    except UnsupportedRunnerError as exc:
        row.update(outcome="skipped", detail=str(exc))
        return row
    if dry_run:
        row.update(outcome="would-restart", detail="")
        return row
    result = runner.respawn_in(
        target,
        adapter,
        RESTART_NOTICE,
        cwd=session.cwd,
        session_id=session_id,
        work_item=session.work_item.ref,
    )
    if not result.ok:
        row.update(outcome="failed", detail=result.error)
        eventlog.emit(
            "session.restart_failed",
            level="error",
            work_item=session.work_item.ref,
            harness=session.harness,
            tmux_target=target,
            error=result.error,
        )
        return row
    tmux = _tmux_config(config)
    if not runner.survived(target, tmux.resume_probe_seconds):
        # The issue-89 rule: `claude --resume <id>` exits in well under a second
        # when it cannot resume, so a pane that is gone by now is a corpse. Said
        # so rather than reported as a success the operator would not re-check.
        row.update(
            outcome="failed",
            detail=strings.t("core.sessions.restart.exited"),
        )
        eventlog.emit(
            "session.restart_failed",
            level="error",
            work_item=session.work_item.ref,
            harness=session.harness,
            tmux_target=target,
            error="the relaunched harness did not survive the probe",
        )
        return row
    verdicts = [
        envstate.environ_matches_declared(resolved, pid)
        for pid in runner.live_pane_pids(target)
    ]
    differing = sorted({name for _, names in verdicts for name in names})
    if any(verdict == "stale" for verdict, _ in verdicts):
        row.update(outcome="stale", detail="", stale=differing)
    elif any(verdict == "fresh" for verdict, _ in verdicts):
        row.update(outcome="restarted", detail="")
    else:
        row.update(
            outcome="unverified",
            detail=strings.t("core.sessions.restart.unverified"),
        )
    eventlog.emit(
        "session.restarted",
        level="warning" if row["outcome"] == "stale" else "info",
        work_item=session.work_item.ref,
        harness=session.harness,
        tmux_target=target,
        outcome=row["outcome"],
        stale=", ".join(differing) or None,
    )
    return row


def restart_sessions(
    refs: Optional[Sequence[str]] = None,
    all_sessions: bool = False,
    dry_run: bool = False,
    config: Optional[dict] = None,
    registry_dir: str = "",
    portable_dir: str = "",
) -> Dict[str, Any]:
    """Relaunch running sessions on the session environment the config declares now.

    Since issue-482 that is the boundary, not the env file: the passthrough names with
    their current values, and every env-file and credential name kept out. A relaunch
    is also how a pane spawned by an earlier version, which still holds a token, is
    brought onto it.

    A session's environment is whatever tmux handed its pane when the pane was
    forked, so a credential rotation leaves the service on the new value and every
    running session on the old one — for as long as they run (issue-410). This is
    the verb that ends that state: re-read the file, replace the process in each
    pane while keeping its conversation, then **prove** each one landed on the new
    values and say so when it did not.

    Executed in-process rather than through the control-plane service, the rule
    ``reset`` established (issue-137): this is bootstrap-and-recovery for a
    deployment whose credentials have just changed, and routing it through the
    service would make the recovery depend on the thing it repairs. It is also
    irreducibly local — it replaces processes on this host.

    Returns the per-session rows, the counts, the ``messages`` the CLI renders and
    the exit code it should use. No value ever appears in any of them: a variable
    that differs is named, and identified by fingerprint alone (R5).
    """
    messages: List[Dict[str, str]] = []
    refs = list(refs or [])
    if bool(refs) == bool(all_sessions):
        messages.append(
            {
                "stream": "err",
                "text": strings.t("core.sessions.restart.name-one"),
            }
        )
        return {"sessions": [], "exitCode": 2, "messages": messages}
    declared = _declared_environment(config)
    if declared is None:
        messages.append(
            {
                "stream": "err",
                "text": strings.t("core.sessions.restart.no-env-file"),
            }
        )
        return {"sessions": [], "exitCode": 2, "messages": messages}
    declared_values, invalid_lines = declared
    if invalid_lines:
        messages.append(
            {
                "stream": "err",
                "text": strings.t(
                    "core.sessions.restart.malformed-lines",
                    lines=", ".join(
                        strings.t("core.sessions.restart.line", n=n)
                        for n in invalid_lines
                    ),
                ),
            }
        )
    registry = SessionRegistry(_registry_dir(config, registry_dir))
    selected, rows = _restart_selection(registry, refs, all_sessions)
    selected, held = _restart_held(registry, selected, all_sessions)
    rows.extend(held)
    # The values the respawned panes are handed — the whole point of the verb, and
    # the one parse of the file the whole run uses, so every session in a roll lands
    # on the same bytes even if the file is rewritten underneath it.
    runner = TmuxRunner(
        env_provider=lambda: declared_values,
        credentials_dir=_layout(config).session_credentials_dir,
    )
    forward = declared_values.forward
    counts = dict(
        n=len(selected),
        forward_n=len(forward),
        forward=", ".join(sorted(forward)),
        removed_n=len(declared_values.remove),
        removed=", ".join(declared_values.remove),
    )
    messages.append(
        {
            "stream": "out",
            "text": (
                (
                    strings.t(
                        "core.sessions.restart.summary-checking",
                        n=counts["n"],
                        forward_n=counts["forward_n"],
                        forward=counts["forward"],
                        removed_n=counts["removed_n"],
                        removed=counts["removed"],
                    )
                    if dry_run
                    else strings.t(
                        "core.sessions.restart.summary-restarting",
                        n=counts["n"],
                        forward_n=counts["forward_n"],
                        forward=counts["forward"],
                        removed_n=counts["removed_n"],
                        removed=counts["removed"],
                    )
                )
                + (
                    strings.t(
                        "core.sessions.restart.handing-over",
                        names=", ".join(c.name for c in declared_values.credentials),
                    )
                    if declared_values.credentials
                    else ""
                )
            ),
        }
    )
    unconfirmed = 0
    for session in selected:
        row, unsettled = _restart_confirmed(
            registry,
            session,
            declared_values,
            config,
            runner,
            dry_run,
            all_sessions,
        )
        rows.append(row)
        unconfirmed += 1 if unsettled else 0
    for row in rows:
        messages.append({"stream": "out", "text": _restart_line(row, declared_values)})
    failed = [row for row in rows if row["outcome"] in ("failed", "stale")]
    if failed:
        messages.append(
            {
                "stream": "err",
                "text": strings.t("core.sessions.restart.failed", n=len(failed)),
            }
        )
    unverified = [row for row in rows if row["outcome"] == "unverified"]
    if unverified:
        messages.append(
            {
                "stream": "err",
                "text": strings.t(
                    "core.sessions.restart.unverified-count", n=len(unverified)
                ),
            }
        )
    if unconfirmed:
        messages.append(
            {
                "stream": "err",
                "text": strings.t(
                    "core.sessions.restart.unconfirmed-count", n=unconfirmed
                ),
            }
        )
    # A held item that was named is a refusal; under --all it is only skipped.
    # An item left alone because its ownership could not be confirmed is a
    # failure either way: the roll did not do what was asked, for no answer.
    refused = any(row["outcome"] == "refused" for row in rows)
    return {
        "sessions": rows,
        "declared": sorted(declared_values.forward),
        "removed": list(declared_values.remove),
        "fingerprints": {
            name: envstate.fingerprint(value)
            for name, value in sorted(declared_values.forward.items())
        },
        "dryRun": dry_run,
        "exitCode": 1 if failed or refused or unconfirmed else 0,
        "messages": messages,
    }


def _restart_line(
    row: Mapping[str, Any], declared_values: envstate.SessionEnvironment
) -> str:
    """One rendered row. Names a differing variable; never prints its value."""
    line = f"{row['ref']:<40} {row['outcome']}"
    if row.get("ref"):
        declared_values = declared_values.for_work_item(row["ref"])
    if row.get("stale"):
        line += strings.t(
            "core.sessions.restart.still-differing",
            names=", ".join(_wanted(name, declared_values) for name in row["stale"]),
        )
    elif row.get("detail"):
        line += f" — {row['detail']}"
    return line


def _wanted(name: str, declared_values: envstate.SessionEnvironment) -> str:
    """How a differing name is rendered: a fingerprint, or "must be absent"."""
    if name in declared_values.forward:
        return strings.t(
            "core.sessions.restart.wanted",
            name=name,
            fingerprint=envstate.fingerprint(declared_values.forward[name]),
        )
    if name in declared_values.inherit:
        return strings.t(
            "core.sessions.restart.wanted",
            name=name,
            fingerprint=envstate.fingerprint(declared_values.inherit[name]),
        )
    return strings.t("core.sessions.restart.held", name=name)
