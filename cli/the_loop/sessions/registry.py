"""Durable, concurrency-safe registry linking work items to harness sessions.

One JSON file per session under the registry directory (default
``.the-loop/sessions/``, git-ignored) so entries are human-inspectable and
concurrent sessions never contend on a shared file. Writes are atomic
(tempfile + ``os.replace``). Stdlib only.

That directory is **shared** session-related state rather than this module's own
(issue-106 put the poll state and the control records there too), so listing
recognises the files the registry wrote — ``<slug>.json`` — and leaves the rest
alone (issue-111).

A work item's record also carries its **pull requests** (issue-172): one entry
per PR that delivers it, each an endpoint in its own right — and, when
``routing.tmux.sessionPerPr`` makes that PR a candidate *and* a checkout of its
own can be prepared for it, its own tmux session and harness conversation. That
list is the routing decision written down, so which session owns a PR's events
stops being a value recomputed from ``gh`` on every event.

One file per work item is the point: everything about a work item — its own
session, every PR delivering it, and every tmux/harness conversation involved —
is answerable by reading one record (PR #173 review).

Spec: docs/specs/issue-15/design.md §1 (requirement R2),
docs/specs/issue-172/design.md.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Any, Dict, Iterator, List, Optional, Union

from .. import eventlog, runlock
from .refs import (  # noqa: F401 — re-exported: callers import these from here
    DEFAULT_GITHUB_HOST,
    is_github_host,
    is_github_name,
    scheme_for,
)

logger = logging.getLogger("the-loop.sessions")

# One thread of this process at a time merges a record: `flock` excludes other
# processes, and a thread lock in front spares each thread a wait on the file.
_MERGE_LOCK = threading.Lock()

# How many processed delivery ids each session keeps (restart-surviving dedup).
_RECENT_DELIVERIES_CAP = 50

#: The record shape on disk (issue-368): one work item, its channel cursors, and
#: a map of endpoints keyed by the ref each serves. A record without this key is
#: the pre-issue-368 shape — read as it was, rewritten as this on its next save.
RECORD_VERSION = 2

_SCHEME_HOST_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://(?:[^@/]+@)?([^/:]+(?::\d+)?)")

# The characters tmux rewrites in a session name, because they are its own target
# grammar (`session:window.pane`). See `tmux_session_name`.
_TMUX_TARGET_SYNTAX_RE = re.compile(r"[.:]")


def tmux_session_name(name: str) -> str:
    """``name`` as tmux would spell it — tmux's own ``session_check_name``.

    tmux rewrites ``.`` and ``:`` to ``_`` when it creates a session, because
    both are its target grammar (``session:window.pane``). Asking for
    ``loop-github-octo-foo.js-15`` therefore *creates* ``loop-…foo_js-15``, and
    handing the dotted spelling back is worse than a miss: tmux re-parses it into
    a different kind of target (``has-session -t loop-a.b-15`` answers ``can't
    find pane: b-15``). So the-loop never holds the pre-rewrite spelling — it
    applies tmux's rule at the two points a name enters: where one is minted
    (:meth:`the_loop.runner.TmuxRunner.target_for`) and where one is admitted
    from the registry (:meth:`Session.__post_init__`), which is what makes a
    record written before issue-154 address the session tmux actually created.

    Pure, total and idempotent. Note the rewrite is *not* injective — work items
    whose slugs differ only in a ``.``/``_`` position share one name — but neither
    is tmux's own namespace, which cannot host both at once either
    (docs/specs/issue-154/bugfix.md § Out of scope).
    """
    return _TMUX_TARGET_SYNTAX_RE.sub("_", name)


def host_from_url(url: str, default: str = DEFAULT_GITHUB_HOST) -> str:
    """The host in an ``html_url``/``clone_url``, or ``default`` when there is none.

    Both ingresses know which host an event came from — a webhook payload
    carries the repository's ``html_url``, and a polled item carries its own —
    so a work item on GitHub Enterprise can be identified as such at the point
    it enters the-loop, rather than assumed to be on github.com (issue-130
    review).
    """
    match = _SCHEME_HOST_RE.match(url or "")
    return match.group(1) if match else default


# The registry directory is shared session-related state, not this class's
# private space: the poll state sits beside these files by design (issue-106,
# ``state.StateLayout.poll_state``) and the control records in a subdirectory. So
# a directory scan must recognise the files the registry itself *wrote* rather
# than assume every ``*.json`` is a session record — otherwise a healthy
# neighbour is reported as a corrupt entry on every listing (issue-111).
# ``_write`` names each file ``<slug>.json`` and :attr:`WorkItemRef.slug` always
# ends in ``-<number>``, so this is a deliberate *superset* of what the registry
# produces: a session file can never fail it (the direction that matters — a
# false negative would hide a live session), while a name-shaped stranger that
# slips through is simply read and reported like any unparseable file.
_REGISTRY_FILE_RE = re.compile(r"[A-Za-z0-9._-]+-\d+\.json")

# Statuses that mean "this work item still has a session". A paused session
# (issue-106) is deliberately one of them: it is suppressed, not gone, so
# nothing may spawn a second session for the same work item while it exists.
LIVE_STATUSES = ("active", "paused")

#: This instance's standing for the work item — ``owner``, ``saved`` or
#: ``stood-down`` — and what it last read from the lease (issue-566). The section
#: is :mod:`the_loop.ownership_local`'s; it is named here because the registry
#: rewrites the whole file from a :class:`Session` on every transition and must
#: carry forward what it does not own.
OWNERSHIP = "ownership"

#: The sections of a record that are not sessions and that no :class:`Session`
#: holds. A write keeps them as they are on disk; only
#: :meth:`SessionRegistry.write_section` changes one.
CARRIED_SECTIONS = (OWNERSHIP,)


class RegistryError(Exception):
    """A registry invariant was violated (e.g. duplicate active session)."""


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class WorkItemRef:
    """A provider-qualified work-item reference, e.g. ``github:owner/repo#15``.

    The fields are the same for every provider; how a ref parses, renders, slugs,
    links and names its spec folder is its provider's
    :class:`~the_loop.sessions.refs.RefScheme` (issue-475). A ``github:`` ref is
    ``github:[<host>/]<owner>/<repo>#<n>``, exactly as before; a ``jira:`` ref is
    ``jira:<site>/<KEY>-<n>`` — the site in :attr:`host`, the project key in
    :attr:`owner`, and :attr:`repo` empty.
    """

    provider: str
    owner: str
    repo: str
    number: int
    host: str = ""  # "" means the provider's default (see DEFAULT_GITHUB_HOST)

    def __post_init__(self) -> None:
        # Normalised so two refs for the same work item are equal (and hash
        # alike) whether or not the caller spelled the default host out. They
        # key the session registry and the poll ledger, so an unnormalised
        # duplicate would be a second identity for one work item.
        default = scheme_for(self.provider).default_host()
        if default and not self.host:
            object.__setattr__(self, "host", default)

    @property
    def default_host(self) -> bool:
        """Whether this ref's host is the provider's default (so it is unwritten)."""
        default = scheme_for(self.provider).default_host()
        return not default or self.host == default

    @property
    def path(self) -> str:
        """``[<host>/]<owner>/<repo>`` — the host only when it is not the default.

        A Jira ref's path is ``<site>/<KEY>``.
        """
        return scheme_for(self.provider).path(self)

    @property
    def ref(self) -> str:
        return scheme_for(self.provider).render(self)

    @property
    def url(self) -> str:
        """The work item's browser URL, or ``""`` when none can be derived.

        The ref is the machine's name for a work item; this is the human's link to
        it (issue-130). Both are kept: a URL carries no provider prefix and cannot
        be parsed back into a ref without knowing each provider's layout. Derived,
        never guessed — a provider with no URL layout yields ``""``.
        """
        return scheme_for(self.provider).url(self)

    @property
    def slug(self) -> str:
        """Filesystem-safe form used as the registry file name.

        Always ends in ``-<number>``, which is what the registry's file filter
        relies on (``_REGISTRY_FILE_RE``).
        """
        return scheme_for(self.provider).slug(self)

    @property
    def spec_id(self) -> Optional[str]:
        """The spec-directory id: ``issue-<n>`` on GitHub, ``jira-<key>-<n>`` on
        Jira (issue-475, R2), ``None`` for a provider with no convention."""
        return scheme_for(self.provider).spec_id(self)

    @classmethod
    def parse(cls, ref: str) -> "WorkItemRef":
        """``ref`` as a work item, through its provider prefix's scheme."""
        provider = ref.strip().partition(":")[0]
        return scheme_for(provider).parse(ref)


@dataclass
class Session:
    """One harness session, and the work item or pull request it serves.

    Two roles, one type, on purpose (issue-172, PR #173 review). A **record** is
    a work item's session — the file in the registry directory. An **endpoint**
    is one addressable harness conversation, and a record holds one for the work
    item itself plus one per pull request in :attr:`pull_requests`. A PR endpoint
    is a ``Session`` whose ``work_item`` is the PR's ref, which is what lets the
    whole dispatch path — deliver, respawn, resume, close — operate on either
    without knowing which it has.

    Only a record carries :attr:`pull_requests`; endpoints nested inside one
    always have it empty. The nesting is one level deep and stays that way: a PR
    does not have pull requests.
    """

    work_item: WorkItemRef
    harness: str  # "claude" | "codex" | "cursor"
    harness_session_id: str  # claude session_id | cursor chat id
    cwd: str  # where resume must run (worktree-aware)
    status: str = "active"  # active | paused (issue-106) | closed
    created_at: str = ""
    last_event_at: Optional[str] = None
    # tmux session name hosting this session; "" until one is spawned (a
    # self-registered record gets its tmux session on first dispatch). The
    # per-record runner selector was removed with the process runner
    # (issue-156): tmux is the only runner.
    tmux_target: str = ""
    recent_deliveries: List[str] = field(default_factory=list)
    #: What this session was actually LAUNCHED as (issue-358). ``model`` and
    #: ``effort`` are the work item's frozen choices, ``harness_args`` the argv
    #: they merged into — recorded so a human can answer "what is this running
    #: on?" from `the-loop sessions list` instead of attaching to a pane, and so
    #: the dispatcher can notice that a session is running on something other
    #: than what the work item now resolves to.
    model: str = ""
    effort: str = ""
    harness_args: List[str] = field(default_factory=list)
    #: Endpoints for the pull requests delivering this work item (issue-172).
    #: Empty on an endpoint; empty on a record until a PR event routes here.
    #:
    #: In memory this is still a list of endpoints, because every caller — the
    #: dispatcher, `sessions list`, the control plane — asks the record for the
    #: endpoint serving a ref. **On disk** (issue-368) the record is a map keyed
    #: by that ref, holding handles alone: the pull request's repository, number,
    #: URL and upstream state are the repository's facts and live once, in
    #: `work-item-state.json`'s `pullRequests[]`, joined by the same ref.
    pull_requests: List["Session"] = field(default_factory=list)
    #: What this machine has already mirrored of the work item's channel
    #: conversations (issue-368, R5.1): ``{"slack": {"cursors": {thread: ts}}}``.
    #: A cursor is a statement about THIS deployment — carried elsewhere it
    #: would suppress replies the other machine never processed — so it sits
    #: with the handles rather than in the portable record beside the binding.
    #: Only ever set on a record; an endpoint carries none.
    channels: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # `tmuxTarget` is the name **tmux uses**, never the one the-loop asked
        # for. Normalising here rather than only where names are minted is what
        # makes a record written before issue-154 — holding the pre-rewrite
        # spelling of a session tmux had already renamed — address the real
        # session on the next read, with no migration and nothing to rename.
        if self.tmux_target:
            self.tmux_target = tmux_session_name(self.tmux_target)

    def to_dict(self) -> dict:
        item = self.work_item
        data = {
            "workItem": {
                "ref": item.ref,
                "provider": item.provider,
                "owner": item.owner,
                "repo": item.repo,
                "number": item.number,
            },
            "harness": self.harness,
            "harnessSessionId": self.harness_session_id,
            "cwd": self.cwd,
            "status": self.status,
            "createdAt": self.created_at,
            "lastEventAt": self.last_event_at,
            "tmuxTarget": self.tmux_target,
            "recentDeliveries": self.recent_deliveries,
        }
        # Absent rather than empty (issue-358), the rule `pullRequests` already
        # follows: every record written before this change round-trips
        # byte-identically, and a reader can tell "launched with nothing extra"
        # from "written before the-loop recorded this".
        if self.model:
            data["model"] = self.model
        if self.effort:
            data["effort"] = self.effort
        if self.harness_args:
            data["harnessArgs"] = list(self.harness_args)
        url = item.url
        if url:
            # The human's link to the thing this endpoint serves — same
            # derive-never-guess rule the portable record follows.
            data["url"] = url
        if self.pull_requests:
            # Absent rather than `[]` on a record with no PRs, so every session
            # file written before issue-172 round-trips byte-identically.
            data["pullRequests"] = [pr.to_dict() for pr in self.pull_requests]
        return data

    # -- the record on disk (issue-368) ----------------------------------------
    #
    # `to_dict` above is the **view**: what `sessions list`, the API and the
    # control plane read, with the work item spelled out and the pull requests
    # nested. The two methods below are the **file**: a map of endpoints keyed by
    # the ref each serves, holding handles and nothing else. The owner's review
    # on PR #369 is the rule — a pull request's repository, number, URL and
    # upstream state are recorded once, in `work-item-state.json`, and this file
    # (which must never travel) knows only the ref that joins them.

    def endpoint_dict(self) -> dict:
        """One endpoint's handles — no identity, no derived fields."""
        data: Dict[str, Any] = {
            "harness": self.harness,
            "harnessSessionId": self.harness_session_id,
            "cwd": self.cwd,
            "status": self.status,
            "createdAt": self.created_at,
            "lastEventAt": self.last_event_at,
            "tmuxTarget": self.tmux_target,
            "recentDeliveries": self.recent_deliveries,
        }
        # Absent rather than empty (issue-358): a reader can tell "launched with
        # nothing extra" from "written before the-loop recorded this".
        if self.model:
            data["model"] = self.model
        if self.effort:
            data["effort"] = self.effort
        if self.harness_args:
            data["harnessArgs"] = list(self.harness_args)
        return data

    def record_dict(self) -> dict:
        """The whole record as it is written: the work item's ref, this
        machine's channel cursors, and one entry per session it holds."""
        sessions: Dict[str, Any] = {self.work_item.ref: self.endpoint_dict()}
        for pr in self.pull_requests:
            sessions[pr.work_item.ref] = pr.endpoint_dict()
        record: Dict[str, Any] = {
            "version": RECORD_VERSION,
            "workItem": self.work_item.ref,
        }
        if self.channels:
            record["channels"] = self.channels
        record["sessions"] = sessions
        return record

    @classmethod
    def endpoint_from_dict(cls, ref: str, data: dict) -> "Session":
        """One endpoint, from its key and its handles."""
        return cls(
            work_item=WorkItemRef.parse(ref),
            harness=str(data.get("harness") or ""),
            harness_session_id=str(data.get("harnessSessionId") or ""),
            cwd=str(data.get("cwd") or ""),
            status=str(data.get("status") or "active"),
            created_at=str(data.get("createdAt") or ""),
            last_event_at=data.get("lastEventAt"),
            tmux_target=str(data.get("tmuxTarget") or ""),
            recent_deliveries=[str(d) for d in (data.get("recentDeliveries") or [])],
            model=str(data.get("model") or ""),
            effort=str(data.get("effort") or ""),
            harness_args=[str(a) for a in (data.get("harnessArgs") or [])],
        )

    @classmethod
    def record_from_dict(cls, data: dict) -> "Session":
        """A record from either shape — the map, or the pre-issue-368 file.

        Read old, write new: a record written before this change (identity and
        handles at the top level, `pullRequests` a list of endpoints carrying a
        second copy of each pull request) loads into the same object and is
        rewritten as a map on its next save. Nothing is lost and nothing is
        migrated in bulk.
        """
        sessions = data.get("sessions")
        if not isinstance(sessions, dict):
            return cls.from_dict(data)
        own_ref = str(data.get("workItem") or "")
        if not own_ref:
            raise KeyError("workItem")
        record = cls.endpoint_from_dict(own_ref, sessions.get(own_ref) or {})
        channels = data.get("channels")
        record.channels = dict(channels) if isinstance(channels, dict) else {}
        for ref, endpoint in sessions.items():
            if str(ref) == own_ref or not isinstance(endpoint, dict):
                continue
            try:
                record.pull_requests.append(cls.endpoint_from_dict(str(ref), endpoint))
            except (ValueError, KeyError, TypeError) as exc:
                # The `from_dict` rule: a hand-edited entry degrades to "that
                # pull request is unrecorded", never takes the record down.
                logger.debug("skipping unreadable session entry %r: %s", ref, exc)
        return record

    @classmethod
    def from_dict(cls, data: dict) -> "Session":
        # One level only: a nested endpoint's own `pullRequests` is dropped
        # rather than recursed into, so a hand-edited record cannot build a
        # tree for the resolver to walk. An entry that does not parse is
        # skipped for the same reason `_read` skips an unreadable file — a
        # hand-edited PR entry must degrade to "that PR is unrecorded", never
        # take the work item's own session down with it.
        pull_requests = []
        for pr in data.get("pullRequests") or []:
            try:
                pull_requests.append(cls.from_dict({**(pr or {}), "pullRequests": []}))
            except (ValueError, KeyError, TypeError) as exc:
                logger.debug("skipping unreadable pullRequests entry: %s", exc)
        return cls(
            work_item=WorkItemRef.parse(data["workItem"]["ref"]),
            harness=data["harness"],
            harness_session_id=data["harnessSessionId"],
            cwd=data["cwd"],
            status=data.get("status", "active"),
            created_at=data.get("createdAt", ""),
            last_event_at=data.get("lastEventAt"),
            # A legacy record's "runner" key (pre-issue-156) is ignored: there
            # is nothing left to branch on.
            tmux_target=data.get("tmuxTarget", ""),
            recent_deliveries=list(data.get("recentDeliveries") or []),
            model=str(data.get("model") or ""),
            effort=str(data.get("effort") or ""),
            harness_args=[str(a) for a in (data.get("harnessArgs") or [])],
            pull_requests=pull_requests,
        )

    @property
    def is_live(self) -> bool:
        """Whether this session still owns its work item (active or paused)."""
        return self.status in LIVE_STATUSES

    @property
    def is_paused(self) -> bool:
        return self.status == "paused"

    def endpoint_for(self, ref: Union[str, WorkItemRef]) -> Optional["Session"]:
        """The endpoint serving ``ref`` — this session itself, or one of its PRs.

        ``None`` when ``ref`` is neither. Identity is by ref string, so a caller
        holding a freshly-parsed ref finds the endpoint a previous cycle wrote.
        """
        wanted = _as_ref(ref).ref
        if self.work_item.ref == wanted:
            return self
        for pr in self.pull_requests:
            if pr.work_item.ref == wanted:
                return pr
        return None

    def owns(self, ref: Union[str, WorkItemRef]) -> bool:
        """Whether this record serves ``ref`` — as itself or as one of its PRs."""
        return self.endpoint_for(ref) is not None


def _as_ref(work_item: Union[str, WorkItemRef]) -> WorkItemRef:
    if isinstance(work_item, WorkItemRef):
        return work_item
    return WorkItemRef.parse(work_item)


#: What a registry publisher is told (issue-496): ``("claim", ref, "")`` when a session
#: is registered, ``("release", ref, "")`` when one closes (a PR endpoint included),
#: ``("link", pr_ref, owner_ref)`` when a pull request is recorded as delivering a work
#: item. The gateway client sets one; a registry with none publishes nothing.
RegistryPublisher = Callable[[str, str, str], None]


class SessionRegistry:
    """File-per-session store under ``root`` with atomic writes."""

    #: Set by the gateway client (issue-496); ``None`` publishes nothing.
    publisher: Optional[RegistryPublisher] = None

    def __init__(self, root: Union[str, Path]):
        self.root = Path(root)

    def _publish(self, event: str, ref: str, other: str = "") -> None:
        publisher = self.publisher
        if publisher is None:
            return
        try:
            publisher(event, ref, other)
        except Exception:  # noqa: BLE001 — a registration never fails on its publisher
            logger.exception("registry publisher failed on %s %s", event, ref)

    # -- storage primitives ----------------------------------------------------

    def _path_for(self, item: WorkItemRef) -> Path:
        return self.root / f"{item.slug}.json"

    def _write_json(self, target: Path, payload: dict) -> None:
        """Atomically replace ``target`` with ``payload`` (tempfile + rename)."""
        self.root.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(self.root), suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as handle:
                json.dump(payload, handle, indent=2)
                handle.write("\n")
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
            raise

    @contextmanager
    def _merging(self) -> Iterator[None]:
        """Hold the registry's write lock for one read-merge-replace of a record.

        A record has two writers that each own a part of it — the sessions
        (:meth:`_write`) and a carried section (:meth:`write_section`) — and
        each rewrites the whole file, keeping the other's part as it reads it.
        Without a lock around "read the other part, write the file" a session
        transition and a standing written at the same moment lose one of the
        two. This lock makes that step atomic, across threads and processes.

        It is an ``flock`` on the registry directory itself, so it adds no
        file. It is a leaf: held for one small read and one rename, never
        while anything else is waited for, and no other lock is taken under
        it — so it cannot deadlock with the work item's own lock, which a
        caller may or may not hold and which is held for much longer.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        with _MERGE_LOCK:
            if not runlock.HAVE_FLOCK:
                yield
                return
            fd = os.open(str(self.root), os.O_RDONLY)
            try:
                runlock.fcntl.flock(fd, runlock.fcntl.LOCK_EX)
                yield
            finally:
                os.close(fd)  # closing the descriptor releases the lock

    def _write(self, session: Session) -> None:
        path = self._path_for(session.work_item)
        payload = session.record_dict()
        with self._merging():
            # A Session knows nothing of the carried sections, so a transition
            # that rewrote the file from one alone would un-save a saved item.
            # Read here, under the lock, so a section written a moment ago is
            # the one carried.
            existing = self._raw(path) or {}
            for name in CARRIED_SECTIONS:
                if isinstance(existing.get(name), dict):
                    payload[name] = existing[name]
            self._write_json(path, payload)

    def _raw(self, path: Path) -> Optional[dict]:
        """The file as written, or ``None`` when it is absent or unreadable."""
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _read(self, path: Path) -> Optional[Session]:
        try:
            data = json.loads(path.read_text())
            if isinstance(data, dict) and data.get("sessions") == {}:
                # A carried section with no session beside it (issue-566): the
                # item is known here, and nothing is running for it. Reading it
                # as a session would make the duplicate guard refuse a spawn.
                return None
            return Session.record_from_dict(data)
        except (OSError, ValueError, KeyError) as exc:
            logger.warning("skipping unreadable registry file %s: %s", path, exc)
            return None

    # -- the parts of a record that are not sessions: read one, replace one --------

    def section(
        self, work_item: Union[str, WorkItemRef], name: str
    ) -> Optional[Dict[str, Any]]:
        """One carried section of the work item's record, or ``None``.

        ``None`` covers every way of not having one — no file, an unreadable
        file, a record written before the section existed, a value that is not
        a mapping — because each of them means the same thing to the caller:
        nothing is recorded here.
        """
        value = (self._raw(self._path_for(_as_ref(work_item))) or {}).get(name)
        return dict(value) if isinstance(value, dict) else None

    def write_section(
        self,
        work_item: Union[str, WorkItemRef],
        name: str,
        value: Optional[Dict[str, Any]],
    ) -> None:
        """Set one carried section, or remove it with ``None``.

        The sessions are left exactly as they are on disk at the moment of the
        write (:meth:`_merging`). A work item with no
        record gets one that holds the section and no session, and a record
        left with neither is deleted rather than kept as an empty husk.
        """
        if name not in CARRIED_SECTIONS:
            raise ValueError(f"{name!r} is not a carried section of a session record")
        item = _as_ref(work_item)
        path = self._path_for(item)
        if value is None and not path.exists():
            return  # nothing to remove, and no directory is made for it
        # The sessions are read under the lock, so a transition written a
        # moment ago is the one kept.
        with self._merging():
            record = self._raw(path)
            if record is None:
                if value is None:
                    return
                record = {
                    "version": RECORD_VERSION,
                    "workItem": item.ref,
                    "sessions": {},
                }
            if value is None:
                if record.pop(name, None) is None:
                    return
                if record.get("sessions") == {} and not any(
                    section in record for section in CARRIED_SECTIONS
                ):
                    path.unlink(missing_ok=True)
                    return
            else:
                record[name] = dict(value)
            self._write_json(path, record)

    # -- public API (design.md §1) ----------------------------------------------

    def register(self, session: Session, force: bool = False) -> Session:
        """Persist ``session``. One active session per work item (R2.3)."""
        existing = self.find_by_work_item(session.work_item)
        if existing is not None and not force:
            raise RegistryError(
                f"an active session already exists for {session.work_item.ref} "
                f"(harness={existing.harness}, id={existing.harness_session_id}); "
                "use force to replace it"
            )
        if not session.created_at:
            session.created_at = _utcnow()
        self._write(session)
        logger.info(
            "registered session %s -> %s:%s (cwd=%s)",
            session.work_item.ref,
            session.harness,
            session.harness_session_id,
            session.cwd,
        )
        eventlog.emit(
            "session.registered",
            work_item=session.work_item.ref,
            harness=session.harness,
            harness_session_id=session.harness_session_id,
            cwd=session.cwd,
            replaced=bool(existing is not None and force) or None,
        )
        self._publish("claim", session.work_item.ref)
        return session

    def find_by_work_item(
        self, work_item: Union[str, WorkItemRef], include_closed: bool = False
    ) -> Optional[Session]:
        """Return the **live** session for the work item, if any.

        Live is ``active`` *or* ``paused`` (issue-106): a paused session is
        suppressed, not gone, so every caller asking "does this work item have a
        session?" — the duplicate-registration guard, dispatch matching, the
        poller — correctly counts it as one. The few callers that must tell them
        apart read :attr:`Session.is_paused`.

        ``include_closed`` also returns a closed record — used by
        ``sessions attach`` to reach a tmux session retained after the work
        completed (issue-86). Dispatch never passes it: a closed session is
        not a routing target.
        """
        path = self._path_for(_as_ref(work_item))
        if not path.is_file():
            return None
        session = self._read(path)
        if session is None or not (session.is_live or include_closed):
            return None
        return session

    def list_sessions(self, status: Optional[str] = None) -> List[Session]:
        """Every session in the registry directory, optionally filtered by status.

        Only the files the registry wrote are considered (``_REGISTRY_FILE_RE``):
        the directory is shared with other session-related state, and a
        neighbour is not a corrupt entry.
        """
        sessions = []
        if self.root.is_dir():
            for path in sorted(self.root.glob("*.json")):
                if not _REGISTRY_FILE_RE.fullmatch(path.name):
                    # Someone else's file in a directory we share — not corruption.
                    logger.debug("ignoring non-registry file %s", path)
                    continue
                session = self._read(path)
                if session is not None and (status is None or session.status == status):
                    sessions.append(session)
        return sessions

    def pause(self, work_item: Union[str, WorkItemRef]) -> Optional[Session]:
        """Suppress delivery to this work item's session (issue-106).

        Returns the paused session, or ``None`` when there was no live session
        (or it was already paused) — the caller reports that as a no-op rather
        than an error: pausing something that is not running is not a failure.
        """
        session = self.find_by_work_item(work_item)
        if session is None or session.is_paused:
            return None
        session.status = "paused"
        self._write(session)
        logger.info("paused session %s", session.work_item.ref)
        eventlog.emit(
            "session.paused",
            work_item=session.work_item.ref,
            harness=session.harness,
            harness_session_id=session.harness_session_id,
        )
        return session

    def resume(self, work_item: Union[str, WorkItemRef]) -> Optional[Session]:
        """Return a paused session to ``active``; ``None`` when none was paused.

        Nothing is replayed: events suppressed while paused are not queued up
        (the harness re-reads the thread itself, as it does for anything that
        happened before its session existed).
        """
        session = self.find_by_work_item(work_item)
        if session is None or not session.is_paused:
            return None
        session.status = "active"
        self._write(session)
        logger.info("resumed session %s", session.work_item.ref)
        eventlog.emit(
            "session.resumed",
            work_item=session.work_item.ref,
            harness=session.harness,
            harness_session_id=session.harness_session_id,
        )
        return session

    def close(self, work_item: Union[str, WorkItemRef]) -> bool:
        """Mark the session closed. Returns False when nothing was live.

        Closes a ``paused`` session as readily as an ``active`` one — pausing
        must never leak an agent past the end of its work item.
        """
        session = self.find_by_work_item(work_item)
        if session is None:
            return False
        session.status = "closed"
        self._write(session)
        logger.info("closed session %s", session.work_item.ref)
        eventlog.emit(
            "session.closed",
            work_item=session.work_item.ref,
            harness=session.harness,
            harness_session_id=session.harness_session_id,
        )
        self._publish("release", session.work_item.ref)
        for endpoint in session.pull_requests:
            self._publish("release", endpoint.work_item.ref)
        return True

    def forget(self, work_item: Union[str, WorkItemRef]) -> bool:
        """Delete a work item's record entirely. False when there was none.

        The only method here that does not *transition* a record, and the reason
        `reset` differs from `close` (issue-137): a closed record still lists and
        is still reachable by ``sessions attach``, which is precisely the "the
        CLI still remembers this work item" a reset exists to end. Emits nothing
        — the reset emits one event for the whole work item rather than a partial
        trail per piece — and lets an ``OSError`` through for its caller to
        report.
        """
        try:
            self._path_for(_as_ref(work_item)).unlink()
        except FileNotFoundError:
            return False
        logger.info("forgot session record for %s", _as_ref(work_item).ref)
        return True

    # -- pull-request endpoints (issue-172) --------------------------------------

    def record_owning(self, ref: Union[str, WorkItemRef]) -> Optional[Session]:
        """The live record serving ``ref`` — as its work item, or as one of its PRs.

        Two lookups, cheapest first. A ref with its own record resolves in one
        read of a known path, which is every issue event and every PR that is its
        own work item. Only a ref with no record of its own costs the scan, and
        the scan is over the live work items on this machine — a handful of small
        files — not over anything that grows with history (PR #173 review).
        """
        item = _as_ref(ref)
        own = self.find_by_work_item(item)
        if own is not None:
            return own
        for session in self.list_sessions():
            if session.is_live and session.owns(item):
                return session
        return None

    def session_for(
        self,
        ref: Union[str, WorkItemRef],
        session_per_pr: bool = True,
    ) -> Optional[Session]:
        """The live **endpoint** that owns this ref's events, or ``None``.

        The question every ingress asks. For a work item that is its own record
        this is unchanged from before issue-172; for a pull request it is the PR's
        own endpoint, and ``session_per_pr=False`` collapses it onto the record's
        own session instead — the pre-issue-172 behaviour, kept as a configured
        choice rather than discarded.

        Policy is the caller's: the store is told which it wants and never reads
        configuration itself. Deliberately still a **boolean** while
        ``routing.tmux.sessionPerPr`` has three values (issue-258): the store
        resolves a ref to the endpoint that *exists*, and an endpoint only exists
        for a pull request the dispatcher already decided to split. The caller
        passes ``TmuxConfig.splits_pull_requests``; teaching the store the
        repository rule as well would put one decision in two places.
        """
        record = self.record_owning(ref)
        if record is None:
            return None
        endpoint = record.endpoint_for(ref) if session_per_pr else record
        if endpoint is None or not endpoint.is_live:
            # A PR whose endpoint was closed with its pull request falls back to
            # the work item's own session: the work item is still open, and its
            # session is still the one that owns the work.
            return record if record.is_live else None
        return endpoint

    def link_pull_request(
        self,
        owner: Union[str, WorkItemRef],
        pr: Union[str, WorkItemRef],
    ) -> Optional[Session]:
        """Record that ``pr`` delivers ``owner``'s work item.

        Returns the PR's endpoint when one was added, and ``None`` when there was
        nothing to do — the record is gone, the refs are the same work item, or
        the PR is already listed. Making "already known is a no-op" a property of
        the store is what stops a poll cycle rewriting the file, and re-emitting
        the same event, once per comment.

        The endpoint starts with no tmux target and no conversation id: it is a
        statement about *which* PRs deliver this work item, and the first event
        that needs a session for one spawns it.
        """
        owner_ref, pr_ref = _as_ref(owner), _as_ref(pr)
        if owner_ref.ref == pr_ref.ref:
            # A work item does not deliver itself.
            return None
        record = self.find_by_work_item(owner_ref)
        if record is None or record.endpoint_for(pr_ref) is not None:
            return None
        endpoint = Session(
            work_item=pr_ref,
            harness=record.harness,
            harness_session_id="",
            cwd=record.cwd,
            created_at=_utcnow(),
        )
        record.pull_requests.append(endpoint)
        self._write(record)
        logger.info(
            "recorded %s as a pull request delivering %s", pr_ref.ref, owner_ref.ref
        )
        eventlog.emit(
            "session.pr_linked",
            work_item=owner_ref.ref,
            pull_request=pr_ref.ref,
        )
        self._publish("link", pr_ref.ref, owner_ref.ref)
        return endpoint

    def save_endpoint(self, owner: Union[str, WorkItemRef], endpoint: Session) -> None:
        """Persist ``endpoint`` back into ``owner``'s record.

        The one write path the dispatcher needs, and the reason a PR endpoint can
        be a plain :class:`Session` everywhere else: the caller hands back
        whichever endpoint it was working on, and this decides whether that means
        the record's own fields or an entry in ``pullRequests``.
        """
        owner_ref = _as_ref(owner)
        record = self.find_by_work_item(owner_ref)
        if record is None:
            return
        if endpoint.work_item.ref == owner_ref.ref:
            endpoint.pull_requests = record.pull_requests
            # The record's own, not the endpoint's: a caller hands back the
            # session it was working on, and the cursors belong to the file.
            endpoint.channels = record.channels
            self._write(endpoint)
            return
        replaced = [
            endpoint if pr.work_item.ref == endpoint.work_item.ref else pr
            for pr in record.pull_requests
        ]
        if all(
            pr.work_item.ref != endpoint.work_item.ref for pr in record.pull_requests
        ):
            replaced.append(endpoint)
        record.pull_requests = replaced
        self._write(record)

    def close_endpoint(
        self, owner: Union[str, WorkItemRef], ref: Union[str, WorkItemRef]
    ) -> Optional[Session]:
        """Mark one pull request's endpoint closed, leaving the record live.

        This is issue-101's rule falling out of the model rather than being
        special-cased: a PR merging ends *that* conversation, and the work item's
        session keeps running because a work item may be delivered by several PRs.
        Returns the closed endpoint so the caller can tear down its tmux session.
        """
        owner_ref, pr_ref = _as_ref(owner), _as_ref(ref)
        record = self.find_by_work_item(owner_ref)
        if record is None or owner_ref.ref == pr_ref.ref:
            return None
        endpoint = record.endpoint_for(pr_ref)
        if endpoint is None or endpoint is record or not endpoint.is_live:
            return None
        endpoint.status = "closed"
        self._write(record)
        logger.info("closed the endpoint for %s on %s", pr_ref.ref, owner_ref.ref)
        eventlog.emit(
            "session.pr_closed",
            work_item=owner_ref.ref,
            pull_request=pr_ref.ref,
            harness_session_id=endpoint.harness_session_id or None,
        )
        self._publish("release", pr_ref.ref)
        return endpoint

    def touch(
        self,
        work_item: Union[str, WorkItemRef],
        delivery_id: Optional[str] = None,
        endpoint_ref: Optional[Union[str, WorkItemRef]] = None,
    ) -> None:
        """Record a processed event (last-event timestamp + delivery id).

        ``endpoint_ref`` names which endpoint handled it; omitted means the work
        item's own. Restart-surviving dedup is therefore per-endpoint, which is
        what it has to be once one work item has several conversations: an id
        delivered into a PR's session must not read as already-processed for the
        work item's.
        """
        record = self.find_by_work_item(work_item)
        if record is None:
            return
        endpoint = record.endpoint_for(endpoint_ref or record.work_item) or record
        endpoint.last_event_at = _utcnow()
        if delivery_id:
            endpoint.recent_deliveries.append(delivery_id)
            del endpoint.recent_deliveries[:-_RECENT_DELIVERIES_CAP]
        self._write(record)

    # -- channel read cursors (issue-368) --------------------------------------

    def cursor(
        self,
        work_item: Union[str, WorkItemRef],
        channel: str,
        thread: str,
    ) -> str:
        """The last reply THIS machine mirrored in ``thread``, or ``""``.

        A cursor is a statement about this deployment — what it already
        processed — so it sits with the handles rather than beside the binding
        in the portable record, which is a fact about the world. ``""`` means
        "nothing yet", and the caller reads the thread from its root, exactly as
        an unknown thread behaved before.
        """
        record = self.find_by_work_item(work_item, include_closed=True)
        if record is None:
            return ""
        cursors = ((record.channels.get(channel) or {}).get("cursors")) or {}
        return str(cursors.get(thread) or "")

    def advance_cursor(
        self,
        work_item: Union[str, WorkItemRef],
        channel: str,
        thread: str,
        ts: str,
    ) -> bool:
        """Record that ``thread`` is mirrored up to ``ts``. False when there is
        no record here to write it on.

        A work item with no session on this machine has nowhere to keep a
        cursor, and needs none: nothing here is mirroring its thread.
        """
        record = self.find_by_work_item(work_item, include_closed=True)
        if record is None or not thread or not ts:
            return False
        channels = dict(record.channels)
        entry = dict(channels.get(channel) or {})
        cursors = dict(entry.get("cursors") or {})
        cursors[thread] = ts
        entry["cursors"] = cursors
        channels[channel] = entry
        record.channels = channels
        self._write(record)
        return True
