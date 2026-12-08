"""What this machine believes about who holds a work item (issue-566).

Two things, both per work item and both this machine's alone:

* the **local ownership record** — this instance's *standing* for the item
  (``owner``, ``saved`` or ``stood-down``) and what it last read from the lease
  on the ticket. It is the ``ownership`` section of the item's session record,
  ``<state.root>/local/<slug>.json``, so it survives a daemon restart and never
  travels: the ticket's ownership comment is the truth, and this is one
  machine's belief about it (decision-046). A record without the section — an
  item started before this change — reads as ``unknown``, never as an error.
* the **item lock** — one inter-process lock per work item, shared by the daemon
  and by a CLI process. The daemon holds it from its ownership check until the
  paste, reaction or session start that check allowed is done; ``checkpoint
  save`` and ``resume`` hold it while they change the standing and the sessions.
  An operation admitted before ``save`` therefore finishes before the item is
  marked saved, and none is admitted after.

Nothing here reads or writes the ticket; that is the lease store's and the
guard's work.

Spec: docs/specs/issue-566/design.md § Persisted formats, § The ownership check
and its lifecycle.
"""

from __future__ import annotations

import errno
import logging
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, Mapping, Optional, Tuple, Union

from . import runlock, strings
from .sessions import SessionRegistry, WorkItemRef
from .sessions.registry import OWNERSHIP
from .state import layout_from_config

logger = logging.getLogger("the-loop.ownership")

__all__ = [
    "OWNER",
    "SAVED",
    "SECTION",
    "STANDINGS",
    "STOOD_DOWN",
    "UNKNOWN",
    "ItemLockTimeout",
    "LocalRoot",
    "OwnershipRecord",
    "clear",
    "item_lock",
    "load",
    "local_dir",
    "lock_path",
    "mark_owner",
    "mark_saved",
    "mark_stood_down",
    "record_check",
    "save",
    "standing",
]

#: The section's key in ``<state.root>/local/<slug>.json``.
SECTION = OWNERSHIP

#: This instance holds the item and may act on it.
OWNER = "owner"
#: This instance saved the item with ``checkpoint save`` and is silent for it.
SAVED = "saved"
#: A check found another instance's name in the lease; this one is silent.
STOOD_DOWN = "stood-down"
#: Nothing is recorded: an item started before issue-566, or never seen here.
UNKNOWN = "unknown"

#: The standings that can be written. ``UNKNOWN`` is the absence of a record.
STANDINGS: Tuple[str, ...] = (OWNER, SAVED, STOOD_DOWN)

#: Where the records live: the registry directory (``<state.root>/local/``, or
#: ``routing.registryDir``) as a path, a registry over it, or a loaded CLI
#: config to resolve it from. NOT the state root.
LocalRoot = Union[str, Path, SessionRegistry, Mapping[str, Any]]

#: How long a helper waits for the item's lock around its own read-modify-write.
#: A caller that already holds the lock — the guard, a verb — never waits.
_WRITE_LOCK_TIMEOUT = 10.0

#: How often a waiter asks again. ``flock`` has no timed wait.
_POLL_INTERVAL = 0.05


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_dir(root_or_config: LocalRoot) -> Path:
    """The directory holding this machine's session records.

    A config resolves the way every other reader of the registry resolves it
    (``routing.registryDir``, else the layout's ``local/``), so the daemon and a
    CLI process given the same config name the same file and the same lock.
    """
    if isinstance(root_or_config, SessionRegistry):
        return Path(root_or_config.root)
    if isinstance(root_or_config, Mapping):
        config = dict(root_or_config)
        routing = config.get("routing")
        override = routing.get("registryDir") if isinstance(routing, Mapping) else ""
        return Path(str(override or layout_from_config(config).local_dir))
    return Path(root_or_config)


def _registry(root_or_config: LocalRoot) -> SessionRegistry:
    if isinstance(root_or_config, SessionRegistry):
        return root_or_config
    return SessionRegistry(local_dir(root_or_config))


def _as_ref(ref: Union[str, WorkItemRef]) -> WorkItemRef:
    return ref if isinstance(ref, WorkItemRef) else WorkItemRef.parse(ref)


# -- the record ------------------------------------------------------------------


@dataclass(frozen=True)
class OwnershipRecord:
    """This instance's standing for one work item, and the lease as last read.

    Every field but :attr:`standing` is what the instance *saw*, kept so the next
    check can ask the provider for less and so ``sessions list`` can say ``saved
    <time>`` or ``owned by <instance>`` without a provider call. None of it is
    authority: the guard re-reads the ticket before it acts.
    """

    #: ``owner`` | ``saved`` | ``stood-down``, or ``unknown`` when nothing is recorded.
    standing: str = UNKNOWN
    #: The instance named in the lease when it was last read.
    owner: str = ""
    #: The lease's state when it was last read (``working`` | ``saved``).
    lease_state: str = ""
    #: The ownership comment's id on the provider, so the next check reads it alone.
    comment_id: str = ""
    #: When the lease was last read (UTC, ``YYYY-MM-DDTHH:MM:SSZ``).
    checked_at: str = ""
    #: When :attr:`standing` last changed — the time in ``saved <time>`` (R5.4).
    changed_at: str = ""

    @property
    def known(self) -> bool:
        """Whether anything is recorded for the item on this machine."""
        return self.standing != UNKNOWN

    def to_dict(self) -> Dict[str, str]:
        return {
            "standing": self.standing,
            "owner": self.owner,
            "leaseState": self.lease_state,
            "commentId": self.comment_id,
            "checkedAt": self.checked_at,
            "changedAt": self.changed_at,
        }

    @classmethod
    def from_dict(cls, data: Optional[Mapping[str, Any]]) -> "OwnershipRecord":
        """The record a section holds; ``unknown`` for anything else.

        A hand-edited section with a standing outside the closed set degrades to
        ``unknown`` whole, facts included: a half-believed record is worse than
        none, and ``unknown`` is what makes the guard read the ticket in full.
        """
        if not isinstance(data, Mapping) or data.get("standing") not in STANDINGS:
            return cls()
        return cls(
            standing=str(data["standing"]),
            owner=str(data.get("owner") or ""),
            lease_state=str(data.get("leaseState") or ""),
            comment_id=str(data.get("commentId") or ""),
            checked_at=str(data.get("checkedAt") or ""),
            changed_at=str(data.get("changedAt") or ""),
        )


def load(root_or_config: LocalRoot, ref: Union[str, WorkItemRef]) -> OwnershipRecord:
    """The item's local ownership record. Never raises on what is on disk."""
    return OwnershipRecord.from_dict(_registry(root_or_config).section(ref, SECTION))


def standing(root_or_config: LocalRoot, ref: Union[str, WorkItemRef]) -> str:
    """``owner``, ``saved``, ``stood-down`` or ``unknown`` for the item here."""
    return load(root_or_config, ref).standing


def save(
    root_or_config: LocalRoot, ref: Union[str, WorkItemRef], record: OwnershipRecord
) -> OwnershipRecord:
    """Write ``record`` as the item's section, leaving its sessions untouched.

    Refuses ``unknown``: that is the absence of a record, written with
    :func:`clear`. Taken under the item's lock, because the write replaces a
    whole file a second process may be changing.
    """
    if record.standing not in STANDINGS:
        raise ValueError(
            f"cannot record the standing {record.standing!r}; "
            f"it is one of {', '.join(STANDINGS)}"
        )
    with item_lock(root_or_config, ref, timeout=_WRITE_LOCK_TIMEOUT):
        _registry(root_or_config).write_section(ref, SECTION, record.to_dict())
    return record


def clear(root_or_config: LocalRoot, ref: Union[str, WorkItemRef]) -> bool:
    """Drop the item's record, so it reads ``unknown``. False when it had none."""
    with item_lock(root_or_config, ref, timeout=_WRITE_LOCK_TIMEOUT):
        registry = _registry(root_or_config)
        if registry.section(ref, SECTION) is None:
            return False
        registry.write_section(ref, SECTION, None)
    return True


def _mark(
    root_or_config: LocalRoot,
    ref: Union[str, WorkItemRef],
    new_standing: Optional[str],
    *,
    owner: Optional[str],
    lease_state: Optional[str],
    comment_id: Optional[str],
    now: Optional[str],
) -> OwnershipRecord:
    """One read-modify-write of the record, under the item's lock.

    ``new_standing`` of ``None`` keeps the standing (a check that confirmed it).
    A fact passed as ``None`` is kept as recorded: a caller that only knows the
    standing changed must not erase the comment id the next check needs.
    """
    stamp = now or _utcnow()
    with item_lock(root_or_config, ref, timeout=_WRITE_LOCK_TIMEOUT):
        current = load(root_or_config, ref)
        if new_standing is None and not current.known:
            return current  # nothing to confirm; a check alone claims no standing
        updated = replace(
            current,
            standing=new_standing or current.standing,
            owner=current.owner if owner is None else owner,
            lease_state=current.lease_state if lease_state is None else lease_state,
            comment_id=current.comment_id if comment_id is None else comment_id,
            checked_at=stamp,
            changed_at=(
                current.changed_at
                if new_standing in (None, current.standing)
                else stamp
            ),
        )
        return save(root_or_config, ref, updated)


def mark_owner(
    root_or_config: LocalRoot,
    ref: Union[str, WorkItemRef],
    *,
    owner: Optional[str] = None,
    lease_state: Optional[str] = None,
    comment_id: Optional[str] = None,
    now: Optional[str] = None,
) -> OwnershipRecord:
    """This instance holds the item. ``owner`` is its own name, as in the lease."""
    return _mark(
        root_or_config,
        ref,
        OWNER,
        owner=owner,
        lease_state=lease_state,
        comment_id=comment_id,
        now=now,
    )


def mark_saved(
    root_or_config: LocalRoot,
    ref: Union[str, WorkItemRef],
    *,
    owner: Optional[str] = None,
    lease_state: Optional[str] = None,
    comment_id: Optional[str] = None,
    now: Optional[str] = None,
) -> OwnershipRecord:
    """This instance saved the item and is silent for it until it resumes here."""
    return _mark(
        root_or_config,
        ref,
        SAVED,
        owner=owner,
        lease_state=lease_state,
        comment_id=comment_id,
        now=now,
    )


def mark_stood_down(
    root_or_config: LocalRoot,
    ref: Union[str, WorkItemRef],
    *,
    owner: str,
    lease_state: Optional[str] = None,
    comment_id: Optional[str] = None,
    now: Optional[str] = None,
) -> OwnershipRecord:
    """A check found ``owner`` — another instance — in the lease.

    ``owner`` is required: it is what ``sessions list`` shows as ``owned by
    <instance>`` (R7.6), and a stand-down that cannot say for whom is a bug in
    the caller.
    """
    return _mark(
        root_or_config,
        ref,
        STOOD_DOWN,
        owner=owner,
        lease_state=lease_state,
        comment_id=comment_id,
        now=now,
    )


def record_check(
    root_or_config: LocalRoot,
    ref: Union[str, WorkItemRef],
    *,
    owner: Optional[str] = None,
    lease_state: Optional[str] = None,
    comment_id: Optional[str] = None,
    now: Optional[str] = None,
) -> OwnershipRecord:
    """A check read the lease and the standing holds: note what it read, and when.

    Writes nothing for an item with no record — a check that changes no
    standing does not create one.
    """
    return _mark(
        root_or_config,
        ref,
        None,
        owner=owner,
        lease_state=lease_state,
        comment_id=comment_id,
        now=now,
    )


# -- the lock --------------------------------------------------------------------


class ItemLockTimeout(TimeoutError):
    """The work item's lock was not free within the time allowed.

    Another operation on the same item — in this process or another — still
    holds it. The caller reports that and stops; it never proceeds unlocked.

    It carries what happened as data — :attr:`reason`, :attr:`ref`,
    :attr:`timeout`, :attr:`path` — and ``str()`` renders the sentence from the
    strings catalogue, at the moment it is shown.
    """

    #: The code a caller records or branches on.
    reason = "item-lock-timeout"

    def __init__(self, ref: str, timeout: float, path: Union[str, Path]):
        self.ref = ref
        self.timeout = timeout
        self.path = Path(path)
        super().__init__(self.reason, ref, timeout, str(self.path))

    def __str__(self) -> str:
        return strings.t(
            "ownership.lock.timeout",
            ref=self.ref,
            seconds=f"{self.timeout:g}",
            path=str(self.path),
        )


class _Held:
    """One lock file's state in this process.

    ``flock`` belongs to an open file description, so a second ``open`` of the
    same path in the process that holds the lock would wait on itself. The
    thread lock in front is what makes a nested acquire a count instead: it
    admits one thread at a time, and that thread again.
    """

    def __init__(self) -> None:
        self.thread_lock = threading.RLock()
        self.depth = 0  # only touched by the thread holding ``thread_lock``
        self.fd: Optional[int] = None


_HELD: Dict[str, _Held] = {}
_HELD_GUARD = threading.Lock()


def _held_for(path: Path) -> _Held:
    key = str(path.resolve())
    with _HELD_GUARD:
        held = _HELD.get(key)
        if held is None:
            held = _HELD[key] = _Held()
        return held


def lock_path(root_or_config: LocalRoot, ref: Union[str, WorkItemRef]) -> Path:
    """The item's lock file: ``<slug>.lock`` beside its session record.

    Empty, never removed, never tracked — like the other ``.lock`` siblings in
    ``local/``. Removing it on release would let a waiter lock an unlinked file
    while a third process locked a new one at the same path.
    """
    return local_dir(root_or_config) / f"{_as_ref(ref).slug}.lock"


def _flock_until(fd: int, deadline: float) -> bool:
    """Take the exclusive ``flock`` on ``fd`` by ``deadline``; False when it passes."""
    while True:
        try:
            runlock.fcntl.flock(fd, runlock.fcntl.LOCK_EX | runlock.fcntl.LOCK_NB)
            return True
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN):
                raise
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(_POLL_INTERVAL, remaining))


@contextmanager
def item_lock(
    root_or_config: LocalRoot,
    ref: Union[str, WorkItemRef],
    *,
    timeout: float,
) -> Iterator[None]:
    """Hold the work item's lock on this machine for the body of the ``with``.

    Exclusive across processes (an ``flock`` on :func:`lock_path`) and across
    threads of one process; **re-entrant in one thread**, so a guarded helper may
    be called from a guarded section. Released when the body exits, however it
    exits, and by the OS when the process dies.

    ``timeout`` is in seconds; ``0`` tries once. Raises :class:`ItemLockTimeout`
    when the lock is still held at the end of it.
    """
    item = _as_ref(ref)
    path = lock_path(root_or_config, item)
    held = _held_for(path)
    wait = max(0.0, float(timeout))
    deadline = time.monotonic() + wait
    if not (
        held.thread_lock.acquire(timeout=wait)
        if wait
        else held.thread_lock.acquire(blocking=False)
    ):
        raise ItemLockTimeout(item.ref, timeout, path)
    try:
        if held.depth == 0 and runlock.HAVE_FLOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(path), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
            try:
                if not _flock_until(fd, deadline):
                    raise ItemLockTimeout(item.ref, timeout, path)
            except BaseException:
                os.close(fd)
                raise
            held.fd = fd
        held.depth += 1
    except BaseException:
        held.thread_lock.release()
        raise
    try:
        yield
    finally:
        held.depth -= 1
        if held.depth == 0 and held.fd is not None:
            fd, held.fd = held.fd, None
            try:
                runlock.fcntl.flock(fd, runlock.fcntl.LOCK_UN)
            finally:
                os.close(fd)
        held.thread_lock.release()
