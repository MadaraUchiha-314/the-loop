"""Core capability: the ``checkpoint`` verbs ``save``, ``resume`` and ``show``.

A work item moves between instances through two shared things: its ticket, where
one comment names the owning instance (:mod:`the_loop.core.lease`), and its git
remote, where the work is (:mod:`the_loop.checkpoint_git`). This module is what
the verbs do with them. Each surface — the CLI command, the HTTP route, the MCP
tool — calls the one entry of its verb here.

What is here:

* :func:`decide_resume` — the decision ``resume`` acts on and ``show`` reports.
  Pure: a lease read in, a :class:`ResumeDecision` out.
* :func:`show` — the lease, this instance's standing, sessions and checkouts,
  and that decision. It changes nothing: it reads the ticket in full,
  reads the local record and asks git and tmux questions. It never records that
  it looked, so the local state file keeps its bytes.
* :func:`save` — pause the item here, commit and push every checkout, then set
  the lease to ``saved``. :func:`render_save` is its report as text.
* :func:`resume` — decide from the lease, build the checkouts and the sessions
  in a held state, write the lease ``working``, and only then let the sessions
  work. :func:`render_resume` is its report, and
  :func:`render_resumed_message` the one message a resumed session is sent.
* :func:`this_instance`, :func:`registry_for` and :func:`local_checkouts` — the
  three facts every verb starts from.

Text read from the ticket is reported as data. An owner, a state and a time are
grammar-checked by :mod:`the_loop.ownership`; a repository and a branch are kept
as the comment holds them and are **not** validated here, because ``show`` only
prints them. A verb that hands one to git validates it first
(:func:`the_loop.checkpoint_git.validate_ref_name`).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Mapping,
    NamedTuple,
    Optional,
    Protocol,
    Sequence,
    Tuple,
    Union,
)

from .. import checkpoint_git, eventlog, ownership, ownership_local, prompts, strings
from ..instance import NAME_RE
from ..ownership import LABEL_WORK_ITEM, STATE_SAVED, STATE_WORKING, Checkout, Lease
from ..ownership_local import OwnershipRecord
from ..runner import SESSION_LIVE, SESSION_UNKNOWN, TmuxRunner
from ..sessions.refs import origin_repository
from ..sessions.registry import Session, SessionRegistry, WorkItemRef
from ..state import layout_from_config
from . import lease as lease_module
from . import sessionstate
from .instance import instance_config
from .lease import UNREADABLE as LEASE_UNREADABLE
from .lease import LeaseRead, LeaseStore, WriteResult

logger = logging.getLogger("the-loop.checkpoint")

__all__ = [
    "CHECKOUT_MISSING",
    "CHECKOUT_UNREADABLE",
    "CheckoutReport",
    "DEFAULT_LOCK_SECONDS",
    "DEFAULT_WAIT_SECONDS",
    "MAX_WAIT_SECONDS",
    "checked_wait",
    "LocalCheckout",
    "NEEDS_TAKE_OVER",
    "PROCEED",
    "PROCESS_NONE",
    "REFUSE",
    "ResumeDecision",
    "ResumeReport",
    "ResumedCheckout",
    "ResumedSession",
    "SaveReport",
    "SavedCheckout",
    "SessionProbe",
    "SessionReport",
    "ShowReport",
    "UNREADABLE",
    "decide_resume",
    "local_checkouts",
    "registry_for",
    "render_resume",
    "render_resumed_message",
    "render_save",
    "render_show",
    "resume",
    "save",
    "select_for_resume",
    "select_for_save",
    "show",
    "this_instance",
    "turn_running",
]

Ref = Union[str, WorkItemRef]

# -- the resume decision -----------------------------------------------------------

#: ``resume`` goes ahead.
PROCEED = "proceed"
#: ``resume`` cannot run here at all: this instance has no name to put in the comment.
REFUSE = "refuse"
#: Another instance is working the item; ``resume`` refuses without ``--take-over``.
NEEDS_TAKE_OVER = "needs-take-over"
#: Ownership could not be read, so nothing may act.
UNREADABLE = "unreadable"


@dataclass(frozen=True)
class ResumeDecision:
    """What ``resume`` does on this instance, given one read of the lease.

    ``action`` is the machine value. The other fields say what kind of
    ``proceed`` it is, and name the instance the lease held before.
    """

    action: str
    #: The run takes the item from an instance that never saved it.
    take_over: bool = False
    #: The lease already names this instance.
    already_owner: bool = False
    #: The item has no ownership comment; a run that proceeds creates one.
    creates_comment: bool = False
    #: The other instance the lease names; empty when it names this one or none.
    previous_owner: str = ""
    #: That instance was ``working``: what it never pushed cannot be recovered,
    #: and a caller that proceeds says so.
    previous_owner_working: bool = False
    #: The lease's state as read (``working`` | ``saved``); empty with no lease.
    lease_state: str = ""
    #: Why the lease is unreadable, in the store's words; empty otherwise.
    detail: str = ""

    @property
    def proceeds(self) -> bool:
        return self.action == PROCEED

    def to_dict(self) -> Dict[str, Any]:
        return {
            "decision": self.action,
            "takeOver": self.take_over,
            "alreadyOwner": self.already_owner,
            "createsComment": self.creates_comment,
            "previousOwner": self.previous_owner,
            "previousOwnerWorking": self.previous_owner_working,
            "detail": self.detail,
        }


def decide_resume(
    read: LeaseRead, *, this_instance: str, take_over: bool
) -> ResumeDecision:
    """The decision table of ``resume``.

    ========================================  ==================================
    The lease                                 The decision
    ========================================  ==================================
    unreadable                                ``unreadable``
    (this instance has no usable name)        ``refuse``
    names this instance                       ``proceed``
    no ownership comment                      ``proceed``, creating the comment
    names another instance, ``saved``         ``proceed``
    names another instance, ``working``       ``needs-take-over``; with
                                              ``take_over``, ``proceed`` as a
                                              take-over
    ========================================  ==================================

    ``take_over`` changes the last row only: asked for where nothing is taken,
    it is not a take-over and the decision does not call it one.
    """
    if read.unreadable or not (read.found or read.absent):
        return ResumeDecision(UNREADABLE, detail=read.reason)
    if not isinstance(this_instance, str) or not NAME_RE.fullmatch(this_instance):
        # The comment states its owner by name, so an unnamed instance can
        # never be found there again: it would lose the item at its next check.
        return ResumeDecision(
            REFUSE,
            previous_owner=read.owner,
            previous_owner_working=read.state == STATE_WORKING,
            lease_state=read.state,
        )
    if read.absent:
        return ResumeDecision(PROCEED, creates_comment=True)
    if read.owner == this_instance:
        return ResumeDecision(PROCEED, already_owner=True, lease_state=read.state)
    if read.state != STATE_WORKING:
        return ResumeDecision(
            PROCEED, previous_owner=read.owner, lease_state=read.state
        )
    return ResumeDecision(
        PROCEED if take_over else NEEDS_TAKE_OVER,
        take_over=take_over,
        previous_owner=read.owner,
        previous_owner_working=True,
        lease_state=read.state,
    )


# -- what every verb starts from ---------------------------------------------------


def this_instance(config: Optional[Mapping[str, Any]] = None) -> str:
    """This instance's name, as the dispatcher reads it; ``""`` when it has none.

    The one reading of the ``instance`` block
    (:func:`the_loop.core.instance.instance_config`), so a verb and the daemon
    given one config answer with one name. A setup with no block, or a name
    outside the grammar, is unnamed, and :func:`decide_resume` refuses it.
    """
    return instance_config(dict(config) if config else None).name


def registry_for(config: Optional[Mapping[str, Any]] = None) -> SessionRegistry:
    """This instance's session registry, where the daemon keeps it."""
    return SessionRegistry(ownership_local.local_dir(dict(config or {})))


def _item(ref: Ref) -> WorkItemRef:
    return ref if isinstance(ref, WorkItemRef) else WorkItemRef.parse(str(ref))


class LocalCheckout(NamedTuple):
    """One checkout of the item on this machine."""

    #: ``work item`` or ``PR #<n>``: the label the ownership comment uses.
    label: str
    #: The directory, as the session record holds it.
    path: str
    #: ``<owner>/<repo>``; empty when it cannot be told.
    repository: str
    #: The branch checked out now; empty when the directory is gone, is not a
    #: git checkout, or is on a detached HEAD.
    branch: str


def _label(record: Session, endpoint: Session) -> str:
    if endpoint.work_item.ref == record.work_item.ref:
        return LABEL_WORK_ITEM
    number = endpoint.work_item.number
    return Checkout.pull_request(number, "-", "-").label


def _repository(endpoint: Session) -> str:
    """``<owner>/<repo>`` of the endpoint's checkout: the ref's own, or, for an
    item whose ref names none (a Jira ticket), the one its ``origin`` names."""
    item = endpoint.work_item
    if item.repo:
        return f"{item.owner}/{item.repo}"
    return checkpoint_git.origin_repository(endpoint.cwd) if endpoint.cwd else ""


def _endpoints(record: Session) -> List[Session]:
    """The record's own session, then each pull request's that is not closed."""
    return [record] + [pr for pr in record.pull_requests if pr.is_live]


def _checkout_endpoints(record: Session) -> List[Session]:
    """One endpoint per distinct directory: a pull request that shares the work
    item's checkout has no checkout of its own to save or to report."""
    seen: set = set()
    found: List[Session] = []
    for endpoint in _endpoints(record):
        if not endpoint.cwd:
            continue
        key = os.path.abspath(endpoint.cwd)
        if key not in seen:
            seen.add(key)
            found.append(endpoint)
    return found


def _left_out(
    path: Union[str, Path], config: Optional[Mapping[str, Any]]
) -> Tuple[checkpoint_git.MachineLocalPath, ...]:
    """What a checkpoint of the checkout at ``path`` leaves out on this
    instance. Every verb counts changes with the same list, so a file that
    ``save`` does not commit is not unfinished work to ``show`` or ``resume``.
    May raise :class:`~the_loop.checkpoint_git.CheckpointGitError`."""
    return checkpoint_git.exclusions(path, config)


def _status(
    path: str, config: Optional[Mapping[str, Any]] = None
) -> Tuple[Optional[checkpoint_git.CheckoutStatus], str]:
    """The checkout's status, or ``None`` and why it has none."""
    if not Path(path).is_dir():
        return None, CHECKOUT_MISSING
    try:
        return checkpoint_git.status(path, exclude=_left_out(path, config)), ""
    except checkpoint_git.CheckpointGitError as exc:
        logger.debug("could not read the checkout %s: %s", path, exc)
        return None, CHECKOUT_UNREADABLE


def _record(
    item: WorkItemRef, registry: SessionRegistry, include_closed: bool
) -> Optional[Session]:
    return registry.find_by_work_item(item, include_closed=include_closed)


def local_checkouts(
    ref: Ref,
    *,
    config: Optional[Mapping[str, Any]] = None,
    registry: Optional[SessionRegistry] = None,
    include_closed: bool = False,
) -> List[LocalCheckout]:
    """The item's checkouts on this machine, from this instance's session records.

    The work item's own checkout first, then one per pull request that has a
    session of its own on a directory of its own. Empty when this instance holds
    no session record for the item. Read-only.
    """
    item = _item(ref)
    record = _record(item, registry or registry_for(config), include_closed)
    if record is None:
        return []
    found = []
    for endpoint in _checkout_endpoints(record):
        status, _ = _status(endpoint.cwd, config)
        found.append(
            LocalCheckout(
                _label(record, endpoint),
                endpoint.cwd,
                _repository(endpoint),
                (status.branch or "") if status else "",
            )
        )
    return found


# -- show ----------------------------------------------------------------------------

#: A session record that has never had a tmux session.
PROCESS_NONE = "none"
#: Why a local checkout has no status: its directory is gone, or git could not
#: read it.
CHECKOUT_MISSING = "missing"
CHECKOUT_UNREADABLE = "unreadable"


class SessionProbe(Protocol):
    """What ``show`` asks of tmux: :meth:`the_loop.runner.TmuxRunner.session_state`."""

    def session_state(self, target: str) -> str: ...


@dataclass(frozen=True)
class SessionReport:
    """One session record this instance holds for the item."""

    ref: str
    label: str
    #: The registry's word: ``active`` | ``paused`` | ``closed``.
    status: str
    harness: str
    checkout: str
    tmux_target: str
    #: tmux's answer (``live`` | ``dead`` | ``absent`` | ``unknown``), or
    #: :data:`PROCESS_NONE`.
    process: str

    @property
    def running(self) -> bool:
        """Whether a harness process is there to talk to. An unanswered probe is
        not "running": ``show`` reports what it saw."""
        return self.process == SESSION_LIVE

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ref": self.ref,
            "label": self.label,
            "status": self.status,
            "harness": self.harness,
            "checkout": self.checkout,
            "tmuxTarget": self.tmux_target,
            "process": self.process,
            "running": self.running,
        }


@dataclass(frozen=True)
class CheckoutReport:
    """One local checkout and what git says of it. ``status`` is ``None`` when
    there is nothing to ask (``error`` says why)."""

    label: str
    path: str
    repository: str
    status: Optional[checkpoint_git.CheckoutStatus] = None
    error: str = ""

    @property
    def branch(self) -> str:
        return (self.status.branch or "") if self.status else ""

    @property
    def unpushed(self) -> Optional[bool]:
        """Whether the checkout holds work its remote branch lacks: a
        change in the worktree, a commit ahead of the remote branch, or a branch
        the remote is not known to have. From what this checkout last fetched or
        pushed; ``show`` contacts no remote."""
        status = self.status
        if status is None:
            return None
        if status.dirty:
            return True
        if status.head is None:
            return False
        return status.remote_head is None or bool(status.ahead)

    def to_dict(self) -> Dict[str, Any]:
        status = self.status
        return {
            "label": self.label,
            "path": self.path,
            "repository": self.repository,
            "branch": self.branch,
            "exists": status is not None,
            "error": self.error,
            "head": (status.head or "") if status else "",
            "dirty": status.dirty if status else None,
            "ahead": status.ahead if status else None,
            "behind": status.behind if status else None,
            "unpushed": self.unpushed,
            "headIsCheckpoint": status.head_is_checkpoint if status else None,
        }


@dataclass(frozen=True)
class ShowReport:
    """Everything ``checkpoint show`` reports for one work item."""

    work_item: str
    instance: str
    lease: LeaseRead
    local: OwnershipRecord
    sessions: Tuple[SessionReport, ...]
    checkouts: Tuple[CheckoutReport, ...]
    resume: ResumeDecision

    def to_dict(self) -> Dict[str, Any]:
        """The one document ``show --json``, the route and the tool return."""
        read = self.lease
        return {
            "workItem": self.work_item,
            "instance": self.instance,
            "lease": {
                "status": read.status,
                "owner": read.owner,
                "state": read.state,
                "changed": read.changed,
                "checkouts": [
                    {
                        "label": checkout.label,
                        "repository": checkout.repository,
                        "branch": checkout.branch,
                    }
                    for checkout in read.checkouts
                ],
                "commentId": read.comment_id,
                "commentUrl": read.comment_url,
                "reason": read.reason,
                "duplicates": [
                    {
                        "commentId": copy.comment_id,
                        "commentUrl": copy.url,
                        "author": copy.author,
                        "updated": copy.updated,
                        "readable": copy.lease is not None,
                        "owner": copy.lease.owner if copy.lease else "",
                        "state": copy.lease.state if copy.lease else "",
                        "changed": copy.lease.changed if copy.lease else "",
                    }
                    for copy in read.duplicates
                ],
            },
            "local": {
                **self.local.to_dict(),
                "sessions": [session.to_dict() for session in self.sessions],
                "checkouts": [checkout.to_dict() for checkout in self.checkouts],
            },
            "resume": self.resume.to_dict(),
        }


def _open_store(
    item: WorkItemRef, config: Optional[Mapping[str, Any]], store: Optional[LeaseStore]
) -> Tuple[Optional[LeaseStore], Optional[LeaseRead]]:
    """The one lease store of a verb's run: ``(store, None)``, or ``(None,
    read)`` with the unreadable read that stands for "no store could be built".

    One store for the whole run: a store remembers which comment it last read
    as the item's lease, and a provider remembers the-loop's own account.
    """
    if store is not None:
        return store, None
    try:
        return lease_module.store_for(item, config), None
    except lease_module.LeaseProviderError as exc:
        # The provider's own refusal has a sentence and a code of its own.
        return None, LeaseRead(LEASE_UNREADABLE, reason=str(exc), code=exc.code)
    except Exception as exc:  # noqa: BLE001 — no store is "could not look"
        logger.debug("no lease store for %s: %s", item.ref, exc)
        return None, LeaseRead(
            LEASE_UNREADABLE,
            # The exception's own text is in the log; the report names its kind.
            reason=strings.t(
                "core.lease.read-failed", ref=item.ref, error=exc.__class__.__name__
            ),
        )


def _host_refusal(item: WorkItemRef, config: Optional[Mapping[str, Any]]) -> str:
    """Why this instance sends nothing to the item's host, or ``""``.

    Asked at the entry of each verb, before the ticket is read: a ref names
    its own host, and every request to a ticket carries the instance's
    credential (:func:`the_loop.core.lease.untrusted_host`).
    """
    refused = lease_module.untrusted_host(item, config)
    return "" if refused is None else str(refused)


def _known_comment(registry: SessionRegistry, item: WorkItemRef) -> Optional[str]:
    """The ownership comment this machine recorded for the item, by id.

    Handed to every read, create and write of a verb. A verb runs in a new
    process, so its store has read nothing yet; the recorded id is how it
    still knows the item's own comment when that comment was damaged beyond
    its skeleton (:mod:`the_loop.core.lease`).
    """
    return ownership_local.load(registry, item).comment_id or None


def _read_lease(
    item: WorkItemRef,
    store: Optional[LeaseStore],
    no_store: Optional[LeaseRead],
    registry: SessionRegistry,
) -> LeaseRead:
    """The lease in full, through the run's store (:func:`_open_store`)."""
    if store is None:
        return no_store or LeaseRead(LEASE_UNREADABLE)
    return store.read(item, full=True, known_comment_id=_known_comment(registry, item))


def _probe(runner: SessionProbe, target: str) -> str:
    if not target:
        return PROCESS_NONE
    try:
        return runner.session_state(target)
    except Exception as exc:  # noqa: BLE001 — a probe never fails the report
        logger.debug("could not probe tmux session %s: %s", target, exc)
        return SESSION_UNKNOWN


def show(
    ref: Ref,
    *,
    config: Optional[Mapping[str, Any]] = None,
    store: Optional[LeaseStore] = None,
    registry: Optional[SessionRegistry] = None,
    runner: Optional[SessionProbe] = None,
    instance: Optional[str] = None,
) -> ShowReport:
    """The lease, this instance's state for the item, and what ``resume`` would do.

    Changes no file, no comment, no session and no branch. The lease is
    read in full, so a second ownership comment is seen and reported. A lease
    that cannot be read is reported as such and the local facts still are.

    ``store``, ``registry`` and ``runner`` default to the ones ``config`` names;
    a test hands in its own. A malformed ``ref`` raises :class:`ValueError`,
    and so does a ref on a host this instance is not configured for: nothing
    is sent to it.
    """
    item = _item(ref)
    refused = _host_refusal(item, config)
    if refused:
        raise ValueError(refused)
    name = this_instance(config) if instance is None else instance
    registry = registry or registry_for(config)
    read = _read_lease(item, *_open_store(item, config, store), registry)
    record = _record(item, registry, include_closed=True)

    sessions: List[SessionReport] = []
    checkouts: List[CheckoutReport] = []
    if record is not None:
        probe: SessionProbe = runner or TmuxRunner()
        for endpoint in _endpoints(record):
            sessions.append(
                SessionReport(
                    ref=endpoint.work_item.ref,
                    label=_label(record, endpoint),
                    status=endpoint.status,
                    harness=endpoint.harness,
                    checkout=endpoint.cwd,
                    tmux_target=endpoint.tmux_target,
                    process=_probe(probe, endpoint.tmux_target),
                )
            )
        for endpoint in _checkout_endpoints(record):
            status, error = _status(endpoint.cwd, config)
            checkouts.append(
                CheckoutReport(
                    label=_label(record, endpoint),
                    path=endpoint.cwd,
                    repository=_repository(endpoint),
                    status=status,
                    error=error,
                )
            )
    return ShowReport(
        work_item=item.ref,
        instance=name,
        lease=read,
        local=ownership_local.load(registry, item),
        sessions=tuple(sessions),
        checkouts=tuple(checkouts),
        resume=decide_resume(read, this_instance=name, take_over=False),
    )


# -- show, for a person -------------------------------------------------------------


def _lease_lines(lease: Mapping[str, Any]) -> List[str]:
    if lease["status"] == LEASE_UNREADABLE:
        return [strings.t("checkpoint.show.lease.unreadable", reason=lease["reason"])]
    if lease["status"] != lease_module.FOUND:
        return [strings.t("checkpoint.show.lease.absent")]
    lines = [
        strings.t(
            "checkpoint.show.lease.found",
            owner=lease["owner"],
            state=lease["state"],
            changed=lease["changed"],
        )
    ]
    for checkout in lease.get("checkouts") or ():
        lines.append(
            strings.t(
                "checkpoint.show.lease.checkout",
                label=checkout["label"],
                repository=checkout["repository"],
                branch=checkout["branch"],
            )
        )
    for copy in lease.get("duplicates") or ():
        if not copy["readable"]:
            lines.append(
                strings.t(
                    "checkpoint.show.lease.duplicate-unreadable",
                    comment=copy["commentId"],
                    author=copy["author"],
                    updated=copy["updated"],
                )
            )
            continue
        lines.append(
            strings.t(
                "checkpoint.show.lease.duplicate",
                comment=copy["commentId"],
                author=copy["author"],
                updated=copy["updated"],
                owner=copy["owner"],
                state=copy["state"],
            )
        )
    return lines


def _checkout_line(checkout: Mapping[str, Any]) -> str:
    if not checkout["exists"]:
        if checkout["error"] == CHECKOUT_MISSING:
            return strings.t(
                "checkpoint.show.local.checkout-missing",
                label=checkout["label"],
                path=checkout["path"],
            )
        return strings.t(
            "checkpoint.show.local.checkout-unreadable",
            label=checkout["label"],
            path=checkout["path"],
        )
    pushed = (
        strings.t("checkpoint.show.pushed.no")
        if checkout["unpushed"]
        else strings.t("checkpoint.show.pushed.yes")
    )
    head = (
        strings.t("checkpoint.show.head.checkpoint")
        if checkout["headIsCheckpoint"]
        else strings.t("checkpoint.show.head.ordinary")
    )
    if not checkout["branch"]:
        return strings.t(
            "checkpoint.show.local.checkout-detached",
            label=checkout["label"],
            path=checkout["path"],
            pushed=pushed,
            head=head,
        )
    return strings.t(
        "checkpoint.show.local.checkout",
        label=checkout["label"],
        path=checkout["path"],
        branch=checkout["branch"],
        pushed=pushed,
        head=head,
    )


def _resume_line(decision: Mapping[str, Any]) -> str:
    action = decision["decision"]
    if action == UNREADABLE:
        return strings.t("checkpoint.show.resume.unreadable")
    if action == REFUSE:
        return strings.t("checkpoint.show.resume.unnamed")
    if action == NEEDS_TAKE_OVER:
        return strings.t(
            "checkpoint.show.resume.needs-take-over", owner=decision["previousOwner"]
        )
    if decision["createsComment"]:
        return strings.t("checkpoint.show.resume.proceed-create")
    if decision["alreadyOwner"]:
        return strings.t("checkpoint.show.resume.proceed-owner")
    return strings.t("checkpoint.show.resume.proceed", owner=decision["previousOwner"])


def render_show(report: Union[ShowReport, Mapping[str, Any]]) -> str:
    """``report`` as the text ``checkpoint show`` prints: the same facts as
    :meth:`ShowReport.to_dict`, one per line. Takes the report or that
    document, so the text is the same on both sides of the service."""
    doc = report if isinstance(report, Mapping) else report.to_dict()
    local = doc["local"]
    processes = strings.section("checkpoint.show.process")
    lines = [
        strings.t(
            "checkpoint.show.title",
            ref=doc["workItem"],
            instance=doc["instance"] or strings.t("checkpoint.show.unnamed"),
        )
    ]
    lines += _lease_lines(doc["lease"])
    lines.append(
        strings.t("checkpoint.show.local.standing", standing=local["standing"])
    )
    if not local["sessions"]:
        lines.append(strings.t("checkpoint.show.local.no-sessions"))
    for session in local["sessions"]:
        lines.append(
            strings.t(
                "checkpoint.show.local.session",
                label=session["label"],
                ref=session["ref"],
                status=session["status"],
                process=processes.get(session["process"], session["process"]),
            )
        )
    if not local["checkouts"]:
        lines.append(strings.t("checkpoint.show.local.no-checkouts"))
    lines += [_checkout_line(checkout) for checkout in local["checkouts"]]
    lines.append(_resume_line(doc["resume"]))
    return "\n".join(lines)


# -- what save and resume share ------------------------------------------------------

#: How long ``save`` waits for a running turn to end, by default.
DEFAULT_WAIT_SECONDS = 120.0
#: The longest wait for a running turn that ``save`` accepts. The item's lock
#: is held for the whole wait, and every other verb for the item on this
#: machine waits behind it, so the wait cannot be left to the caller alone.
MAX_WAIT_SECONDS = 1800.0
#: How long a verb waits for the item's lock on this machine.
DEFAULT_LOCK_SECONDS = 120.0
_POLL_SECONDS = 1.0

#: The outcomes of a verb for one work item.
OUTCOME_SAVED = "saved"
OUTCOME_FAILED = "failed"
OUTCOME_REFUSED = "refused"

#: Why a verb refused an item before it changed anything.
REASON_NO_SESSION = "no-session"
REASON_OTHER_OWNER = "other-owner"
REASON_UNNAMED = "unnamed"
#: The item is on a ticket host this instance is not configured for.
REASON_HOST = lease_module.UNTRUSTED_HOST
REASON_LOCK = "lock-timeout"
#: Why a verb failed after it started.
REASON_CHECKOUT = "checkout-failed"
REASON_LEASE_WRITE = "lease-write-failed"

#: Why one checkout failed.
CHECKOUT_NOT_ON_BRANCH = "not-on-branch"
CHECKOUT_PUSH_REJECTED = "push-rejected"
CHECKOUT_STILL_WRITTEN = "still-being-written"
CHECKOUT_TIME_LIMIT = "time-limit"
CHECKOUT_GIT_FAILED = "git-failed"
CHECKOUT_INVALID_NAME = "invalid-name"
#: The checkout is on the remote's default branch and has work to publish.
CHECKOUT_DEFAULT_BRANCH = "default-branch"
#: The checkout has work to publish and the remote's default branch could not
#: be determined, so it cannot be told whether that work would go there.
CHECKOUT_DEFAULT_UNKNOWN = "default-branch-unknown"


def _invalid_value(exc: checkpoint_git.InvalidValueError) -> str:
    """The sentence for a refused value, from its kind and code. A kind or a
    code the catalogue does not know is shown as the code itself: both are
    closed vocabularies of :mod:`the_loop.checkpoint_git`, never text that was
    read from a comment or a file."""
    kinds = strings.section("checkpoint.kind")
    reasons = strings.section("checkpoint.invalid")
    template = reasons.get(exc.code, exc.code)
    try:
        reason = template.format(**exc.attributes)
    except (KeyError, IndexError, ValueError):
        reason = exc.code
    return strings.t(
        "checkpoint.failure.invalid-name",
        kind=kinds.get(exc.kind, exc.kind),
        reason=reason,
    )


def _git_failure(exc: checkpoint_git.CheckpointGitError) -> Tuple[str, str]:
    """``(reason, text)`` of a git error: the machine word, and the sentence a
    person reads.

    The sentence is the catalogue's, filled from the error's attributes; the
    error's own message is for the log and is never shown. The one free text
    that is shown is git's own output for a command git itself failed, quoted
    as the detail.
    """
    if isinstance(exc, checkpoint_git.GitTimeoutError):
        return CHECKOUT_TIME_LIMIT, strings.t(
            "checkpoint.failure.time-limit", command=exc.command, limit=f"{exc.limit:g}"
        )
    if isinstance(exc, checkpoint_git.NotOnBranchError):
        return CHECKOUT_NOT_ON_BRANCH, strings.t("checkpoint.failure.not-on-branch")
    if isinstance(exc, checkpoint_git.PushRejectedError):
        return CHECKOUT_PUSH_REJECTED, strings.t(
            "checkpoint.failure.push-rejected", branch=exc.branch, reason=exc.reason
        )
    if isinstance(exc, checkpoint_git.InvalidValueError):
        return CHECKOUT_INVALID_NAME, _invalid_value(exc)
    if isinstance(exc, checkpoint_git.GitCommandError):
        if exc.code == checkpoint_git.COMMAND_NO_COMMIT:
            return CHECKOUT_GIT_FAILED, strings.t(
                "checkpoint.failure.no-commit",
                branch=str(exc.attributes.get("branch") or "-"),
            )
        if exc.code == checkpoint_git.COMMAND_REMOTE_BRANCH_MISSING:
            return CHECKOUT_GIT_FAILED, strings.t(
                "checkpoint.failure.remote-branch-missing",
                remote=str(exc.attributes.get("remote") or "-"),
                branch=str(exc.attributes.get("branch") or "-"),
            )
        if exc.code:
            return CHECKOUT_GIT_FAILED, strings.t(
                "checkpoint.failure.not-run", command=exc.command
            )
        return CHECKOUT_GIT_FAILED, strings.t(
            "checkpoint.failure.git", command=exc.command, reason=exc.reason
        )
    return CHECKOUT_GIT_FAILED, strings.t("checkpoint.failure.not-run", command="git")


def _event_log_path(config: Optional[Mapping[str, Any]]) -> str:
    """The file the turn hooks write to: the one ``eventlog`` is configured with."""
    data = dict(config or {})
    configured = (data.get("eventLog") or {}).get("path")
    return str(configured or layout_from_config(data).event_log)


def turn_running(ref: Ref, config: Optional[Mapping[str, Any]] = None) -> bool:
    """Whether the session of ``ref`` is in the middle of a turn.

    Read from the turn records the harness hooks write to the event log, by the
    one derivation every reader shares (:func:`sessionstate.derive`): a session
    whose last turn record is a start is working. Nothing asks the harness.
    """
    from ..watchconfig import AsksConfig, WatchdogConfig

    item = _item(ref)
    routing = dict(config or {}).get("routing")
    routing = routing if isinstance(routing, Mapping) else {}
    records = sessionstate.load(_event_log_path(config), work_item=item.ref)
    state = sessionstate.derive(
        records.get(item.ref, []),
        now=datetime.now(timezone.utc),
        watchdog=WatchdogConfig.from_mapping(routing.get("watchdog") or {}),
        asks=AsksConfig.from_mapping(routing.get("asks") or {}),
        work_item=item.ref,
    )
    return state.state == "working"


#: ``save`` takes a ``turn_running`` argument of its own; this is the default.
_turn_running = turn_running


def _lease_checkout(label: str, number: int, repository: str, branch: str) -> Checkout:
    if label == LABEL_WORK_ITEM:
        return Checkout.work_item(repository, branch)
    return Checkout.pull_request(number, repository, branch)


# -- save ----------------------------------------------------------------------------


@dataclass(frozen=True)
class SavedCheckout:
    """What ``save`` did with one checkout."""

    label: str
    path: str
    repository: str
    branch: str = ""
    #: The branch head that is on the remote now; empty when the push failed.
    pushed_head: str = ""
    #: Whether this run made a checkpoint commit in it.
    checkpoint_commit: bool = False
    #: Whether the pushed head is a checkpoint commit, made now or earlier.
    head_is_checkpoint: bool = False
    #: The untracked files this run's checkpoint commit added.
    untracked_added: Tuple[str, ...] = ()
    #: Why the checkout failed: the machine word, and the sentence. Both empty
    #: when it was saved.
    reason: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.reason

    def to_dict(self) -> Dict[str, Any]:
        return {
            "label": self.label,
            "path": self.path,
            "repository": self.repository,
            "branch": self.branch,
            "pushedHead": self.pushed_head,
            "checkpointCommit": self.checkpoint_commit,
            "headIsCheckpoint": self.head_is_checkpoint,
            "untrackedAdded": list(self.untracked_added),
            "ok": self.ok,
            "reason": self.reason,
            "error": self.error,
        }


@dataclass(frozen=True)
class SaveReport:
    """What ``checkpoint save`` did for one work item."""

    work_item: str
    instance: str
    #: ``saved`` | ``failed`` | ``refused``.
    outcome: str
    #: Why it was refused or failed, as a machine word; empty when saved.
    reason: str = ""
    #: The same, as a sentence.
    detail: str = ""
    #: The ownership comment already said ``saved`` by this instance.
    already_saved: bool = False
    #: The turn wait reached its bound and the save went on.
    wait_limit_reached: bool = False
    wait_seconds: float = 0.0
    checkouts: Tuple[SavedCheckout, ...] = ()
    #: What to run next after a failure that left the item paused.
    next_step: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome == OUTCOME_SAVED

    def to_dict(self) -> Dict[str, Any]:
        return {
            "workItem": self.work_item,
            "instance": self.instance,
            "outcome": self.outcome,
            "ok": self.ok,
            "reason": self.reason,
            "detail": self.detail,
            "alreadySaved": self.already_saved,
            "waitLimitReached": self.wait_limit_reached,
            "waitSeconds": self.wait_seconds,
            "checkouts": [checkout.to_dict() for checkout in self.checkouts],
            "nextStep": self.next_step,
        }


def _save_one(
    record: Session,
    endpoint: Session,
    item: WorkItemRef,
    name: str,
    config: Optional[Mapping[str, Any]] = None,
) -> SavedCheckout:
    """Commit, push and verify one checkout. Never raises: a failure is a row.

    ``config`` is the acting instance's: the commit leaves out the files that
    instance keeps in the checkout, wherever its configuration puts them."""
    label = _label(record, endpoint)
    row = SavedCheckout(
        label=label, path=endpoint.cwd, repository=_repository(endpoint)
    )
    path = Path(endpoint.cwd)
    if not path.is_dir():
        return replace(
            row,
            reason=CHECKOUT_MISSING,
            error=strings.t("checkpoint.failure.missing"),
        )
    try:
        left_out = _left_out(path, config)
        before = checkpoint_git.status(path, exclude=left_out)
        if before.branch is None:
            raise checkpoint_git.NotOnBranchError(path)
        row = replace(row, branch=checkpoint_git.validate_ref_name(before.branch))
        default = checkpoint_git.default_branch(path)
        if default is None or before.branch == default:
            # A fresh clone, or the shared spawn directory, sits on the default
            # branch. Unfinished work is never published there: the checkpoint
            # commit of one item would become everybody's history. A default
            # branch nobody could name is treated the same way (fail closed):
            # this branch may be it.
            unpublished = (
                before.dirty
                or before.head is None
                or before.remote_head is None
                or bool(before.ahead)
            )
            if unpublished and default is None:
                return replace(
                    row,
                    reason=CHECKOUT_DEFAULT_UNKNOWN,
                    error=strings.t(
                        "checkpoint.failure.default-branch-unknown",
                        branch=row.branch,
                    ),
                )
            if unpublished:
                return replace(
                    row,
                    reason=CHECKOUT_DEFAULT_BRANCH,
                    error=strings.t(
                        "checkpoint.failure.default-branch", branch=row.branch
                    ),
                )
            # Nothing to commit and nothing to push: listed as it is.
            return replace(
                row,
                pushed_head=before.head or "",
                head_is_checkpoint=before.head_is_checkpoint,
            )
        commit = checkpoint_git.checkpoint_commit(
            path,
            work_item_ref=item.ref,
            instance=name,
            message_subject=strings.t("checkpoint.commit.subject", ref=item.ref),
            exclude=left_out,
        )
        if commit is not None:
            row = replace(
                row, checkpoint_commit=True, untracked_added=commit.untracked_added
            )
        pushed = checkpoint_git.push(path)
        row = replace(
            row,
            pushed_head=pushed.sha,
            head_is_checkpoint=checkpoint_git.is_checkpoint_commit(path, pushed.sha),
        )
        if checkpoint_git.changed_since_push(path, pushed.sha, exclude=left_out):
            # The turn wait ran out and the harness went on writing: what was
            # pushed is not what the checkout holds.
            return replace(
                row,
                reason=CHECKOUT_STILL_WRITTEN,
                error=strings.t("checkpoint.failure.still-being-written"),
            )
    except checkpoint_git.CheckpointGitError as exc:
        logger.warning("could not save the checkout %s: %s", endpoint.cwd, exc)
        reason, error = _git_failure(exc)
        return replace(row, reason=reason, error=error)
    return row


def _wait_for_turns(
    refs: List[str],
    running: Callable[[str], bool],
    wait_seconds: float,
    poll_seconds: float,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> bool:
    """Wait until no session in ``refs`` is in a turn; True when the bound was
    reached first. A turn state that cannot be read is "not running": the check
    after the push is what catches a harness that is still writing."""

    def busy() -> bool:
        for ref in refs:
            try:
                if running(ref):
                    return True
            except Exception as exc:  # noqa: BLE001 — never the save's failure
                logger.debug("could not read the turn state of %s: %s", ref, exc)
        return False

    deadline = clock() + max(0.0, wait_seconds)
    while busy():
        left = deadline - clock()
        if left <= 0:
            return True
        sleep(min(max(poll_seconds, 0.001), left))
    return False


def checked_wait(wait_seconds: float) -> float:
    """``wait_seconds`` as the wait for a running turn, or :class:`ValueError`:
    a number from zero to :data:`MAX_WAIT_SECONDS`. Not-a-number is refused
    with the rest: it compares false with every limit."""
    wait = float(wait_seconds)
    if wait < 0:
        raise ValueError(strings.t("checkpoint.request.wait"))
    if not wait <= MAX_WAIT_SECONDS:
        raise ValueError(
            strings.t("checkpoint.request.wait-limit", limit=f"{MAX_WAIT_SECONDS:g}")
        )
    return wait


def _refused_save(item: WorkItemRef, name: str, reason: str, detail: str) -> SaveReport:
    return SaveReport(item.ref, name, OUTCOME_REFUSED, reason=reason, detail=detail)


def _lock_refusal(item: WorkItemRef, seconds: float) -> str:
    return strings.t("checkpoint.refused.lock", ref=item.ref, limit=f"{seconds:g}")


def _write_saved(
    item: WorkItemRef,
    store: LeaseStore,
    read: LeaseRead,
    name: str,
    checkouts: Tuple[Checkout, ...],
    known: Optional[str] = None,
) -> Tuple[Optional[WriteResult], bool]:
    """Set the lease to ``saved`` by this instance. ``(result, already)``:
    ``result`` is ``None`` when the comment already says so and nothing was
    written. ``known`` is the comment this machine recorded."""
    if (
        read.found
        and read.owner == name
        and read.state == STATE_SAVED
        and set(read.checkouts) == set(checkouts)
    ):
        # Nothing to change — unless another instance resumed the item since
        # the read at the start. Read again; the write below refuses that owner.
        again = store.read(item, full=True, known_comment_id=known)
        if again.found and again.owner == name and again.state == STATE_SAVED:
            return None, True
    lease = Lease(name, STATE_SAVED, ownership.now(), checkouts)
    decided = read
    if read.absent:
        result = store.create(item, lease, known_comment_id=known)
        if not result.refused:
            return result, False
        # One appeared meanwhile: the write below refuses it unless it is ours,
        # and still the one the refused create read.
        decided = result.read or read
    # Written over exactly the lease this run decided on: its own, in the state
    # and with the change stamp that was read.
    written = store.write(
        item,
        lease,
        expect_owner=name,
        expect_state=decided.state if decided.found else None,
        expect_changed=decided.changed if decided.found else None,
        known_comment_id=known,
    )
    return written, False


def save(
    ref: Ref,
    *,
    config: Optional[Mapping[str, Any]] = None,
    wait_seconds: float = DEFAULT_WAIT_SECONDS,
    store: Optional[LeaseStore] = None,
    registry: Optional[SessionRegistry] = None,
    runner: Optional[SessionProbe] = None,
    instance: Optional[str] = None,
    turn_running: Optional[Callable[[str], bool]] = None,
    lock_seconds: float = DEFAULT_LOCK_SECONDS,
    poll_seconds: float = _POLL_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> SaveReport:
    """Stop this machine for the item, then publish its work.

    In order: read the lease in full and refuse an item this instance may not
    save; mark the item saved here and pause its sessions, which leaves tmux and
    the harness running; wait, at most ``wait_seconds``, for
    running turns to end; commit, push and verify each checkout; and only
    when every checkout succeeded set the lease to ``saved``. Any failure
    after the pause leaves the item paused and the lease as it was.
    A second run repeats only what is not done.

    A checkout on the remote's default branch is never committed to or pushed:
    with anything to commit or to push it fails as a checkout, and clean and
    up to date it is only listed.

    The whole run holds the item's lock on this machine, from the first read of
    the lease to the write of it, so a ``resume`` of the same item here cannot
    run in the middle. A run that cannot take the lock in ``lock_seconds``
    refuses and has changed nothing.

    Every collaborator has a production default built from ``config``; a test
    hands in its own. A malformed ``ref`` raises :class:`ValueError`, and so
    does a ``wait_seconds`` below zero or above :data:`MAX_WAIT_SECONDS`.
    """
    item = _item(ref)
    wait_seconds = checked_wait(wait_seconds)
    name = this_instance(config) if instance is None else instance
    refused = _host_refusal(item, config)
    if refused:
        return _refused_save(item, name, REASON_HOST, refused)
    if not NAME_RE.fullmatch(name or ""):
        return _refused_save(
            item, name, REASON_UNNAMED, strings.t("checkpoint.refused.unnamed")
        )
    registry = registry or registry_for(config)
    # Judged once before the lock, so that a refusal changes no file at all —
    # not even the lock's own — and again under it, where the answer is acted on.
    store, no_store = _open_store(item, config, store)
    refusal = _save_refusal(
        item, name, _read_lease(item, store, no_store, registry), registry
    )
    if refusal is not None or store is None:
        return refusal or _refused_save(item, name, UNREADABLE, "")
    try:
        with ownership_local.item_lock(registry, item, timeout=lock_seconds):
            return _save_locked(
                item,
                name,
                config=config,
                wait_seconds=wait_seconds,
                store=store,
                registry=registry,
                runner=runner,
                turn_running=turn_running,
                poll_seconds=poll_seconds,
                sleep=sleep,
                clock=clock,
            )
    except ownership_local.ItemLockTimeout:
        return _refused_save(item, name, REASON_LOCK, _lock_refusal(item, lock_seconds))


def _save_refusal(
    item: WorkItemRef, name: str, read: LeaseRead, registry: SessionRegistry
) -> Optional[SaveReport]:
    """Why this instance may not save the item, or ``None`` when it may: the
    lease cannot be read, this instance holds no session of the item, or the
    lease names another instance."""
    if read.unreadable:
        return _refused_save(
            item,
            name,
            UNREADABLE,
            strings.t("checkpoint.refused.unreadable", reason=read.reason),
        )
    if _record(item, registry, include_closed=False) is None:
        return _refused_save(
            item,
            name,
            REASON_NO_SESSION,
            strings.t("checkpoint.save.refused.no-session", ref=item.ref),
        )
    if read.found and read.owner != name:
        return _refused_save(
            item,
            name,
            REASON_OTHER_OWNER,
            strings.t(
                "checkpoint.save.refused.other-owner", ref=item.ref, owner=read.owner
            ),
        )
    return None


def _save_locked(
    item: WorkItemRef,
    name: str,
    *,
    config: Optional[Mapping[str, Any]],
    wait_seconds: float,
    store: LeaseStore,
    registry: SessionRegistry,
    runner: Optional[SessionProbe],
    turn_running: Optional[Callable[[str], bool]],
    poll_seconds: float,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> SaveReport:
    """:func:`save`, with the item's lock held by the caller for all of it.
    ``store`` is the run's one lease store."""
    read = _read_lease(item, store, None, registry)
    refusal = _save_refusal(item, name, read, registry)
    record = _record(item, registry, include_closed=False)
    if refusal is not None or record is None:
        return refusal or _refused_save(
            item,
            name,
            REASON_NO_SESSION,
            strings.t("checkpoint.save.refused.no-session", ref=item.ref),
        )
    next_step = strings.t("checkpoint.save.next", ref=item.ref)

    # From here the item is silent on this machine: the guard drops every event
    # for a saved item, so whatever fails below leaves it paused.
    ownership_local.mark_saved(
        registry,
        item,
        owner=name,
        lease_state=read.state or None,
        comment_id=read.comment_id or None,
    )
    registry.pause(item)

    probe: SessionProbe = runner or TmuxRunner()
    in_turn = turn_running or (lambda one: _turn_running(one, config))
    live = [
        endpoint.work_item.ref
        for endpoint in _endpoints(record)
        if _probe(probe, endpoint.tmux_target) == SESSION_LIVE
    ]
    limit_reached = _wait_for_turns(
        live, in_turn, wait_seconds, poll_seconds, sleep, clock
    )

    endpoints = _checkout_endpoints(record)
    rows = tuple(
        _save_one(record, endpoint, item, name, config) for endpoint in endpoints
    )

    def report(outcome: str, reason: str = "", detail: str = "", **more: Any):
        return SaveReport(
            item.ref,
            name,
            outcome,
            reason=reason,
            detail=detail,
            wait_limit_reached=limit_reached,
            wait_seconds=float(wait_seconds),
            checkouts=rows,
            next_step="" if outcome == OUTCOME_SAVED else next_step,
            **more,
        )

    failed = [row for row in rows if not row.ok]
    if failed:
        return report(
            OUTCOME_FAILED,
            REASON_CHECKOUT,
            strings.t("checkpoint.save.failed.checkouts", count=len(failed)),
        )
    try:
        checkouts = tuple(
            _lease_checkout(
                row.label,
                endpoint.work_item.number,
                checkpoint_git.validate_repository(row.repository),
                row.branch,
            )
            for row, endpoint in zip(rows, endpoints)
        )
        result, already = _write_saved(
            item, store, read, name, checkouts, _known_comment(registry, item)
        )
        if result is not None and not result.ok:
            return report(
                OUTCOME_FAILED,
                REASON_LEASE_WRITE,
                strings.t("checkpoint.failed.lease-write", reason=result.reason),
            )
        ownership_local.mark_saved(
            registry,
            item,
            owner=name,
            lease_state=STATE_SAVED,
            comment_id=(result.comment_id if result else read.comment_id) or None,
        )
    except ValueError as exc:
        # A repository or branch the comment cannot state: nothing was written.
        logger.warning("could not state the checkouts of %s: %s", item.ref, exc)
        return report(
            OUTCOME_FAILED,
            REASON_LEASE_WRITE,
            strings.t(
                "checkpoint.failed.lease-write",
                reason=strings.t("checkpoint.failed.checkouts-not-statable"),
            ),
        )
    eventlog.emit(
        "checkpoint.saved",
        work_item=item.ref,
        instance=name,
        checkouts=len(rows),
        checkpoint_commits=sum(1 for row in rows if row.checkpoint_commit),
        wait_limit_reached=limit_reached or None,
    )
    return report(OUTCOME_SAVED, already_saved=already)


def _yes_no(value: bool) -> str:
    if value:
        return strings.t("checkpoint.word.yes")
    return strings.t("checkpoint.word.no")


def _document(report: Any) -> Mapping[str, Any]:
    """``report`` as its document. The renderers work from the document and not
    from the report object, so a report that crossed the service prints the same
    text as one made in this process."""
    return report if isinstance(report, Mapping) else report.to_dict()


def render_save(report: Union[SaveReport, Mapping[str, Any]]) -> str:
    """``report`` as the block ``checkpoint save`` prints for one item: one row
    per checkout, then the result line. Takes the report or its
    :meth:`SaveReport.to_dict` document."""
    doc = _document(report)
    ref = doc["workItem"]
    lines = [strings.t("checkpoint.save.title", ref=ref, instance=doc["instance"])]
    if doc.get("waitLimitReached"):
        lines.append(
            strings.t(
                "checkpoint.save.wait-limit",
                limit=f"{float(doc.get('waitSeconds') or 0):g}",
            )
        )
    for checkout in doc.get("checkouts") or ():
        if checkout["ok"]:
            lines.append(
                strings.t(
                    "checkpoint.save.checkout",
                    label=checkout["label"],
                    repository=checkout["repository"] or "-",
                    branch=checkout["branch"],
                    head=checkout["pushedHead"],
                    commit=_yes_no(checkout["checkpointCommit"]),
                )
            )
        else:
            lines.append(
                strings.t(
                    "checkpoint.save.checkout-failed",
                    label=checkout["label"],
                    path=checkout["path"],
                    repository=checkout["repository"] or "-",
                    branch=checkout["branch"] or "-",
                    error=checkout["error"],
                )
            )
        # Listed for every checkout that was pushed, also one that failed
        # after the push: those files are on the remote either way.
        if checkout.get("pushedHead"):
            lines += [
                strings.t("checkpoint.save.untracked", path=path)
                for path in checkout.get("untrackedAdded") or ()
            ]
    if doc["ok"] and doc.get("alreadySaved"):
        lines.append(strings.t("checkpoint.save.result.already", ref=ref))
    elif doc["ok"]:
        lines.append(strings.t("checkpoint.save.result.saved", ref=ref))
    elif doc["outcome"] == OUTCOME_REFUSED:
        lines.append(
            strings.t("checkpoint.save.result.refused", ref=ref, detail=doc["detail"])
        )
    else:
        lines.append(
            strings.t("checkpoint.save.result.failed", ref=ref, detail=doc["detail"])
        )
        if doc.get("nextStep"):
            lines.append(doc["nextStep"])
    return "\n".join(lines)


# -- resume ----------------------------------------------------------------------------

OUTCOME_RESUMED = "resumed"
OUTCOME_ALREADY = "already-working"

REASON_OUT_OF_SCOPE = "out-of-scope"
REASON_SESSION = "session-failed"
REASON_LEASE_LOST = "lease-lost"
REASON_START = "start-failed"
REASON_PASTE = "paste-failed"
#: The pushed ``work-item-state.json`` could not be read or interpreted.
REASON_STATE = "state-unreadable"

#: Why the pushed state file was refused: the suffix of its sentence in the
#: catalogue (``checkpoint.resume.state.<code>``).
STATE_NOT_A_FILE = "not-a-file"
STATE_TOO_LARGE = "too-large"
STATE_UNREADABLE = "unreadable"
STATE_NOT_JSON = "not-json"
STATE_NOT_OBJECT = "not-object"
STATE_INVALID = "invalid"

#: The most bytes of a pushed state file ``resume`` reads. The file is written
#: by whoever can push to the branch; a real one is a few kilobytes.
STATE_FILE_LIMIT = 4 * 1024 * 1024

#: Why ``resume`` refused one checkout.
CHECKOUT_REPOSITORY = "repository-not-allowed"
CHECKOUT_BRANCH_MISSING = "branch-missing"
CHECKOUT_LOCAL_WORK = "local-work"
CHECKOUT_WRONG_BRANCH = "wrong-branch"
CHECKOUT_NO_WORKSPACE = "no-workspace"
CHECKOUT_WORKSPACE = "workspace-failed"
CHECKOUT_PROVIDER = "provider-failed"
CHECKOUT_NOT_NAMED = "not-named"
CHECKOUT_SHARED = "shared-worktree"

#: Why a pull request got no checkout and no session, without failing the item.
SKIPPED_FORK = "fork"
SKIPPED_REPOSITORY = CHECKOUT_REPOSITORY

#: How a checkout came to be at the remote head.
PREPARED_CLONED = "cloned"
PREPARED_UPDATED = "updated"
PREPARED_CURRENT = "current"
PREPARED_LOCAL = "local"

#: What ``resume`` did for one session.
SESSION_KEPT = "kept"
SESSION_CONTINUED = "continued"
SESSION_NEW = "new"
#: Why one session failed.
SESSION_CHOICE = "choice-not-allowed"
SESSION_NO_HARNESS = "harness-unavailable"
SESSION_HOOK = "hook-refused"
SESSION_START_FAILED = "start-failed"
SESSION_PASTE_FAILED = "paste-failed"

#: Seconds allowed to one session step: a harness start, a paste, a kill.
DEFAULT_SESSION_SECONDS = 120.0

_NODE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def render_resumed_message(
    *,
    instance: str,
    node: str = "",
    new_conversation: bool = False,
    commits: Sequence[str] = (),
) -> str:
    """The message a resumed session is sent.

    Fixed text from ``prompts/checkpoint/`` with four values, each of a closed
    form: the instance name (the instance grammar; anything else raises), the
    process node (a node id, else the line is left out), whether the
    conversation is new, and the commits that hold unfinished work (full
    hexadecimal commit ids; anything else is dropped). No free text from a
    comment, a commit message or a pushed file can reach it: the
    caller has nothing else to pass. The caller also checks that ``node`` is a
    node of the item's graph.
    """
    if not isinstance(instance, str) or not NAME_RE.fullmatch(instance):
        raise ValueError(f"not an instance name: {instance!r}")
    node_line = ""
    if isinstance(node, str) and _NODE_ID_RE.fullmatch(node):
        node_line = prompts.render("checkpoint/resumed-node", inline=True, node=node)
    conversation = (
        prompts.load("checkpoint/resumed-conversation-new", inline=True)
        if new_conversation
        else prompts.load("checkpoint/resumed-conversation-continued", inline=True)
    )
    ids = [sha for sha in commits if checkpoint_git.is_commit_id(sha)]
    if ids:
        listed = "".join(
            prompts.render("checkpoint/resumed-commit", commit=sha) for sha in ids
        )
        unfinished = prompts.render(
            "checkpoint/resumed-commits", inline=True, commits=listed
        )
    else:
        unfinished = prompts.load("checkpoint/resumed-no-commits", inline=True)
    return prompts.render(
        "checkpoint/resumed",
        inline=True,
        instance=instance,
        node_line=node_line,
        conversation=conversation,
        unfinished=unfinished,
    )


@dataclass(frozen=True)
class ResumedCheckout:
    """One checkout ``resume`` prepared, or refused."""

    label: str
    repository: str = ""
    branch: str = ""
    path: str = ""
    #: The branch head the checkout is at.
    head: str = ""
    head_is_checkpoint: bool = False
    #: ``cloned`` | ``updated`` | ``current`` | ``local``.
    prepared: str = ""
    reason: str = ""
    error: str = ""
    #: Why there is no checkout, and no session, for this pull request although
    #: nothing failed (``fork`` | ``repository-not-allowed``), and the sentence.
    #: Both empty for a checkout that was prepared or that failed.
    skipped: str = ""
    note: str = ""

    @property
    def ok(self) -> bool:
        return not self.reason

    def to_dict(self) -> Dict[str, Any]:
        return {
            "label": self.label,
            "repository": self.repository,
            "branch": self.branch,
            "path": self.path,
            "head": self.head,
            "headIsCheckpoint": self.head_is_checkpoint,
            "prepared": self.prepared,
            "ok": self.ok,
            "reason": self.reason,
            "error": self.error,
            "skipped": self.skipped,
            "note": self.note,
        }


@dataclass(frozen=True)
class ResumedSession:
    """One session ``resume`` kept, continued or started — or could not."""

    ref: str
    label: str
    checkout: str = ""
    #: ``kept`` | ``continued`` | ``new``; empty when it failed before one applied.
    action: str = ""
    new_conversation: bool = False
    head_is_checkpoint: bool = False
    tmux_target: str = ""
    reason: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.reason

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ref": self.ref,
            "label": self.label,
            "checkout": self.checkout,
            "action": self.action,
            "newConversation": self.new_conversation,
            "headIsCheckpoint": self.head_is_checkpoint,
            "tmuxTarget": self.tmux_target,
            "ok": self.ok,
            "reason": self.reason,
            "error": self.error,
        }


@dataclass(frozen=True)
class ResumeReport:
    """What ``checkpoint resume`` did for one work item."""

    work_item: str
    instance: str
    #: ``resumed`` | ``already-working`` | ``failed`` | ``refused``.
    outcome: str
    reason: str = ""
    detail: str = ""
    #: The item was taken from an instance that never saved it.
    take_over: bool = False
    #: The other instance the lease named before; empty when none.
    previous_owner: str = ""
    #: Work the previous instance never pushed cannot be recovered.
    unrecoverable: bool = False
    #: The item had no ownership comment and this run created it.
    created_comment: bool = False
    #: No comment and no local checkout: the item was started from the ticket.
    no_saved_work: bool = False
    checkouts: Tuple[ResumedCheckout, ...] = ()
    sessions: Tuple[ResumedSession, ...] = ()

    @property
    def ok(self) -> bool:
        return self.outcome in (OUTCOME_RESUMED, OUTCOME_ALREADY) and not self.reason

    def to_dict(self) -> Dict[str, Any]:
        return {
            "workItem": self.work_item,
            "instance": self.instance,
            "outcome": self.outcome,
            "ok": self.ok,
            "reason": self.reason,
            "detail": self.detail,
            "takeOver": self.take_over,
            "previousOwner": self.previous_owner,
            "unrecoverable": self.unrecoverable,
            "createdComment": self.created_comment,
            "noSavedWork": self.no_saved_work,
            "checkouts": [checkout.to_dict() for checkout in self.checkouts],
            "sessions": [session.to_dict() for session in self.sessions],
        }


class PullState(NamedTuple):
    """What the provider says of one pull request: the only source of whether
    it is open and of its head branch."""

    open: bool
    head_branch: str
    #: The head branch is in another repository than the pull request's own:
    #: a fork, or a fork that was deleted. Its name says nothing about the
    #: branches of the base repository.
    fork: bool = False


PullLookup = Callable[[WorkItemRef], PullState]


def _head_is_elsewhere(data: Mapping[str, Any], pr: WorkItemRef) -> bool:
    """Whether the provider places the head branch outside the base repository.

    GitHub states the head's repository beside its branch, and states ``null``
    for a fork that no longer exists. A reply that does not state it at all is
    not taken for a fork.
    """
    head = data.get("head")
    if not isinstance(head, Mapping) or "repo" not in head:
        return False
    repo = head.get("repo")
    name = repo.get("full_name") if isinstance(repo, Mapping) else ""
    base = data.get("base")
    base_repo = base.get("repo") if isinstance(base, Mapping) else None
    own = base_repo.get("full_name") if isinstance(base_repo, Mapping) else ""
    own = str(own or f"{pr.owner}/{pr.repo}")
    return not name or str(name).lower() != own.lower()


def _provider_pulls(
    github: Optional[Any], config: Optional[Mapping[str, Any]], timeout: float
) -> PullLookup:
    """Pull-request state through the GitHub client ``config`` describes."""

    def look(pr: WorkItemRef) -> PullState:
        from ..ghapi import GitHubApiConfig, GitHubClient

        client = github or GitHubClient.shared(
            GitHubApiConfig.from_cli_config(config), timeout=timeout
        )
        data = client.get_pull(pr.owner, pr.repo, pr.number, host=pr.host)
        head = data.get("head")
        branch = head.get("ref") if isinstance(head, Mapping) else ""
        return PullState(
            open=data.get("state") == "open" and not data.get("merged"),
            head_branch=str(branch or ""),
            fork=_head_is_elsewhere(data, pr),
        )

    return look


def _scope_refusal(
    item: WorkItemRef, config: Optional[Mapping[str, Any]], registry: SessionRegistry
) -> str:
    """Why this instance may not work ``item``, as the scope decision's word;
    ``""`` when it may.

    The decision is the dispatcher's own (:func:`the_loop.instance.decide`) over
    the same managed set. A verb typed on an instance is addressed to it, as
    ``sessions start`` is, so the one refusal left is a locked instance and an
    item it does not manage. ``--take-over`` plays no part in it.
    """
    from ..instance import Address, decide
    from . import sessions as core_sessions

    document = dict(config or {})
    scope = instance_config(document)
    managed = core_sessions._managed_here(
        item, scope, str(registry.root), core_sessions._control_store(document)
    )
    decision = decide(scope, Address(name=scope.name), managed)
    return "" if decision.accepted else decision.outcome


#: How many times one ``resume`` writes the lease: once, and again each time
#: the lease was changed under it and the run may still proceed.
_LEASE_WRITE_TRIES = 3


@dataclass
class _Held:
    """One session of the run, before the lease is written."""

    ref: WorkItemRef
    checkout: ResumedCheckout
    report: ResumedSession
    #: The record to write once the lease names this instance; ``None`` for a
    #: session that was running and is only un-paused.
    session: Optional[Session] = None
    #: The adapter of a harness this run started with a new conversation and
    #: no prompt, and the identity it was launched with: what the first prompt
    #: typed into it is marked with (``HarnessAdapter.first_prompt``).
    adapter: Optional[Any] = None
    launch_id: str = ""


class _Resume:
    """One run of ``resume`` for one work item: its inputs and what it started."""

    def __init__(
        self,
        item: WorkItemRef,
        name: str,
        *,
        config: Optional[Mapping[str, Any]],
        take_over: bool,
        store: Optional[LeaseStore],
        registry: SessionRegistry,
        dispatcher: Any,
        pulls: PullLookup,
        lock_seconds: float,
        git_seconds: float,
        session_seconds: float,
    ) -> None:
        self.item = item
        self.name = name
        self.config = config
        self.take_over = take_over
        self.given_store = store
        self.registry = registry
        self.given_dispatcher = dispatcher
        self._dispatcher: Any = dispatcher
        self.pulls = pulls
        self.lock_seconds = lock_seconds
        self.git_seconds = git_seconds
        self.session_seconds = session_seconds
        #: tmux targets this run started, to end again if it fails.
        self.started: List[str] = []
        self.decision = ResumeDecision(REFUSE)
        #: The ownership comment once it names this instance, and whether this
        #: run created it.
        self.comment_id = ""
        self.created = False
        #: The pushed state file, once it was read and found to be one.
        self.pushed_state: Optional[Any] = None
        #: The run's one lease store, once it was built.
        self._store: Optional[LeaseStore] = store

    # -- collaborators -------------------------------------------------------------

    @property
    def dispatcher(self) -> Any:
        """The daemon's own dispatcher for this config: its adapters, its tmux
        runner, its workspace and its launch rules. Built on first use."""
        if self._dispatcher is None:
            from . import sessions as core_sessions

            document = dict(self.config or {})
            self._dispatcher, _ = core_sessions._dispatcher_for(
                document,
                str(self.registry.root),
                str(layout_from_config(document).portable_dir),
            )
        return self._dispatcher

    def close(self) -> None:
        """Stop a dispatcher this run built; one that was handed in is the caller's."""
        if self._dispatcher is not None and self.given_dispatcher is None:
            try:
                self._dispatcher.stop(timeout=5)
            except Exception as exc:  # noqa: BLE001 — the report is already made
                logger.debug("could not stop the dispatcher: %s", exc)

    @property
    def store(self) -> LeaseStore:
        """The run's one lease store, built on first use. May raise."""
        if self._store is None:
            self._store = lease_module.store_for(self.item, self.config)
        return self._store

    def _known(self) -> Optional[str]:
        """The comment this machine recorded: named on every read and write."""
        return _known_comment(self.registry, self.item)

    # -- reports -------------------------------------------------------------------

    def report(self, outcome: str, reason: str = "", detail: str = "", **more: Any):
        decision = self.decision
        return ResumeReport(
            self.item.ref,
            self.name,
            outcome,
            reason=reason,
            detail=detail,
            take_over=decision.take_over,
            previous_owner=decision.previous_owner,
            **more,
        )

    def refused(self, reason: str, detail: str) -> ResumeReport:
        return self.report(OUTCOME_REFUSED, reason, detail)

    # -- the run -------------------------------------------------------------------

    def run(self) -> ResumeReport:
        item, name = self.item, self.name
        # Before everything, the scope check included: nothing of an item on
        # a host this instance does not trust is read, here or on the ticket.
        untrusted = _host_refusal(item, self.config)
        if untrusted:
            return self.refused(REASON_HOST, untrusted)
        if not NAME_RE.fullmatch(name or ""):
            return self.refused(REASON_UNNAMED, strings.t("checkpoint.refused.unnamed"))
        # The scope check comes first: before the ticket is read, and before
        # anything is prepared, so that no flag and nothing written on the
        # ticket widens what this instance may work.
        scope = _scope_refusal(item, self.config, self.registry)
        if scope:
            return self.refused(
                REASON_OUT_OF_SCOPE,
                strings.t(
                    "checkpoint.resume.refused.scope",
                    ref=item.ref,
                    instance=name,
                    scope=scope,
                ),
            )
        # The item's lock is held from the read of the lease to the last paste,
        # so a `save` of the same item on this machine cannot run in the middle.
        try:
            with ownership_local.item_lock(
                self.registry, item, timeout=self.lock_seconds
            ):
                report = self._locked_run()
        except ownership_local.ItemLockTimeout:
            return self.refused(REASON_LOCK, _lock_refusal(item, self.lock_seconds))
        # Not under the item's lock: a first start takes it itself, on the
        # dispatcher's own thread.
        return self._first_start() if report is None else report

    def _locked_run(self) -> Optional[ResumeReport]:
        """The run under the item's lock; ``None`` when the item has no
        ownership comment and no checkout here, and is to be started from its
        ticket instead."""
        item, name = self.item, self.name
        self._store, no_store = _open_store(item, self.config, self._store)
        read = _read_lease(item, self._store, no_store, self.registry)
        self.decision = decision = decide_resume(
            read, this_instance=name, take_over=self.take_over
        )
        if decision.action == UNREADABLE:
            return self.refused(
                UNREADABLE,
                strings.t("checkpoint.refused.unreadable", reason=decision.detail),
            )
        if decision.action == NEEDS_TAKE_OVER:
            return self.refused(
                NEEDS_TAKE_OVER,
                strings.t(
                    "checkpoint.resume.refused.needs-take-over",
                    ref=item.ref,
                    owner=decision.previous_owner,
                ),
            )
        if not decision.proceeds:
            return self.refused(REASON_UNNAMED, strings.t("checkpoint.refused.unnamed"))
        record = self.registry.find_by_work_item(item)
        if self._already_working(read, record):
            return self.report(
                OUTCOME_ALREADY,
                detail=strings.t("checkpoint.resume.already-working", ref=item.ref),
            )
        if read.absent and not self._has_local_checkout(record):
            return None
        return self._held_run(read, record)

    def _already_working(self, read: LeaseRead, record: Optional[Session]) -> bool:
        """This instance owns the item ``working`` and all its sessions run."""
        if not (self.decision.already_owner and read.state == STATE_WORKING):
            return False
        if record is None or record.is_paused:
            return False
        standing = ownership_local.standing(self.registry, self.item)
        if standing in (ownership_local.SAVED, ownership_local.STOOD_DOWN):
            return False
        endpoints = [record] + [
            pr for pr in record.pull_requests if pr.is_live and pr.tmux_target
        ]
        return all(self._running(endpoint) for endpoint in endpoints)

    def _running(self, endpoint: Session) -> bool:
        return bool(endpoint.tmux_target) and (
            _probe(self.dispatcher.tmux, endpoint.tmux_target) == SESSION_LIVE
        )

    @staticmethod
    def _has_local_checkout(record: Optional[Session]) -> bool:
        return record is not None and bool(record.cwd) and Path(record.cwd).is_dir()

    # -- the held state --------------------------------------------------------------

    def _held_run(self, read: LeaseRead, record: Optional[Session]) -> ResumeReport:
        """Everything from the first pause to the last paste, under the item's lock.

        Whatever way the run leaves before its sessions are registered — a
        refusal, an error, an interrupt — the sessions it started are ended and
        the ones that were running stay paused. Nothing is left in a
        tmux target that a later ``resume`` would find occupied.
        """
        try:
            return self._build(read, record)
        finally:
            # Empty once `_release` has registered the sessions, or `_fail`
            # has ended them.
            self._end_started()

    def _build(self, read: LeaseRead, record: Optional[Session]) -> ResumeReport:
        item = self.item
        if record is not None:
            # Whatever runs here stays held until the lease names this instance.
            self.registry.pause(item)
        own = self._work_item_checkout(read, record)
        if not own.ok:
            return self._fail(REASON_CHECKOUT, [own], [])
        unreadable = self._read_pushed_state(own.path)
        if unreadable:
            return self._fail(
                REASON_STATE,
                [own],
                [],
                strings.t(
                    "checkpoint.resume.failed.state",
                    reason=strings.section("checkpoint.resume.state").get(
                        unreadable, unreadable
                    ),
                ),
            )
        planned = self._pull_request_checkouts(read, record, own)
        rows = [own] + [row for _, row in planned]
        if any(not row.ok for row in rows):
            return self._fail(REASON_CHECKOUT, rows, [])

        held: List[_Held] = []
        endpoints = [(item, own)] + [(ref, row) for ref, row in planned if ref]
        for ref, row in endpoints:
            one = self._hold_session(ref, row, record, own.path)
            held.append(one)
            if not one.report.ok:
                return self._fail(REASON_SESSION, rows, [h.report for h in held])

        failure = self._write_lease(read, rows, endpoints)
        if failure is not None:
            reason, detail = failure
            if reason == NEEDS_TAKE_OVER:
                # The owner went back to work while this run prepared: the
                # same refusal as when the first read says so, with nothing
                # this run started left running.
                self._end_started()
                return self.refused(reason, detail)
            return self._fail(reason, rows, [h.report for h in held], detail)
        return self._release(read, record, rows, held)

    def _fail(
        self,
        reason: str,
        rows: Sequence[ResumedCheckout],
        sessions: Sequence[ResumedSession],
        detail: str = "",
    ) -> ResumeReport:
        """End the sessions this run started and leave the rest paused."""
        self._end_started()
        if not detail:
            failed = sum(1 for row in rows if not row.ok)
            detail = (
                strings.t("checkpoint.resume.failed.checkouts", count=failed)
                if reason == REASON_CHECKOUT
                else strings.t("checkpoint.resume.failed.sessions")
            )
        return self.report(
            OUTCOME_FAILED,
            reason,
            detail,
            checkouts=tuple(rows),
            sessions=tuple(sessions),
        )

    def _end_started(self) -> None:
        """End every tmux session this run started and has not registered."""
        started, self.started = self.started, []
        for target in started:
            try:
                self.dispatcher.tmux.kill_target(target, timeout=self.session_seconds)
            except Exception as exc:  # noqa: BLE001 — the failure is reported anyway
                logger.warning("could not end tmux session %s: %s", target, exc)

    # -- the pushed state file -------------------------------------------------------

    def _read_pushed_state(self, own_path: str) -> str:
        """Read the pushed ``work-item-state.json`` of the work item's checkout.

        ``""`` when there is none or it was read (it is then
        ``self.pushed_state``); else why it was refused, as one of the
        ``STATE_*`` codes. The file is written by whoever can push to the
        branch, so nothing about it is assumed: it must be a regular file of at
        most :data:`STATE_FILE_LIMIT` bytes that holds a JSON object the state
        reader accepts. Every other reader of the file in this run comes after
        this one, so none of them meets a file this refused.
        """
        from ..graph.state import WorkItemState

        spec_dir = self.dispatcher._spec_dir_for(self.item, own_path)
        if spec_dir is None:
            return ""
        path = WorkItemState.existing_path(spec_dir)
        if path is None:
            return ""
        try:
            if path.is_symlink():
                return STATE_NOT_A_FILE
            if path.stat().st_size > STATE_FILE_LIMIT:
                return STATE_TOO_LARGE
            with path.open("rb") as handle:
                raw = handle.read(STATE_FILE_LIMIT + 1)
        except OSError as exc:
            logger.warning("could not read the pushed state file %s: %s", path, exc)
            return STATE_UNREADABLE
        if len(raw) > STATE_FILE_LIMIT:
            return STATE_TOO_LARGE
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            logger.warning("the pushed state file %s is not JSON: %s", path, exc)
            return STATE_NOT_JSON
        if not isinstance(data, dict):
            return STATE_NOT_OBJECT
        try:
            self.pushed_state = WorkItemState.load(spec_dir, spec_dir.name)
        except Exception as exc:  # noqa: BLE001 — any shape the reader rejects
            logger.warning("the pushed state file %s is not a state: %s", path, exc)
            return STATE_INVALID
        return ""

    # -- checkouts -----------------------------------------------------------------

    def _work_item_checkout(
        self, read: LeaseRead, record: Optional[Session]
    ) -> ResumedCheckout:
        """The work item's checkout, on the branch the lease names, at the head of
        that branch on the remote. With no lease, the local one as it is."""
        item = self.item
        local = record.cwd if self._has_local_checkout(record) and record else ""
        named = next((c for c in read.checkouts if c.label == LABEL_WORK_ITEM), None)
        row = ResumedCheckout(LABEL_WORK_ITEM, path=local)
        if named is None:
            return self._local_checkout(row, local)
        try:
            repository = checkpoint_git.validate_repository(named.repository)
            branch = checkpoint_git.validate_ref_name(named.branch)
        except checkpoint_git.CheckpointGitError as exc:
            reason, error = _git_failure(exc)
            return replace(row, reason=reason, error=error)
        row = replace(row, repository=repository, branch=branch)
        try:
            origin = origin_repository(item, self.config)
        except ValueError:
            origin = ""
        if not origin or repository.lower() != origin.lower():
            # Not the work item's own repository: nothing is cloned or fetched
            # for it.
            return replace(
                row,
                reason=CHECKOUT_REPOSITORY,
                error=strings.t("checkpoint.resume.checkout.repository"),
            )
        return self._prepare(item, row, local)

    def _local_checkout(self, row: ResumedCheckout, local: str) -> ResumedCheckout:
        """A checkout this instance holds, used as it is: the lease names none."""
        if not local:
            return replace(
                row,
                reason=CHECKOUT_NOT_NAMED,
                error=strings.t("checkpoint.resume.checkout.not-named"),
            )
        try:
            status = checkpoint_git.status(local, exclude=_left_out(local, self.config))
            if status.branch is None:
                raise checkpoint_git.NotOnBranchError(Path(local))
            branch = checkpoint_git.validate_ref_name(status.branch)
            repository = checkpoint_git.validate_repository(
                origin_repository(self.item, self.config)
            )
        except checkpoint_git.CheckpointGitError as exc:
            reason, error = _git_failure(exc)
            return replace(row, reason=reason, error=error)
        except ValueError:
            return replace(
                row,
                reason=CHECKOUT_REPOSITORY,
                error=strings.t("checkpoint.resume.checkout.repository"),
            )
        return replace(
            row,
            repository=repository,
            branch=branch,
            head=status.head or "",
            head_is_checkpoint=status.head_is_checkpoint,
            prepared=PREPARED_LOCAL,
        )

    def _prepare(
        self, ref: WorkItemRef, row: ResumedCheckout, local: str
    ) -> ResumedCheckout:
        """Bring ``ref``'s checkout to the remote head of ``row.branch``.

        The branch must exist on the remote and is never created: a branch
        name read from the ticket never makes a new branch. A checkout this machine holds only ever moves forward; one with
        commits or changes the remote lacks is named and left alone.
        The same holds for a local branch that has no checkout: where a new
        worktree would be built on a branch of this machine's clone that has
        commits the remote lacks, the clone is named and nothing is built,
        because building it would move that branch to the remote head.
        """
        from ..webhook.dispatcher import _repo_payload
        from ..workspace import WorkspaceError

        dispatcher = self.dispatcher
        branch = row.branch
        path: Optional[Path] = Path(local) if local else None
        workspace = target = None
        try:
            source: Union[str, Path]
            if path is not None:
                source = path
            else:
                workspace = dispatcher.workspace
                payload = _repo_payload(ref, dispatcher.cli_config)
                target = dispatcher._repo_target(payload) if payload else None
                if workspace is None or target is None:
                    return replace(
                        row,
                        reason=CHECKOUT_NO_WORKSPACE,
                        error=strings.t("checkpoint.resume.checkout.no-workspace"),
                    )
                source = target.clone_url
            if not checkpoint_git.remote_branch_exists(
                source, branch, timeout=self.git_seconds
            ):
                return replace(
                    row,
                    reason=CHECKOUT_BRANCH_MISSING,
                    error=strings.t(
                        "checkpoint.resume.checkout.branch-missing", branch=branch
                    ),
                )
            prepared = ""
            if path is None:
                assert workspace is not None  # decided above, with `target`
                clone = self._clone_with_unpushed_branch(workspace, target, branch)
                if clone:
                    return replace(
                        row,
                        path=clone,
                        reason=CHECKOUT_LOCAL_WORK,
                        error=strings.t(
                            "checkpoint.resume.checkout.local-branch",
                            path=clone,
                            branch=branch,
                        ),
                    )
                path = Path(
                    workspace.prepare(
                        target,
                        ref.slug,
                        branch=branch,
                        require_branch=True,
                        timeout=self.git_seconds,
                    )
                )
                prepared = PREPARED_CLONED
            checkout = path
            row = replace(row, path=str(checkout))
            left_out = _left_out(checkout, self.config)
            moved = checkpoint_git.fetch_and_fast_forward(
                checkout, branch, timeout=self.git_seconds, exclude=left_out
            )
            status = checkpoint_git.status(checkout, exclude=left_out)
        except checkpoint_git.LocalWorkWouldBeLostError:
            return replace(
                row,
                reason=CHECKOUT_LOCAL_WORK,
                error=strings.t("checkpoint.resume.checkout.local-work"),
            )
        except checkpoint_git.WrongBranchError as exc:
            return replace(
                row,
                reason=CHECKOUT_WRONG_BRANCH,
                error=strings.t(
                    "checkpoint.resume.checkout.wrong-branch",
                    actual=exc.actual,
                    expected=exc.expected,
                ),
            )
        except checkpoint_git.CheckpointGitError as exc:
            logger.warning("could not prepare the checkout of %s: %s", ref.ref, exc)
            reason, error = _git_failure(exc)
            return replace(row, reason=reason, error=error)
        except WorkspaceError as exc:
            logger.warning("could not prepare the checkout of %s: %s", ref.ref, exc)
            return replace(
                row,
                reason=CHECKOUT_WORKSPACE,
                error=strings.t("checkpoint.resume.checkout.workspace"),
            )
        return replace(
            row,
            head=status.head or "",
            head_is_checkpoint=status.head_is_checkpoint,
            prepared=prepared
            or (PREPARED_UPDATED if moved.updated else PREPARED_CURRENT),
        )

    def _clone_with_unpushed_branch(
        self, workspace: Any, target: Any, branch: str
    ) -> str:
        """The directory of this machine's clone when a worktree on ``branch``
        would be built over a local branch that has commits the remote lacks;
        ``""`` otherwise.

        Only the worktree strategy shares one clone between work items, so only
        there can a local branch outlive its worktree: cleanup removes the
        worktree and keeps the branch.
        """
        if getattr(workspace, "strategy", "") != "worktree":
            return ""
        clone = Path(workspace.repo_dir(target))
        if not (clone / ".git").exists():
            return ""
        unpushed = checkpoint_git.local_branch_unpushed(
            clone, branch, timeout=self.git_seconds
        )
        return str(clone) if unpushed else ""

    def _trusted_repositories(self, record: Optional[Session]) -> Tuple[str, set]:
        """``(host, repositories)``: the GitHub host of the work item, and the
        repositories on it that this instance itself associates with the item,
        as lower-case ``owner/repo``. ``("", set())`` for an item this instance
        cannot place (a Jira project it has no mapping for).

        Every source is this machine's own; none is read from the branch:

        * the work item's own repository — for a Jira ticket, the one its
          project maps to in this instance's configuration;
        * the repositories this instance declares (``repositories``);
        * the repository of each pull request in this instance's session
          record of the item;
        * the repository of each pull request in this instance's portable
          record of the item (its poll ledgers).
        """
        from ..repos import declared_repositories
        from ..sessions.refs import DEFAULT_GITHUB_HOST, origin_ref
        from ..workitem import PULL_REQUESTS

        def host_of(ref: WorkItemRef) -> str:
            return (ref.host or DEFAULT_GITHUB_HOST).lower()

        try:
            origin = origin_ref(self.item, self.config)
        except ValueError as exc:
            logger.warning("%s names no repository: %s", self.item.ref, exc)
            return "", set()
        host = host_of(origin)
        trusted = {f"{origin.owner}/{origin.repo}".lower()}
        known: List[WorkItemRef] = []
        for declared in declared_repositories(self.config):
            if declared.host.lower() == host:
                trusted.add(f"{declared.owner}/{declared.repo}".lower())
        if record is not None:
            known += [endpoint.work_item for endpoint in record.pull_requests]
        try:
            ledgers = self.dispatcher.control_store.store.read(self.item).get(
                PULL_REQUESTS
            )
        except Exception as exc:  # noqa: BLE001 — no record adds no repository
            logger.debug("no portable record of %s: %s", self.item.ref, exc)
            ledgers = None
        for key in ledgers if isinstance(ledgers, Mapping) else ():
            try:
                known.append(WorkItemRef.parse(str(key)))
            except ValueError:
                continue
        for ref in known:
            if ref.provider == "github" and host_of(ref) == host:
                trusted.add(f"{ref.owner}/{ref.repo}".lower())
        return host, trusted

    def _linked_pull_requests(
        self, record: Optional[Session]
    ) -> Tuple[Dict[str, WorkItemRef], List[WorkItemRef]]:
        """``(linked, refused)``: the pull requests ``resume`` may act on, and
        those the pushed state file lists that it may not.

        The pushed ``work-item-state.json`` is written by whoever can push to
        the branch, so it proposes pull requests and decides nothing (abuse
        case 2). A pull request it lists is **linked** only when

        * its host is the work item's GitHub host, **and**
        * its repository is the work item's own (for a Jira ticket, the one its
          project maps to in this instance's configuration), or one this
          instance's own configuration or own records already associate with
          the item (:meth:`_trusted_repositories`).

        Any other is **refused**: the caller names it, and nothing is cloned,
        fetched or asked of the provider for it. A pull request this instance
        holds a session for is linked from that record, which is this
        machine's own. An entry that does not parse as a GitHub pull-request
        ref is dropped.

        The same set is what a ``Checkout:`` line of the lease is checked
        against, so a line cannot name a repository that only the pushed file
        knows.
        """
        from ..sessions.refs import DEFAULT_GITHUB_HOST

        linked: Dict[str, WorkItemRef] = {}
        refused: List[WorkItemRef] = []
        host, trusted = self._trusted_repositories(record)
        state = self.pushed_state
        for entry in state.pull_requests if state is not None else ():
            if entry.is_self:
                continue
            try:
                ref = WorkItemRef.parse(entry.ref)
            except ValueError:
                continue
            if ref.provider != "github" or ref.ref == self.item.ref:
                continue
            allowed = (ref.host or DEFAULT_GITHUB_HOST).lower() == host and (
                f"{ref.owner}/{ref.repo}".lower() in trusted
            )
            if allowed:
                linked.setdefault(ref.ref, ref)
            elif ref.ref not in {one.ref for one in refused}:
                refused.append(ref)
        for endpoint in record.pull_requests if record is not None else []:
            if endpoint.is_live:
                linked.setdefault(endpoint.work_item.ref, endpoint.work_item)
        return linked, refused

    def _pull_request_checkouts(
        self, read: LeaseRead, record: Optional[Session], own: ResumedCheckout
    ) -> List[Tuple[Optional[WorkItemRef], ResumedCheckout]]:
        """A checkout for each open pull request that has a session of its own
        and a refusal for each checkout line of the lease, and each pull
        request of the pushed state file, that is outside the repositories this
        instance associates with the item: what the ticket or a pushed file
        says never makes this instance clone or act on another repository
        (:meth:`_linked_pull_requests` states the rule).

        A row with no ref has no session. It is a refusal when it has a reason,
        and otherwise a pull request that is only reported: one whose branch
        lives in a fork has no branch in the repository this instance clones,
        so it gets no checkout and no session, and the item goes on without it.
        """
        from ..webhook.dispatcher import _same_path

        dispatcher = self.dispatcher
        linked, refused = self._linked_pull_requests(record)
        rows: List[Tuple[Optional[WorkItemRef], ResumedCheckout]] = []
        tmux = dispatcher._tmux_for(self.item, own.path)
        for ref in refused:
            label = Checkout.pull_request(ref.number, "-", "-").label
            text = strings.t("checkpoint.resume.checkout.pushed-repository")
            row = ResumedCheckout(label, repository=f"{ref.owner}/{ref.repo}")
            if tmux.splits_pull_requests:
                # It would have been given a checkout and a session: refuse.
                row = replace(row, reason=CHECKOUT_REPOSITORY, error=text)
            else:
                row = replace(row, skipped=SKIPPED_REPOSITORY, note=text)
            rows.append((None, row))
        for line in read.checkouts:
            number = line.pr_number
            if number is None:
                continue
            if not any(
                ref.number == number
                and f"{ref.owner}/{ref.repo}".lower() == line.repository.lower()
                for ref in linked.values()
            ):
                rows.append(
                    (
                        None,
                        ResumedCheckout(
                            line.label,
                            reason=CHECKOUT_REPOSITORY,
                            error=strings.t("checkpoint.resume.checkout.not-linked"),
                        ),
                    )
                )
        if any(not row.ok for _, row in rows):
            return rows
        for ref in linked.values():
            endpoint = record.endpoint_for(ref) if record is not None else None
            local = ""
            if (
                endpoint is not None
                and endpoint.is_live
                and endpoint.cwd
                and Path(endpoint.cwd).is_dir()
                and not _same_path(endpoint.cwd, own.path)
            ):
                local = endpoint.cwd
            splits = tmux.splits_pull_requests and (
                tmux.splits_same_repository
                or not dispatcher._in_origin_repository(ref, self.item)
            )
            if not (splits or local):
                continue
            label = Checkout.pull_request(ref.number, "-", "-").label
            row = ResumedCheckout(
                label, repository=f"{ref.owner}/{ref.repo}", path=local
            )
            try:
                pull = self.pulls(ref)
            except Exception as exc:  # noqa: BLE001 — named, and the item fails
                logger.warning("could not read the state of %s: %s", ref.ref, exc)
                rows.append(
                    (
                        ref,
                        replace(
                            row,
                            reason=CHECKOUT_PROVIDER,
                            error=strings.t(
                                "checkpoint.resume.checkout.provider",
                                error=exc.__class__.__name__,
                            ),
                        ),
                    )
                )
                continue
            if not pull.open:
                continue
            if pull.fork:
                # The head branch is not in the repository this instance
                # clones. A branch of the same name there is another branch.
                rows.append(
                    (
                        None,
                        replace(
                            row,
                            path="",
                            skipped=SKIPPED_FORK,
                            note=strings.t("checkpoint.resume.checkout.fork"),
                        ),
                    )
                )
                continue
            try:
                row = replace(
                    row,
                    repository=checkpoint_git.validate_repository(row.repository),
                    branch=checkpoint_git.validate_ref_name(pull.head_branch),
                )
            except checkpoint_git.CheckpointGitError as exc:
                reason, error = _git_failure(exc)
                rows.append((ref, replace(row, reason=reason, error=error)))
                continue
            row = self._prepare(ref, row, local)
            if row.ok and _same_path(row.path, own.path):
                # Two harness sessions never share a working tree.
                row = replace(
                    row,
                    reason=CHECKOUT_SHARED,
                    error=strings.t("checkpoint.resume.checkout.shared"),
                )
            rows.append((ref, row))
        return rows

    # -- sessions ------------------------------------------------------------------

    def _choice_refusal(self, existing: Optional[Session], own_path: str) -> str:
        """Why the harness, model or effort the pushed state names may not be
        launched here, or ``""``.

        The validation is the one every session start applies
        (``Dispatcher._harness_for`` and ``_resolved_choice``). A normal start
        falls back to the default for a value it drops; ``resume`` refuses, so
        that a pushed file never decides quietly what runs.
        """
        dispatcher = self.dispatcher
        chosen = dispatcher._frozen_choices(self.item, own_path)
        harness = existing.harness if existing is not None else ""
        if not harness:
            harness = dispatcher._harness_for(self.item, own_path)
            if chosen.get("harness") and chosen["harness"] != harness:
                return strings.t("checkpoint.resume.session.harness-not-allowed")
        model, effort = dispatcher._resolved_choice(self.item, harness, own_path)
        if chosen.get("model") and chosen["model"] != model:
            return strings.t("checkpoint.resume.session.model-not-allowed")
        if chosen.get("effort") and chosen["effort"] != effort:
            return strings.t("checkpoint.resume.session.effort-not-allowed")
        return ""

    def _hold_session(
        self,
        ref: WorkItemRef,
        row: ResumedCheckout,
        record: Optional[Session],
        own_path: str,
    ) -> _Held:
        """One session, in the held state: a running one stays paused, and a
        harness this run starts receives no prompt."""
        dispatcher = self.dispatcher
        item = self.item
        existing = record.endpoint_for(ref) if record is not None else None
        if existing is not None and not existing.is_live:
            existing = None
        report = ResumedSession(
            ref.ref,
            row.label,
            checkout=row.path,
            head_is_checkpoint=row.head_is_checkpoint,
        )

        def failed(reason: str, error: str) -> _Held:
            return _Held(ref, row, replace(report, reason=reason, error=error))

        if existing is not None and self._running(existing):
            # Still running here: un-paused later, and never doubled.
            kept = replace(
                report, action=SESSION_KEPT, tmux_target=existing.tmux_target
            )
            return _Held(ref, row, kept)
        refusal = self._choice_refusal(existing, own_path)
        if refusal:
            return failed(SESSION_CHOICE, refusal)
        harness = (existing.harness if existing is not None else "") or (
            dispatcher._harness_for(item, own_path)
        )
        adapter = dispatcher._adapter_for(item, harness, own_path)
        if adapter is None or not adapter.is_available():
            return failed(
                SESSION_NO_HARNESS,
                strings.t("checkpoint.resume.session.no-harness", harness=harness),
            )
        dispatcher._prepare_environment(adapter, ref, row.path)
        model, effort = dispatcher._resolved_choice(item, harness, own_path)
        launch = dispatcher._before_launch(
            item,
            ref,
            adapter,
            "",
            row.path,
            model,
            effort,
            respawn=existing is not None,
            harness=harness,
        )
        if not launch.proceed:
            return failed(
                SESSION_HOOK,
                strings.t(
                    "checkpoint.resume.session.hook-refused",
                    reason=launch.reason or "-",
                ),
            )
        target = dispatcher.tmux.target_for(ref)
        session_id = ""
        if existing is not None and existing.harness_session_id:
            # The conversation this machine recorded, by the path a respawn
            # uses — with an empty prompt, so nothing is said yet.
            try:
                session_id = (
                    dispatcher._try_resume(replace(existing, cwd=row.path), adapter, "")
                    or ""
                )
            except BaseException:
                # The attempt may have left a session at the target.
                self.started.append(target)
                raise
        action = SESSION_CONTINUED if session_id else SESSION_NEW
        launch_id = ""
        if session_id:
            self.started.append(target)
        else:
            # A new conversation, started with no prompt: no harness begins a
            # turn before the lease names this instance. A harness that names
            # its own conversation (Codex) is found again through the marker
            # its first prompt carries, which `_tell` types after the write.
            launch_id = session_id = str(uuid.uuid4())
            result = dispatcher.tmux.spawn(
                ref,
                adapter,
                "",
                cwd=row.path,
                session_id=session_id,
                timeout=self.session_seconds,
            )
            if not result.ok and getattr(result, "session_exists", False):
                # Something this instance has no record of holds the name. It
                # is never ended here: it may be an agent at work.
                return failed(
                    SESSION_START_FAILED,
                    strings.t("checkpoint.resume.session.occupied", target=target),
                )
            if not result.ok:
                return failed(
                    SESSION_START_FAILED,
                    strings.t(
                        "checkpoint.resume.session.start-failed", error=result.error
                    ),
                )
            self.started.append(target)
            session_id = adapter.resolve_session_id(row.path, session_id) or session_id
        session = Session(
            work_item=ref,
            harness=harness,
            harness_session_id=session_id,
            cwd=row.path,
            tmux_target=target,
            created_at=existing.created_at if existing is not None else "",
            recent_deliveries=list(existing.recent_deliveries) if existing else [],
            model=model,
            effort=effort,
            harness_args=list(adapter.extra_args),
        )
        report = replace(
            report,
            action=action,
            new_conversation=action == SESSION_NEW,
            tmux_target=target,
        )
        return _Held(ref, row, report, session, adapter=adapter, launch_id=launch_id)

    # -- the lease -----------------------------------------------------------------

    def _write_lease(
        self,
        read: LeaseRead,
        rows: Sequence[ResumedCheckout],
        endpoints: Sequence[Tuple[WorkItemRef, ResumedCheckout]],
    ) -> Optional[Tuple[str, str]]:
        """Set the lease to ``working`` on this instance; ``(reason, detail)``
        when that did not happen. Read, write, read again: a write that was
        lost to another instance means this one does not hold the item, and
        what it started is undone.

        The write goes over exactly the lease this run decided on — its owner,
        its state and its change stamp. When the lease is another by then, the
        write is refused and the run decides again from the lease as it is
        (:func:`decide_resume`): an owner that went back to work needs a
        take-over like any other working owner, and a run that may still
        proceed writes over the newer lease.
        """
        item, name = self.item, self.name
        result: Optional[WriteResult] = None
        try:
            checkouts = tuple(
                _lease_checkout(row.label, ref.number, row.repository, row.branch)
                for ref, row in endpoints
            )
            for _ in range(_LEASE_WRITE_TRIES):
                result = self._write_lease_once(read, checkouts)
                if result is None:
                    return None
                changed = result.read
                if not result.refused or changed is None:
                    break
                failure = self._decide_again(changed, result.reason)
                if failure is not None:
                    return failure
                read = changed
        except Exception as exc:  # noqa: BLE001 — unwritable is a failure
            logger.warning("could not write the lease of %s: %s", item.ref, exc)
            return REASON_LEASE_WRITE, strings.t(
                "checkpoint.failed.lease-write", reason=exc.__class__.__name__
            )
        if result is None:
            return None
        if result.ok:
            self.comment_id = result.comment_id
            self.created = read.absent
            return None
        after = result.read
        if result.lost and after is not None and after.found and after.owner != name:
            # Another instance wrote after this one: it holds the item.
            ownership_local.mark_stood_down(
                self.registry,
                item,
                owner=after.owner,
                lease_state=after.state,
                comment_id=after.comment_id or None,
            )
            return REASON_LEASE_LOST, strings.t(
                "checkpoint.resume.failed.lease-lost", owner=after.owner
            )
        return REASON_LEASE_WRITE, strings.t(
            "checkpoint.failed.lease-write", reason=result.reason
        )

    def _write_lease_once(
        self, read: LeaseRead, checkouts: Tuple[Checkout, ...]
    ) -> Optional[WriteResult]:
        """One write of the lease, decided on ``read``; ``None`` when the
        comment already says what would be written."""
        item, name = self.item, self.name
        store = self.store
        if (
            read.found
            and read.owner == name
            and read.state == STATE_WORKING
            and set(read.checkouts) == set(checkouts)
        ):
            # Nothing to change — unless another instance wrote since the
            # decision. Read again; the write below refuses another lease.
            again = store.read(item, full=True, known_comment_id=self._known())
            if again.found and again.owner == name and again.state == STATE_WORKING:
                self.comment_id = again.comment_id
                return None
        lease = Lease(name, STATE_WORKING, ownership.now(), checkouts)
        if read.absent:
            return store.create(item, lease, known_comment_id=self._known())
        return store.write(
            item,
            lease,
            expect_owner=read.owner,
            expect_state=read.state,
            expect_changed=read.changed,
            known_comment_id=self._known(),
        )

    def _decide_again(self, read: LeaseRead, reason: str) -> Optional[Tuple[str, str]]:
        """Decide on the lease a refused write found; ``(reason, detail)`` when
        the run may not go on, ``None`` when it may. The run's decision becomes
        the new one, so the report says what was done in the end."""
        decision = decide_resume(
            read, this_instance=self.name, take_over=self.take_over
        )
        if decision.action == NEEDS_TAKE_OVER:
            self.decision = decision
            return NEEDS_TAKE_OVER, strings.t(
                "checkpoint.resume.refused.needs-take-over",
                ref=self.item.ref,
                owner=decision.previous_owner,
            )
        if not decision.proceeds:
            return REASON_LEASE_WRITE, strings.t(
                "checkpoint.failed.lease-write", reason=decision.detail or reason
            )
        self.decision = decision
        return None

    # -- after the lease names this instance ---------------------------------------

    def _release(
        self,
        read: LeaseRead,
        record: Optional[Session],
        rows: Sequence[ResumedCheckout],
        held: Sequence[_Held],
    ) -> ResumeReport:
        """Take the item on this machine, let the sessions work, and tell them."""
        from ..control import START
        from . import sessions as core_sessions

        item, name = self.item, self.name
        dispatcher = self.dispatcher
        # This is what ends a saved or stood-down standing here.
        ownership_local.mark_owner(
            self.registry,
            item,
            owner=name,
            lease_state=STATE_WORKING,
            comment_id=self.comment_id or None,
        )
        try:
            if not dispatcher.control_store.start_requested(item):
                # Events for the item are worked here from now on.
                dispatcher.control_store.record(
                    item,
                    START,
                    source="cli",
                    actor=core_sessions._local_actor(),
                    instance=name,
                )
        except Exception as exc:  # noqa: BLE001 — the item is resumed all the same
            logger.warning("could not arm %s on this instance: %s", item.ref, exc)
        own = held[0]
        if record is None and own.session is not None:
            self.registry.register(own.session, force=True)
        else:
            self.registry.resume(item)
            if own.session is not None:
                self.registry.save_endpoint(item, own.session)
        for one in held[1:]:
            if one.session is not None:
                self.registry.save_endpoint(item, one.session)
        self.started = []

        own_path = own.checkout.path
        sessions = [self._tell(one, own_path) for one in held]

        decision = self.decision
        unrecoverable = decision.take_over and decision.previous_owner_working
        fresh = sum(1 for session in sessions if session.new_conversation)
        if decision.take_over:
            eventlog.emit(
                "checkpoint.taken_over",
                level="warning",
                work_item=item.ref,
                instance=name,
                previous_owner=decision.previous_owner,
            )
        eventlog.emit(
            "checkpoint.resumed",
            work_item=item.ref,
            instance=name,
            previous_owner=decision.previous_owner or None,
            take_over=decision.take_over or None,
            sessions=len(sessions),
            new_conversations=fresh,
        )
        untold = [session for session in sessions if not session.ok]
        return self.report(
            OUTCOME_RESUMED,
            REASON_PASTE if untold else "",
            strings.t("checkpoint.resume.failed.paste", count=len(untold))
            if untold
            else "",
            unrecoverable=unrecoverable,
            created_comment=self.created,
            checkouts=tuple(rows),
            sessions=tuple(sessions),
        )

    def _after_start(self, one: _Held, own_path: str, ctx: Any) -> None:
        """What a spawn does once its session is registered: the graph binding,
        the operator's hooks, and — for a new session — the attach comment.

        The graph is told only when the item already walks it: the binding of
        a ``session: inherit`` gate is then re-recorded in the state file the
        branch carries. An item that has not entered the graph is not entered
        here, so a resumed checkout gains no file.
        """
        dispatcher = self.dispatcher
        session = one.session
        if session is None:
            return
        fresh = one.report.new_conversation
        walking = ctx is not None and getattr(ctx, "status", "") != "pending"
        try:
            if walking and one.ref.ref == self.item.ref:
                dispatcher.graphlink.on_spawn(
                    self.item,
                    own_path,
                    session_id=session.harness_session_id,
                    runner="tmux",
                )
            elif walking:
                dispatcher.graphlink.on_pr_spawn(
                    self.item,
                    one.ref,
                    own_path,
                    session_id=session.harness_session_id,
                    runner="tmux",
                )
            launched = dispatcher._after_launch(self.item, session, respawn=not fresh)
            if fresh and launched.announce:
                dispatcher.announcer.announce(session)
        except Exception as exc:  # noqa: BLE001 — never the resume's failure
            logger.warning(
                "a step after starting the session of %s failed: %s", one.ref.ref, exc
            )

    def _context(self, one: _Held, own_path: str) -> Any:
        graphlink = self.dispatcher.graphlink
        try:
            if one.ref.ref == self.item.ref:
                return graphlink.context(self.item, own_path)
            return graphlink.pr_context(self.item, one.ref, own_path)
        except Exception as exc:  # noqa: BLE001 — a position that cannot be read is none
            logger.debug(
                "could not read the graph position of %s: %s", one.ref.ref, exc
            )
            return None

    def _start_prompt(self, one: _Held, ctx: Any) -> str:
        """The prompt a session of ``one.ref`` normally starts on: the work
        item's start prompt, or a pull request's event prompt."""
        from ..graphlink import _pr_repo, render_graph_context, spec_id_for
        from ..webhook.router import RoutedEvent

        dispatcher = self.dispatcher
        item, ref = self.item, one.ref
        is_item = ref.ref == item.ref
        try:
            repository = origin_repository(ref if not is_item else item, self.config)
        except ValueError:
            repository = ""
        payload: Dict[str, Any] = {
            "action": "control-start",
            "repository": {"full_name": repository},
        }
        payload["issue" if is_item else "pull_request"] = {"number": ref.number}
        routed = RoutedEvent(
            event="issues" if is_item else "pull_request",
            action="control-start",
            delivery_id=f"checkpoint-resume-{uuid.uuid4()}",
            work_items=[ref],
            payload=payload,
            labeled=True,
        )
        context = render_graph_context(
            ctx,
            spec_id_for(item) or item.ref,
            pr_number=None if is_item else ref.number,
            pr_repo="" if is_item else _pr_repo(item, ref, dispatcher.cli_config),
        )
        template = dispatcher._spawn_template if is_item else dispatcher._event_template
        return dispatcher._render_prompt(routed, ref, template, graph_context=context)

    def _paste(self, report: ResumedSession, text: str) -> ResumedSession:
        """Type ``text`` into the session; the report, with the failure if any."""
        try:
            result = self.dispatcher.tmux.deliver_to(
                report.tmux_target, text, timeout=self.session_seconds
            )
            error = "" if result.ok else result.error
        except Exception as exc:  # noqa: BLE001 — named, never raised
            logger.warning("could not paste into %s: %s", report.tmux_target, exc)
            error = exc.__class__.__name__
        if not error:
            return report
        return replace(
            report,
            reason=SESSION_PASTE_FAILED,
            error=strings.t("checkpoint.resume.session.paste-failed", error=error),
        )

    def _bind_conversation(self, one: _Held) -> None:
        """Record the conversation id a harness minted for itself, once its
        first prompt was typed.

        One attempt: a harness that has not written its transcript yet answers
        nothing, the session keeps the identity it was launched with, and the
        dispatcher binds it at the item's next event, as it does for a session
        it started itself. A harness that takes a pre-assigned id answers with
        that id, and nothing changes.
        """
        session, adapter = one.session, one.adapter
        if session is None or adapter is None or not one.launch_id:
            return
        try:
            native = adapter.resolve_session_id(session.cwd, one.launch_id)
        except Exception as exc:  # noqa: BLE001 — bound later, by the dispatcher
            logger.debug("could not resolve the conversation of %s: %s", one.ref, exc)
            return
        if not native or native == session.harness_session_id:
            return
        session.harness_session_id = native
        self.registry.save_endpoint(self.item, session)
        eventlog.emit(
            "session.identity_bound",
            work_item=session.work_item.ref,
            harness=session.harness,
            harness_session_id=native,
        )

    def _tell(
        self, one: _Held, own_path: str, start_prompt: bool = True
    ) -> ResumedSession:
        """Paste into one session, in the order a spawn has: the start prompt
        when its conversation is new, then what follows a launch, then the
        resumed message."""
        report = one.report
        ctx = self._context(one, own_path)
        if report.new_conversation and start_prompt:
            prompt = self._start_prompt(one, ctx)
            if one.adapter is not None and one.launch_id:
                # The harness was started with nothing: this is its first
                # prompt, and what a self-naming harness is found again by.
                prompt = one.adapter.first_prompt(prompt, one.launch_id)
            report = self._paste(report, prompt)
            if not report.ok:
                return report
            self._bind_conversation(one)
        self._after_start(one, own_path, ctx)
        # A node the graph runtime resolved is a node id of the item's graph;
        # the raw text of the state file never gets this far.
        ctx = self._context(one, own_path) or ctx
        node = str(getattr(ctx, "current_node", "") or "") if ctx is not None else ""
        if getattr(ctx, "status", "") == "pending":
            node = ""
        return self._paste(
            report,
            render_resumed_message(
                instance=self.name,
                node=node,
                new_conversation=report.new_conversation,
                commits=[one.checkout.head] if one.checkout.head_is_checkpoint else [],
            ),
        )

    # -- no comment and nothing here: a first start ----------------------------------

    def _first_start(self) -> ResumeReport:
        """Start the item as ``sessions start`` does, from the ticket, and create
        the ownership comment. There is no saved work to restore.

        A run that does not end with the comment naming this instance leaves
        nothing behind: the session it started is closed, the item is not armed
        by it, and this instance's standing for the item is what it was.
        """
        item = self.item
        if self.dispatcher.config.spawn_on_unmatched == "never":
            return self.report(
                OUTCOME_FAILED,
                REASON_START,
                strings.t("core.sessions.start.spawn-never"),
            )
        before = ownership_local.load(self.registry, item)
        had_session = self.registry.find_by_work_item(item) is not None
        was_armed = self._armed()
        report: Optional[ResumeReport] = None
        try:
            report = self._start_from_ticket(before)
            return report
        finally:
            # Also on an error or an interrupt: `report` is then still None.
            if report is None or report.outcome != OUTCOME_RESUMED:
                self._undo_first_start(before, had_session, was_armed)

    def _armed(self) -> bool:
        try:
            return bool(self.dispatcher.control_store.start_requested(self.item))
        except Exception as exc:  # noqa: BLE001 — unknown is "not armed by us"
            logger.debug("could not read the control record: %s", exc)
            return True

    def _undo_first_start(
        self, before: OwnershipRecord, had_session: bool, was_armed: bool
    ) -> None:
        """Take back what a first start that failed did. Each step is tried by
        itself: one that cannot be undone does not keep the others."""
        item = self.item
        dispatcher = self.dispatcher
        steps: List[Callable[[], Any]] = []
        session = None if had_session else self.registry.find_by_work_item(item)
        if session is not None:
            target = session.tmux_target
            if target:
                steps.append(
                    lambda: dispatcher.tmux.kill_target(
                        target, timeout=self.session_seconds
                    )
                )
            steps.append(lambda: self.registry.close(item))
        if not was_armed:
            steps.append(lambda: dispatcher.control_store.clear(item))
        if before.known:
            steps.append(lambda: ownership_local.save(self.registry, item, before))
        else:
            steps.append(lambda: ownership_local.clear(self.registry, item))
        for step in steps:
            try:
                step()
            except Exception as exc:  # noqa: BLE001 — the failure is reported anyway
                logger.warning("could not undo the start of %s: %s", item.ref, exc)

    def _start_from_ticket(self, before: OwnershipRecord) -> ResumeReport:
        from ..control import START
        from ..webhook.dispatcher import SETTLED_START_GATE
        from ..webhook.router import RoutedEvent
        from . import sessions as core_sessions

        item, name = self.item, self.name
        dispatcher = self.dispatcher
        if before.standing in (ownership_local.SAVED, ownership_local.STOOD_DOWN):
            # The comment that standing was about is gone, so nobody holds the
            # item; the guard would refuse the start on the old standing. The
            # caller puts the old standing back unless the start succeeds.
            ownership_local.mark_owner(self.registry, item, owner=name)
        try:
            origin = origin_repository(item, self.config)
        except ValueError:
            origin = ""
        dispatcher.control_store.record(
            item,
            START,
            source="cli",
            actor=core_sessions._local_actor(),
            instance=name,
        )
        routed = RoutedEvent(
            event="issues",
            action="control-start",
            delivery_id=f"checkpoint-resume-{uuid.uuid4()}",
            work_items=[item],
            payload={
                "action": "control-start",
                "repository": {"full_name": origin},
                "issue": {"number": item.number},
            },
            labeled=True,
        )
        try:
            dispatcher.handle(routed)
        finally:
            # Drains the item's queue, so the start has run before the registry
            # is read back.
            dispatcher.stop(timeout=dispatcher.config.dispatch_timeout_seconds)
        session = self.registry.find_by_work_item(item)
        waiting = (
            session is None
            and dispatcher.delivery_outcome(routed.delivery_id) == SETTLED_START_GATE
        )
        if session is None and not waiting:
            return self.report(
                OUTCOME_FAILED,
                REASON_START,
                strings.t("core.sessions.start.failed", ref=item.ref),
            )
        failure = self._claim_after_start()
        if failure:
            return self.report(OUTCOME_FAILED, REASON_LEASE_WRITE, failure)
        sessions: Tuple[ResumedSession, ...] = ()
        rows: Tuple[ResumedCheckout, ...] = ()
        if session is not None:
            row = self._local_checkout(
                ResumedCheckout(LABEL_WORK_ITEM, path=session.cwd), session.cwd
            )
            # Named for the report only: a first start may sit on a detached
            # head until the session makes its branch.
            row = replace(row, reason="", error="")
            report = ResumedSession(
                item.ref,
                LABEL_WORK_ITEM,
                checkout=session.cwd,
                action=SESSION_NEW,
                new_conversation=True,
                tmux_target=session.tmux_target,
            )
            # Its start prompt was its boot prompt; only the message is left.
            sessions = (
                self._tell(_Held(item, row, report), session.cwd, start_prompt=False),
            )
            rows = (row,)
        eventlog.emit(
            "checkpoint.resumed",
            work_item=item.ref,
            instance=name,
            sessions=len(sessions),
            new_conversations=len(sessions),
            no_saved_work=True,
        )
        untold = [one for one in sessions if not one.ok]
        detail = (
            strings.t("core.sessions.start.waiting-gate", ref=item.ref)
            if waiting
            else ""
        )
        return self.report(
            OUTCOME_RESUMED,
            REASON_PASTE if untold else "",
            strings.t("checkpoint.resume.failed.paste", count=len(untold))
            if untold
            else detail,
            created_comment=True,
            no_saved_work=True,
            checkouts=rows,
            sessions=sessions,
        )

    def _claim_after_start(self) -> str:
        """Make sure the ownership comment names this instance after a first
        start; the failure as a sentence, or ``""``. The start's own guard
        creates the comment when a session came up; an item parked at its first
        gate has no session, so it is created here."""
        item, name = self.item, self.name
        store = self.store
        after = store.read(item, full=True, known_comment_id=self._known())
        if after.absent:
            result = store.create(
                item,
                Lease(name, STATE_WORKING, ownership.now(), ()),
                known_comment_id=self._known(),
            )
            if not result.ok:
                return strings.t("checkpoint.failed.lease-write", reason=result.reason)
            after = result.read or after
        if after.unreadable:
            return strings.t("checkpoint.refused.unreadable", reason=after.reason)
        if after.owner != name:
            return strings.t("checkpoint.resume.failed.lease-lost", owner=after.owner)
        ownership_local.mark_owner(
            self.registry,
            item,
            owner=name,
            lease_state=after.state,
            comment_id=after.comment_id or None,
        )
        return ""


def resume(
    ref: Ref,
    *,
    config: Optional[Mapping[str, Any]] = None,
    take_over: bool = False,
    store: Optional[LeaseStore] = None,
    registry: Optional[SessionRegistry] = None,
    dispatcher: Optional[Any] = None,
    runner: Optional[Any] = None,
    workspace: Optional[Any] = None,
    github: Optional[Any] = None,
    pull_requests: Optional[PullLookup] = None,
    instance: Optional[str] = None,
    lock_seconds: float = DEFAULT_LOCK_SECONDS,
    git_seconds: float = checkpoint_git.NETWORK_TIMEOUT,
    session_seconds: float = DEFAULT_SESSION_SECONDS,
) -> ResumeReport:
    """Bring a work item back to work on this instance.

    It refuses an item outside this instance's scope first, with or without
    ``take_over``. Then, holding the item's lock — a run that cannot take it in
    ``lock_seconds`` refuses, because another checkpoint command is running for
    the item — it reads the lease in full and acts on :func:`decide_resume`:
    prepares the work item's checkout at the remote head of the branch the
    lease names, reads the pushed ``work-item-state.json`` from it (a file that
    is not a state document fails the run), prepares a checkout for each open
    pull request that has a session of its own and that this instance may act
    on (``_Resume._linked_pull_requests`` states the rule; one whose branch
    lives in a fork is reported and gets none), and brings every session up in
    a held state — a running one stays paused, a harness this run starts gets
    no prompt. Only then is the lease written ``working`` for this instance; when
    that write is refused or lost, or any step before it failed, the sessions
    this run started are ended, the others stay paused, and the lease is as it
    was. After the write the local standing becomes ``owner``,
    the sessions are un-paused, and each is sent the resumed message — after
    the normal start prompt when its conversation is new.

    Collaborators, each with a production default built from ``config``:
    ``store`` (the lease), ``registry`` (the session records), ``dispatcher``
    (the daemon's dispatcher: adapters, launch rules, graph coupling),
    ``runner`` and ``workspace`` (set on that dispatcher when given), and
    ``github`` or ``pull_requests`` (a pull request's state and head branch).
    A malformed ``ref`` raises :class:`ValueError`.
    """
    item = _item(ref)
    name = this_instance(config) if instance is None else instance
    registry = registry or registry_for(config)
    run = _Resume(
        item,
        name,
        config=config,
        take_over=take_over,
        store=store,
        registry=registry,
        dispatcher=dispatcher,
        pulls=pull_requests
        or _provider_pulls(github, config, lease_module.DEFAULT_TIMEOUT),
        lock_seconds=lock_seconds,
        git_seconds=git_seconds,
        session_seconds=session_seconds,
    )
    if runner is not None or workspace is not None:
        if runner is not None:
            run.dispatcher.tmux = runner
        if workspace is not None:
            run.dispatcher.workspace = workspace
    try:
        return run.run()
    finally:
        run.close()


def _resume_checkout_line(checkout: Mapping[str, Any]) -> str:
    if checkout.get("skipped"):
        return strings.t(
            "checkpoint.resume.checkout-skipped",
            label=checkout["label"],
            repository=checkout["repository"] or "-",
            note=checkout.get("note") or "",
        )
    if not checkout["ok"]:
        return strings.t(
            "checkpoint.resume.checkout-failed",
            label=checkout["label"],
            path=checkout["path"] or "-",
            repository=checkout["repository"] or "-",
            branch=checkout["branch"] or "-",
            error=checkout["error"],
        )
    return strings.t(
        "checkpoint.resume.checkout",
        label=checkout["label"],
        path=checkout["path"],
        repository=checkout["repository"] or "-",
        branch=checkout["branch"] or "-",
        head=checkout["head"] or "-",
    )


def _resume_session_line(session: Mapping[str, Any]) -> str:
    if not session["action"]:
        return strings.t(
            "checkpoint.resume.session-failed",
            label=session["label"],
            ref=session["ref"],
            error=session["error"],
        )
    line = strings.t(
        "checkpoint.resume.session",
        label=session["label"],
        ref=session["ref"],
        checkout=session["checkout"] or "-",
        conversation=_yes_no(session["newConversation"]),
        checkpoint=_yes_no(session["headIsCheckpoint"]),
    )
    if session["ok"]:
        return line
    return strings.t(
        "checkpoint.resume.session-untold", line=line, error=session["error"]
    )


def render_resume(report: Union[ResumeReport, Mapping[str, Any]]) -> str:
    """``report`` as the block ``checkpoint resume`` prints for one item: one
    row per checkout that failed, one row per session, then the result line.
    Takes the report or its :meth:`ResumeReport.to_dict` document."""
    doc = _document(report)
    ref = doc["workItem"]
    lines = [strings.t("checkpoint.resume.title", ref=ref, instance=doc["instance"])]
    lines += [_resume_checkout_line(one) for one in doc.get("checkouts") or ()]
    lines += [_resume_session_line(one) for one in doc.get("sessions") or ()]
    if doc.get("noSavedWork"):
        lines.append(strings.t("checkpoint.resume.no-saved-work"))
    if doc.get("createdComment"):
        lines.append(strings.t("checkpoint.resume.created-comment"))
    if doc.get("unrecoverable"):
        lines.append(
            strings.t("checkpoint.resume.unrecoverable", owner=doc["previousOwner"])
        )
    if doc["outcome"] == OUTCOME_ALREADY:
        lines.append(doc["detail"])
    elif doc["outcome"] == OUTCOME_REFUSED:
        lines.append(
            strings.t("checkpoint.resume.result.refused", ref=ref, detail=doc["detail"])
        )
    elif doc["outcome"] == OUTCOME_FAILED:
        lines.append(
            strings.t("checkpoint.resume.result.failed", ref=ref, detail=doc["detail"])
        )
    elif doc["ok"]:
        if doc["detail"]:
            lines.append(doc["detail"])
        lines.append(strings.t("checkpoint.resume.result.resumed", ref=ref))
    else:
        lines.append(
            strings.t(
                "checkpoint.resume.result.resumed-untold",
                ref=ref,
                detail=doc["detail"],
            )
        )
    return "\n".join(lines)


# -- the items --all selects -----------------------------------------------------------


def select_for_save(
    *,
    config: Optional[Mapping[str, Any]] = None,
    registry: Optional[SessionRegistry] = None,
) -> List[str]:
    """The work items ``save --all`` acts on: every one this instance owns and
    has a session for, by ref, sorted.

    Ownership is this machine's own record, so the selection reads no ticket;
    ``save`` reads the lease of each item it is then given. An item this
    instance stood down from is another instance's and is left out.
    """
    registry = registry or registry_for(config)
    return sorted(
        session.work_item.ref
        for session in registry.list_sessions()
        if session.is_live
        and ownership_local.standing(registry, session.work_item)
        != ownership_local.STOOD_DOWN
    )


def select_for_resume(
    *,
    config: Optional[Mapping[str, Any]] = None,
    registry: Optional[SessionRegistry] = None,
    runner: Optional[SessionProbe] = None,
) -> List[str]:
    """The work items ``resume --all`` acts on: every one this instance holds a
    local session record for that is saved by this instance, or has no running
    session, by ref, sorted.

    An item this instance stood down from is never selected, whether or not its
    sessions run: another instance holds it. After a reboot no session runs, and
    selecting those items would make every ``resume --all`` fail on them, and
    make ``resume --all --take-over`` take each one back. Such an item is
    resumed by its ref.
    """
    registry = registry or registry_for(config)
    probe: SessionProbe = runner or TmuxRunner()
    selected = []
    for session in registry.list_sessions():
        if not session.is_live:
            continue
        standing = ownership_local.standing(registry, session.work_item)
        if standing == ownership_local.STOOD_DOWN:
            continue
        saved = standing == ownership_local.SAVED
        running = any(
            _probe(probe, endpoint.tmux_target) == SESSION_LIVE
            for endpoint in _endpoints(session)
        )
        if saved or not running:
            selected.append(session.work_item.ref)
    return sorted(selected)


# -- one entry per verb, for every surface ----------------------------------------------
#
# The CLI, the HTTP routes, the MCP tools and the SDK all call these three:
# the rules for the arguments, the selection under ``all`` and the
# shape of the answer are written once, so no surface can differ from another.

#: How long a caller of the service waits for a ``checkpoint`` operation before
#: it gives up, on top of the turn wait: the pushes, the clones and the session
#: starts of every selected item. A bound on the caller only; the service goes on.
SERVICE_SECONDS = 900.0

#: The verb raised for this item: it has no report, only the error.
OUTCOME_ERROR = "error"


def _selected(work_item: str, all_items: bool) -> str:
    """The canonical ref of the one named item, or ``""`` for ``all``.

    One ref or ``all``, never both and never neither; a ref that does
    not parse is refused too. Each is a :class:`ValueError` raised before
    anything is read or changed.
    """
    if work_item and all_items:
        raise ValueError(strings.t("checkpoint.request.both"))
    if not work_item and not all_items:
        raise ValueError(strings.t("checkpoint.request.neither"))
    return _item(work_item).ref if work_item else ""


def _unexpected(exc: Exception) -> str:
    """The ``detail`` of an item whose verb raised: the kind of error, in the
    catalogue's sentence. The exception's text may hold a path or a value of
    this machine, and it is not an explanation; it is logged."""
    return strings.t("checkpoint.error.unexpected", error=exc.__class__.__name__)


def _each_item(
    refs: Sequence[str],
    act: Callable[[str], Any],
    failed: Callable[[str, Exception], Any],
) -> Dict[str, Any]:
    """``act`` on every ref. One item's failure does not stop the rest,
    and ``ok`` is true only when every item succeeded."""
    items: List[Dict[str, Any]] = []
    for one in refs:
        try:
            report = act(one)
        except Exception as exc:  # noqa: BLE001 — this item failed; go on
            # The traceback is the log's; the report names the kind of error.
            logger.warning("checkpoint: %s failed: %s", one, exc, exc_info=True)
            report = failed(one, exc)
        items.append(report.to_dict())
    return {"items": items, "ok": all(item["ok"] for item in items)}


def save_items(
    work_item: str = "",
    *,
    all_items: bool = False,
    wait_seconds: Optional[float] = None,
    config: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """``checkpoint save`` for one item or for ``all``: ``{items, ok}``, one
    :meth:`SaveReport.to_dict` document per selected item.

    ``wait_seconds`` bounds the wait for a running turn; ``None`` is the
    default of :data:`DEFAULT_WAIT_SECONDS`, and :data:`MAX_WAIT_SECONDS` is
    the most it may be. A bad argument raises
    :class:`ValueError`. An item whose save raised is reported with the
    outcome :data:`OUTCOME_ERROR`; its ``detail`` names the kind of error, and
    the error's own text goes to the log.
    """
    ref = _selected(work_item, all_items)
    # Judged here as well as in ``save``: before the selection, so that a bad
    # wait is refused when nothing is selected too, and before any item is saved.
    wait = checked_wait(DEFAULT_WAIT_SECONDS if wait_seconds is None else wait_seconds)
    name = this_instance(config)
    return _each_item(
        [ref] if ref else select_for_save(config=config),
        lambda one: save(one, config=config, wait_seconds=wait),
        lambda one, exc: SaveReport(
            one, name, OUTCOME_ERROR, reason=OUTCOME_ERROR, detail=_unexpected(exc)
        ),
    )


def resume_items(
    work_item: str = "",
    *,
    all_items: bool = False,
    take_over: bool = False,
    config: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """``checkpoint resume`` for one item or for ``all``: ``{items, ok}``, one
    :meth:`ResumeReport.to_dict` document per selected item. Arguments and
    errors as :func:`save_items`."""
    ref = _selected(work_item, all_items)
    name = this_instance(config)
    return _each_item(
        [ref] if ref else select_for_resume(config=config),
        lambda one: resume(one, config=config, take_over=bool(take_over)),
        lambda one, exc: ResumeReport(
            one, name, OUTCOME_ERROR, reason=OUTCOME_ERROR, detail=_unexpected(exc)
        ),
    )


def show_item(
    work_item: str, *, config: Optional[Mapping[str, Any]] = None
) -> Dict[str, Any]:
    """``checkpoint show`` for one item: the :meth:`ShowReport.to_dict`
    document. Changes nothing. A missing or malformed ref raises
    :class:`ValueError`."""
    if not work_item:
        raise ValueError(strings.t("checkpoint.request.no-ref"))
    return show(_item(work_item).ref, config=config).to_dict()
