"""Core capability: the ``checkpoint`` verbs (issue-566, design § save, resume, show).

A work item moves between instances through two shared things: its ticket, where
one comment names the owning instance (:mod:`the_loop.core.lease`), and its git
remote, where the work is (:mod:`the_loop.checkpoint_git`). This module is what
the verbs do with them. Each surface — the CLI command, the HTTP route, the MCP
tool — calls the one entry of its verb here.

What is here:

* :func:`decide_resume` — the decision ``resume`` acts on and ``show`` reports.
  Pure: a lease read in, a :class:`ResumeDecision` out.
* :func:`show` — the lease, this instance's standing, sessions and checkouts,
  and that decision. It changes nothing (R8.4): it reads the ticket in full,
  reads the local record and asks git and tmux questions. It never records that
  it looked, so the local state file keeps its bytes.
* :func:`this_instance`, :func:`registry_for` and :func:`local_checkouts` — the
  three facts every verb starts from.

Text read from the ticket is reported as data. An owner, a state and a time are
grammar-checked by :mod:`the_loop.ownership`; a repository and a branch are kept
as the comment holds them and are **not** validated here, because ``show`` only
prints them. A verb that hands one to git validates it first
(:func:`the_loop.checkpoint_git.validate_ref_name`).
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import (
    Any,
    Dict,
    List,
    Mapping,
    NamedTuple,
    Optional,
    Protocol,
    Tuple,
    Union,
)

from .. import checkpoint_git, ownership_local, strings
from ..instance import NAME_RE
from ..ownership import LABEL_WORK_ITEM, STATE_WORKING, Checkout
from ..ownership_local import OwnershipRecord
from ..runner import SESSION_LIVE, SESSION_UNKNOWN, TmuxRunner
from ..sessions.registry import Session, SessionRegistry, WorkItemRef
from . import lease as lease_module
from .instance import instance_config
from .lease import UNREADABLE as LEASE_UNREADABLE
from .lease import LeaseRead, LeaseStore

logger = logging.getLogger("the-loop.checkpoint")

__all__ = [
    "CHECKOUT_MISSING",
    "CHECKOUT_UNREADABLE",
    "CheckoutReport",
    "LocalCheckout",
    "NEEDS_TAKE_OVER",
    "PROCEED",
    "PROCESS_NONE",
    "REFUSE",
    "ResumeDecision",
    "SessionProbe",
    "SessionReport",
    "ShowReport",
    "UNREADABLE",
    "decide_resume",
    "local_checkouts",
    "registry_for",
    "render_show",
    "show",
    "this_instance",
]

Ref = Union[str, WorkItemRef]

# -- the resume decision -----------------------------------------------------------

#: ``resume`` goes ahead.
PROCEED = "proceed"
#: ``resume`` cannot run here at all: this instance has no name to put in the comment.
REFUSE = "refuse"
#: Another instance is working the item; ``resume`` refuses without ``--take-over``.
NEEDS_TAKE_OVER = "needs-take-over"
#: Ownership could not be read, so nothing may act (R4.9).
UNREADABLE = "unreadable"


@dataclass(frozen=True)
class ResumeDecision:
    """What ``resume`` does on this instance, given one read of the lease.

    ``action`` is the machine value. The other fields say what kind of
    ``proceed`` it is, and name the instance the lease held before.
    """

    action: str
    #: The run takes the item from an instance that never saved it (R7.1).
    take_over: bool = False
    #: The lease already names this instance.
    already_owner: bool = False
    #: The item has no ownership comment; a run that proceeds creates one (R6.4).
    creates_comment: bool = False
    #: The other instance the lease names; empty when it names this one or none.
    previous_owner: str = ""
    #: That instance was ``working``: what it never pushed cannot be recovered,
    #: and a caller that proceeds says so (R7.2).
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
    """The decision table of ``resume`` (R6.1–R6.4, R7.1, R4.9).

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


_ORIGIN_PATH = re.compile(r"[:/]([^/:\s]+/[^/:\s]+?)(?:\.git)?/?$")
_GIT_POINTERS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")
_ORIGIN_TIMEOUT = 10.0


def _origin_repository(path: str) -> str:
    """``<owner>/<repo>`` from the checkout's ``origin`` URL, or ``""``.

    Only for an item whose ref names no repository (a Jira ticket). Reads git's
    configuration and nothing else.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", path, "config", "--get", "remote.origin.url"],
            capture_output=True,
            text=True,
            timeout=_ORIGIN_TIMEOUT,
            stdin=subprocess.DEVNULL,
            env={k: v for k, v in os.environ.items() if k not in _GIT_POINTERS},
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    match = _ORIGIN_PATH.search(proc.stdout.strip()) if proc.returncode == 0 else None
    if match is None:
        return ""
    try:
        return checkpoint_git.validate_repository(match.group(1))
    except checkpoint_git.CheckpointGitError:
        return ""


def _repository(endpoint: Session) -> str:
    item = endpoint.work_item
    if item.repo:
        return f"{item.owner}/{item.repo}"
    return _origin_repository(endpoint.cwd) if endpoint.cwd else ""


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


def _status(path: str) -> Tuple[Optional[checkpoint_git.CheckoutStatus], str]:
    """The checkout's status, or ``None`` and why it has none."""
    if not Path(path).is_dir():
        return None, CHECKOUT_MISSING
    try:
        return checkpoint_git.status(path), ""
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
        status, _ = _status(endpoint.cwd)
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
        """Whether the checkout holds work its remote branch lacks (R8.2): a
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
        """The one document ``show --json``, the route and the tool return (R8.5)."""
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


def _read_lease(
    item: WorkItemRef, config: Optional[Mapping[str, Any]], store: Optional[LeaseStore]
) -> LeaseRead:
    try:
        store = store or lease_module.store_for(item, config)
    except Exception as exc:  # noqa: BLE001 — no store is "could not look"
        logger.debug("no lease store for %s: %s", item.ref, exc)
        return LeaseRead(
            LEASE_UNREADABLE,
            reason=strings.t(
                "core.lease.read-failed",
                ref=item.ref,
                error=str(exc).strip() or exc.__class__.__name__,
            ),
        )
    return store.read(item, full=True)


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

    Changes no file, no comment, no session and no branch (R8.4). The lease is
    read in full, so a second ownership comment is seen and reported. A lease
    that cannot be read is reported as such and the local facts still are.

    ``store``, ``registry`` and ``runner`` default to the ones ``config`` names;
    a test hands in its own. A malformed ``ref`` raises :class:`ValueError`.
    """
    item = _item(ref)
    name = this_instance(config) if instance is None else instance
    read = _read_lease(item, config, store)
    registry = registry or registry_for(config)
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
            status, error = _status(endpoint.cwd)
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


def _lease_lines(read: LeaseRead) -> List[str]:
    if read.unreadable:
        return [strings.t("checkpoint.show.lease.unreadable", reason=read.reason)]
    if not read.found:
        return [strings.t("checkpoint.show.lease.absent")]
    lines = [
        strings.t(
            "checkpoint.show.lease.found",
            owner=read.owner,
            state=read.state,
            changed=read.changed,
        )
    ]
    for checkout in read.checkouts:
        lines.append(
            strings.t(
                "checkpoint.show.lease.checkout",
                label=checkout.label,
                repository=checkout.repository,
                branch=checkout.branch,
            )
        )
    for copy in read.duplicates:
        if copy.lease is None:
            lines.append(
                strings.t(
                    "checkpoint.show.lease.duplicate-unreadable",
                    comment=copy.comment_id,
                    author=copy.author,
                    updated=copy.updated,
                )
            )
            continue
        lines.append(
            strings.t(
                "checkpoint.show.lease.duplicate",
                comment=copy.comment_id,
                author=copy.author,
                updated=copy.updated,
                owner=copy.lease.owner,
                state=copy.lease.state,
            )
        )
    return lines


def _checkout_line(checkout: CheckoutReport) -> str:
    status = checkout.status
    if status is None:
        if checkout.error == CHECKOUT_MISSING:
            return strings.t(
                "checkpoint.show.local.checkout-missing",
                label=checkout.label,
                path=checkout.path,
            )
        return strings.t(
            "checkpoint.show.local.checkout-unreadable",
            label=checkout.label,
            path=checkout.path,
        )
    pushed = (
        strings.t("checkpoint.show.pushed.no")
        if checkout.unpushed
        else strings.t("checkpoint.show.pushed.yes")
    )
    head = (
        strings.t("checkpoint.show.head.checkpoint")
        if status.head_is_checkpoint
        else strings.t("checkpoint.show.head.ordinary")
    )
    if not checkout.branch:
        return strings.t(
            "checkpoint.show.local.checkout-detached",
            label=checkout.label,
            path=checkout.path,
            pushed=pushed,
            head=head,
        )
    return strings.t(
        "checkpoint.show.local.checkout",
        label=checkout.label,
        path=checkout.path,
        branch=checkout.branch,
        pushed=pushed,
        head=head,
    )


def _resume_line(decision: ResumeDecision) -> str:
    if decision.action == UNREADABLE:
        return strings.t("checkpoint.show.resume.unreadable")
    if decision.action == REFUSE:
        return strings.t("checkpoint.show.resume.unnamed")
    if decision.action == NEEDS_TAKE_OVER:
        return strings.t(
            "checkpoint.show.resume.needs-take-over", owner=decision.previous_owner
        )
    if decision.creates_comment:
        return strings.t("checkpoint.show.resume.proceed-create")
    if decision.already_owner:
        return strings.t("checkpoint.show.resume.proceed-owner")
    return strings.t("checkpoint.show.resume.proceed", owner=decision.previous_owner)


def render_show(report: ShowReport) -> str:
    """``report`` as the text ``checkpoint show`` prints: the same facts as
    :meth:`ShowReport.to_dict`, one per line."""
    processes = strings.section("checkpoint.show.process")
    lines = [
        strings.t(
            "checkpoint.show.title",
            ref=report.work_item,
            instance=report.instance or strings.t("checkpoint.show.unnamed"),
        )
    ]
    lines += _lease_lines(report.lease)
    lines.append(
        strings.t("checkpoint.show.local.standing", standing=report.local.standing)
    )
    if not report.sessions:
        lines.append(strings.t("checkpoint.show.local.no-sessions"))
    for session in report.sessions:
        lines.append(
            strings.t(
                "checkpoint.show.local.session",
                label=session.label,
                ref=session.ref,
                status=session.status,
                process=processes.get(session.process, session.process),
            )
        )
    if not report.checkouts:
        lines.append(strings.t("checkpoint.show.local.no-checkouts"))
    lines += [_checkout_line(checkout) for checkout in report.checkouts]
    lines.append(_resume_line(report.resume))
    return "\n".join(lines)
