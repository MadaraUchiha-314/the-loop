"""The ownership guard: may this instance act on this work item now?

One decision, asked before every act the daemon makes for a work item — an
event delivered, a reaction, a session started or respawned, a paste that is
not an event. It answers with one of four outcomes:

``ACT``
    The ownership comment names this instance in the state ``working`` (or the
    item has no comment and no session yet, so there is nothing to confirm).
``SAVED_HERE``
    This instance saved the item. Known from the local record alone: refusing
    costs no provider read.
``OWNED_ELSEWHERE``
    The comment names another instance. The first check that finds this
    **stands down**: it records the standing, pauses the item's sessions,
    writes nothing to the ticket and emits ``checkpoint.stood_down``.
    Every later check refuses from the local record, with no provider read.
``UNREADABLE``
    Ownership could not be read. Fail closed: nothing is done, and the
    next check reads again.

**What a check reads.** The known ownership comment plus the comments changed
since this process's last read of the item: two requests, enough to see a
take-over (an edit of the known comment) and a second ownership comment (a
changed comment). A full read is made when asked for, when no comment id is
known, when this process has not read the item before, and — inside the lease
store — when the known comment is gone or the provider cannot list by change
time. The cursor is the provider's clock and is kept in this process only: a
restarted daemon reads every item in full at its start, so nothing is lost by
not trusting a time written by another process.

**What a check may write.** An item this instance holds a live session for and
that has no ownership comment gets one, naming this instance ``working`` (an
item started before the comment existed is migrated the same way). When this instance is
the owner and the checkouts it holds differ from the comment's list, the list is
edited in place. A saved or stood-down instance never writes.

**The lock.** :meth:`OwnershipGuard.acting` holds the item's lock
(:func:`the_loop.ownership_local.item_lock`) from the check until the caller's
act is done, so ``checkpoint save`` cannot mark the item saved in between. A
nested ``acting`` in the same thread reuses the admission and reads nothing.

Three rules keep a long-held lock (``checkpoint save`` holds it for its whole
run) from stalling or fooling anyone:

* The local standing is read **before** the lock is waited for. A saved or
  stood-down item is answered at once, without the lock: only ``checkpoint
  resume`` ends either, and it takes the lock itself.
* A caller whose lock did not come free in time is told ``UNREADABLE``
  (:attr:`Decision.busy`): it was not confirmed, so it does not paste or write.
  That is not an answer about ownership, and it has a reason of its own
  (:data:`REASON_BUSY`): nothing was read. A caller that must not lose what it
  holds — the worker with a person's comment — asks again until the lock is
  free (the dispatcher bounds that wait by the longest a ``checkpoint`` verb
  may hold the lock).
* Only a caller that passes ``decide_only`` — the event intake, which must
  never wait and whose answer only lets an event through to a worker that
  checks again under the lock — gets a decision made without the lock: the
  same reads, and no write of any kind.
* What such a caller then does that pastes or writes asks again, nested, and
  that call takes the lock itself with a real, bounded wait. It reuses the
  outer call's read and is refused only by a real answer (saved, another
  owner) or when the lock stays held for the whole wait.

**A provider that fails.** A caller that asks for it (``retry``, the event
worker) has a failed read tried again, a small bounded number of times, before
the answer is ``UNREADABLE``: one 5xx must not cost a person's comment. Only a
provider *failure* is retried; a damaged comment reads the same every time. A
caller on a thread that must not wait passes ``deadline``, which bounds the
whole read and retries nothing.

**What is remembered of a refusal.** An item this instance holds nothing of
and another instance owns has no local record to refuse from. The refusal is
kept in this process for :data:`REFUSAL_SECONDS`, so a burst of events for it
costs one read, not one each.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple, Union

from .. import checkpoint_git, eventlog, ownership, ownership_local, strings
from ..cli_config import DEFAULT_INSTANCE_NAME
from ..ownership import Checkout, Lease
from ..sessions.refs import origin_repository
from ..sessions.registry import Session, SessionRegistry, WorkItemRef
from .lease import (
    PROVIDER_FAILED,
    TIMED_OUT,
    LeaseProviderError,
    LeaseRead,
    LeaseStore,
    store_for,
)
from .lease import UNREADABLE as READ_UNREADABLE

logger = logging.getLogger("the-loop.ownership-guard")

__all__ = [
    "ACT",
    "DROP_REASONS",
    "LEASE_PROVIDERS",
    "OWNED_ELSEWHERE",
    "REASON_BUSY",
    "REASON_NOT_OWNER",
    "REASON_SAVED",
    "REASON_UNREADABLE",
    "SAVED_HERE",
    "UNREADABLE",
    "Decision",
    "OwnershipGuard",
    "StoreFactory",
    "check_at_start",
    "check_item",
    "guard_for",
    "lease_instance_name",
    "pause_item_sessions",
    "resume_item_sessions",
]

ACT = "act"
SAVED_HERE = "saved-here"
OWNED_ELSEWHERE = "owned-elsewhere"
UNREADABLE = "unreadable"

#: The reason a refused event is recorded with (``dispatch.dropped``).
REASON_SAVED = "item-saved"
REASON_NOT_OWNER = "not-owner"
REASON_UNREADABLE = "ownership-unreadable"
#: The item's lock was held by another operation for the whole wait: ownership
#: was not read at all, so this is not one of the three answers above.
REASON_BUSY = "item-busy"
DROP_REASONS: Dict[str, str] = {
    SAVED_HERE: REASON_SAVED,
    OWNED_ELSEWHERE: REASON_NOT_OWNER,
    UNREADABLE: REASON_UNREADABLE,
}

#: The ticket systems that keep an ownership comment. A work item on any other
#: provider has no lease to read and is not guarded.
LEASE_PROVIDERS = ("github", "jira")

#: How long a daemon thread waits for an item's lock before it gives up on the
#: act. ``checkpoint save`` holds the lock while it waits for running turns.
DEFAULT_LOCK_TIMEOUT = 120.0

#: How long a refusal for an item this instance holds nothing of is remembered.
REFUSAL_SECONDS = 60.0

#: The pauses before each retry of a failed provider read, in seconds, and the
#: time after which no further retry is started. Together they bound what a
#: failing provider adds to one check.
RETRY_PAUSES: Tuple[float, ...] = (1.0, 3.0)
RETRY_BUDGET = 6.0

#: Builds the lease store for one work item's ticket system.
StoreFactory = Callable[[WorkItemRef], LeaseStore]
Ref = Union[str, WorkItemRef]


def lease_instance_name(name: str) -> str:
    """The name an instance takes in the ownership comment.

    Its configured ``instance.name``; an instance with none is ``default``
    (:data:`the_loop.cli_config.DEFAULT_INSTANCE_NAME`), the name an unnamed
    instance already takes on the gateway. One unnamed instance therefore works
    as before. Two unnamed instances would read as one owner, which is why
    ``checkpoint resume`` asks for a name before it moves an item.
    """
    return (name or "").strip() or DEFAULT_INSTANCE_NAME


@dataclass(frozen=True)
class Decision:
    """What one check answered for one work item."""

    outcome: str
    ref: str
    #: This instance, as the lease names it.
    instance: str = ""
    #: The instance the lease names, when that is known.
    owner: str = ""
    #: Why, for the log. Never posted anywhere.
    detail: str = ""
    #: The lease as read by this check; ``None`` when it was decided without one.
    read: Optional[LeaseRead] = field(default=None, compare=False, repr=False)
    #: Whether the item's lock was held. Without it nothing was written.
    locked: bool = True
    #: ``UNREADABLE`` because the item's lock was not free in time: another
    #: operation on the item is running, and ownership was not read at all.
    busy: bool = False

    @property
    def act(self) -> bool:
        return self.outcome == ACT

    @property
    def reason(self) -> str:
        """The dropped-event reason; ``""`` when the instance may act. A lock
        that was not free in time is :data:`REASON_BUSY`, never "unreadable"."""
        if self.busy:
            return REASON_BUSY
        return DROP_REASONS.get(self.outcome, "")


def pause_item_sessions(registry: SessionRegistry, ref: Ref) -> bool:
    """Pause every live session of the item; False when none was running.

    A work item's record carries the status its pull requests' sessions are
    delivered under, so pausing the record holds all of them. The caller holds
    the item's lock.
    """
    return registry.pause(ref) is not None


def resume_item_sessions(registry: SessionRegistry, ref: Ref) -> bool:
    """Un-pause the item's sessions; False when none was paused."""
    return registry.resume(ref) is not None


# -- what this process remembers of each item ------------------------------------------


@dataclass
class _Memo:
    #: The provider's clock at this process's last read: the next read's ``since``.
    cursor: str = ""
    #: Whether that read found an ownership comment, and the checkouts it listed.
    has_comment: bool = False
    checkouts: Tuple[Checkout, ...] = ()
    #: The last ``ACT`` made on a provider read, when (``time.monotonic``), and
    #: the event it was made for (its delivery id). Reused only by a check for
    #: that same event; one made for no event (``""``) is never reused.
    admitted: Optional[Decision] = None
    admitted_at: float = 0.0
    admitted_for: str = ""
    #: The last refusal of an item this instance holds nothing of, and when.
    refused: Optional[Decision] = None
    refused_at: float = 0.0


_MEMOS: Dict[Tuple[str, str], _Memo] = {}
_NO_CONFIG: Mapping[str, Any] = {}
_MEMOS_LOCK = threading.Lock()
#: Per thread: the items it holds the lock of on an ``ACT``, by memo key.
_HELD = threading.local()


def _as_ref(ref: Ref) -> WorkItemRef:
    return ref if isinstance(ref, WorkItemRef) else WorkItemRef.parse(str(ref))


def _default_branch_of(path: str) -> Optional[str]:
    """The branch checked out at ``path``; ``None`` when that cannot be told."""
    if not path or not Path(path).is_dir():
        return None
    try:
        return checkpoint_git.status(path).branch
    except (checkpoint_git.CheckpointGitError, OSError, ValueError) as exc:
        logger.debug("could not read the branch of %s: %s", path, exc)
        return None


class OwnershipGuard:
    """The check, for every work item of one instance on this machine.

    ``registry`` is the instance's session registry (the local ownership records
    and the item locks live beside it). ``instance`` is its configured name, or
    a callable that returns it as it is now. ``stores`` builds the lease store
    of a work item; the default is :func:`the_loop.core.lease.store_for` over
    ``config``, the CLI config document or a callable that returns it.
    """

    def __init__(
        self,
        registry: SessionRegistry,
        *,
        instance: Union[str, Callable[[], str]] = "",
        stores: Union[StoreFactory, LeaseStore, None] = None,
        config: Union[Mapping[str, Any], Callable[[], Mapping[str, Any]], None] = None,
        branch_of: Optional[Callable[[str], Optional[str]]] = None,
        lock_timeout: float = DEFAULT_LOCK_TIMEOUT,
        retry_pauses: Optional[Tuple[float, ...]] = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.registry = registry
        self._instance = instance
        self._config = config
        if isinstance(stores, LeaseStore):
            fixed = stores
            self._stores: Optional[StoreFactory] = lambda _ref: fixed
        else:
            self._stores = stores
        self._branch_of = branch_of or _default_branch_of
        self.lock_timeout = lock_timeout
        # Read when the guard is built, so a test suite shortens one name.
        self.retry_pauses = tuple(
            RETRY_PAUSES if retry_pauses is None else retry_pauses
        )
        self._sleep = sleep
        # One default store per ticket system and config document: a provider
        # remembers the-loop's own login, which is a request to look up.
        self._default_stores: Dict[str, LeaseStore] = {}
        self._default_config_id: Optional[int] = None

    # -- who and where -------------------------------------------------------------

    @property
    def instance(self) -> str:
        """This instance, as the ownership comment names it."""
        name = self._instance() if callable(self._instance) else self._instance
        return lease_instance_name(str(name or ""))

    def config(self) -> Mapping[str, Any]:
        value = self._config() if callable(self._config) else self._config
        # The document itself, never a copy: the default stores are kept for as
        # long as it is the same object.
        return _NO_CONFIG if value is None else value

    def store(self, ref: Ref) -> LeaseStore:
        """The lease store of ``ref``'s ticket system. May raise."""
        item = _as_ref(ref)
        if self._stores is not None:
            return self._stores(item)
        config = self.config()
        if self._default_config_id != id(config):
            self._default_stores.clear()
            self._default_config_id = id(config)
        found = self._default_stores.get(item.provider)
        if found is None:
            # Looked up through the module, so a test suite replaces one name.
            found = self._default_stores[item.provider] = store_for(item, config)
        return found

    def _key(self, item: WorkItemRef) -> Tuple[str, str]:
        return (str(Path(self.registry.root).resolve()), item.ref)

    def _memo(self, item: WorkItemRef) -> _Memo:
        key = self._key(item)
        with _MEMOS_LOCK:
            memo = _MEMOS.get(key)
            if memo is None:
                memo = _MEMOS[key] = _Memo()
            return memo

    def tracks(self, ref: Ref) -> bool:
        """Whether this instance has anything of the item to stand down from: a
        live session record, or a recorded standing."""
        item = _as_ref(ref)
        return (
            self.registry.find_by_work_item(item) is not None
            or ownership_local.load(self.registry, item).known
        )

    # -- the check -----------------------------------------------------------------

    def standing_refusal(self, ref: Ref, *, full: bool = False) -> Optional[Decision]:
        """The refusal the local record alone gives, or ``None`` when it gives
        none: no lock, no provider read.

        A stood-down item is refused always. A saved one is refused unless
        ``full`` is asked, because a full check is where a saved item learns
        that another instance resumed it.
        """
        item = _as_ref(ref)
        if item.provider not in LEASE_PROVIDERS:
            return None
        try:
            record = ownership_local.load(self.registry, item)
        except Exception:  # noqa: BLE001 — decided under the lock instead
            logger.debug("could not read the standing of %s", item.ref, exc_info=True)
            return None
        me = self.instance
        if record.standing == ownership_local.SAVED and not full:
            return Decision(SAVED_HERE, item.ref, me, owner=me, locked=False)
        if record.standing == ownership_local.STOOD_DOWN:
            return Decision(
                OWNED_ELSEWHERE, item.ref, me, owner=record.owner, locked=False
            )
        return None

    @contextmanager
    def acting(
        self,
        ref: Ref,
        *,
        full: bool = False,
        fresh_for: float = 0.0,
        refresh: bool = False,
        wait: Optional[float] = None,
        settle: bool = True,
        decide_only: bool = False,
        deadline: Optional[float] = None,
        retry: bool = False,
        token: str = "",
    ) -> Iterator[Decision]:
        """Check ``ref`` and hold its lock for the body of the ``with``.

        The body acts only when the decision says so (:attr:`Decision.act`).

        ``full`` reads every comment. ``token`` names the event this check is
        for (its delivery id). ``fresh_for``, together with a ``token``, accepts
        an ``ACT`` this process made on a provider read for that same token at
        most that many seconds ago: the worker's check of the event the intake
        just read the ticket for. Without a token, or for another one, the
        ticket is read: an answer given for one act says nothing about the
        next, because another instance may have taken the item in between. The
        local standing is read again all the same, so a save in between is
        seen. ``refresh`` checks again inside a body that already holds an
        admission.

        ``wait`` is how long to wait for the lock (default
        :attr:`lock_timeout`). When it is not free in time the answer is
        ``UNREADABLE`` with :attr:`Decision.busy` — unless ``decide_only`` is
        passed, which makes the decision without the lock and writes nothing.
        Only a caller that neither pastes nor writes on the answer passes it.
        A call nested under such an unlocked admission, without
        ``decide_only``, is about to paste or write: it waits for the lock as
        any other call does (``wait``), and reuses the outer call's read.

        ``settle=False`` decides only: it neither creates a missing ownership
        comment nor compares the checkout list, both of which run git.
        ``deadline`` bounds the provider read to that many seconds, after which
        the answer is ``UNREADABLE``; ``retry`` tries a failed provider read
        again (the module docstring). The event intake passes ``decide_only``,
        ``settle=False`` and a ``deadline``: it runs on the ingress thread.

        Never raises for a failed check: that is ``UNREADABLE``.
        """
        item = _as_ref(ref)
        key = self._key(item)
        held: Dict[Tuple[str, str], Decision] = _HELD.__dict__.setdefault("items", {})
        outer = held.get(key)
        if outer is not None and (outer.locked or decide_only):
            # This thread was admitted for the item already, and holds its lock
            # when that admission does.
            if refresh:
                held[key] = self._decide(
                    item,
                    locked=outer.locked,
                    full=full,
                    fresh_for=0.0,
                    settle=settle,
                    deadline=deadline,
                    retry=retry,
                )
            yield held[key]
            return
        refusal = self.standing_refusal(item, full=full)
        if refusal is not None:
            yield refusal
            return
        # With ``outer`` set here, this thread was admitted without the lock (the
        # intake) and is now about to paste or write: the lock is needed after
        # all, and is waited for like any other caller's. Not waiting would
        # refuse the intake's own paste whenever the item's worker is busy.
        with ExitStack() as stack:
            locked = True
            try:
                stack.enter_context(
                    ownership_local.item_lock(
                        self.registry,
                        item,
                        timeout=self.lock_timeout if wait is None else wait,
                    )
                )
            except ownership_local.ItemLockTimeout:
                locked = False
            if not locked and not decide_only and item.provider in LEASE_PROVIDERS:
                yield Decision(
                    UNREADABLE,
                    item.ref,
                    self.instance,
                    detail=strings.t("core.ownership-guard.busy", ref=item.ref),
                    locked=False,
                    busy=True,
                )
                return
            if outer is not None and not refresh:
                # The intake's own read, a moment ago on this thread; the
                # standing was read again above.
                decision = replace(outer, locked=locked)
            else:
                decision = self._decide(
                    item,
                    locked=locked,
                    full=full,
                    fresh_for=fresh_for,
                    settle=settle,
                    deadline=deadline,
                    retry=retry,
                    token=token,
                )
            if decision.act:
                # Also without the lock: a nested decide-only call reuses it.
                held[key] = decision
            try:
                yield decision
            finally:
                if outer is not None:
                    held[key] = outer
                else:
                    held.pop(key, None)

    def check(
        self,
        ref: Ref,
        *,
        full: bool = False,
        wait: Optional[float] = None,
    ) -> Decision:
        """One check, with the lock held only for the check itself.

        For a caller that reports the answer, or that only wants the standing
        and the comment brought up to date. A caller that acts on the answer
        uses :meth:`acting`. An item whose lock is not free in time is
        ``UNREADABLE`` (:attr:`Decision.busy`), as there.
        """
        with self.acting(ref, full=full, refresh=True, wait=wait) as decision:
            return decision

    def check_all(self, *, full: bool = True) -> Dict[str, Decision]:
        """Check every work item this instance holds a live session record for.

        The check at daemon start: a full read of each item, before any event is accepted. An item
        another instance took is stood down here. One item's failure is that
        item's ``UNREADABLE`` and never the caller's exception.
        """
        results: Dict[str, Decision] = {}
        try:
            sessions = self.registry.list_sessions()
        except Exception:  # noqa: BLE001 — a start-up check never stops the daemon
            logger.exception("could not list the sessions to check their ownership")
            return results
        for session in sessions:
            if not session.is_live:
                continue
            ref = session.work_item.ref
            decision = self.check(session.work_item, full=full)
            results[ref] = decision
            if not decision.act:
                logger.warning(
                    "not acting on %s: %s%s",
                    ref,
                    decision.reason,
                    f" ({decision.detail})" if decision.detail else "",
                )
        return results

    def after_act(self, ref: Ref) -> Decision:
        """Bring the ownership comment up to date with what this instance holds.

        Called after an act that may have changed it: a session start (the
        first one creates the comment), a pull request's session, a
        linked pull request, a branch the session made. Inside the
        admission the act ran under — the worker's — it costs no provider read
        when the comment exists and lists the checkouts held. Called by itself
        it checks first, like any other act.
        """
        item = _as_ref(ref)
        with self.acting(item) as decision:
            if not decision.act or not decision.locked:
                return decision
            if item.provider not in LEASE_PROVIDERS:
                return decision
            try:
                session = self.registry.find_by_work_item(item)
                if session is None:
                    return decision
                memo = self._memo(item)
                if not memo.has_comment:
                    return self._claim(item, session, self.instance)
                again = self._sync_checkouts(item, session, self.instance)
                if again is None:
                    return decision
                record = ownership_local.load(self.registry, item)
                return self._from_read(item, again, record, session, True, sync=False)
            except Exception as exc:  # noqa: BLE001 — never the caller's failure
                logger.exception("could not update the ownership comment of %s", ref)
                return self._unreadable(item, str(exc), True)

    # -- deciding ------------------------------------------------------------------

    def _unreadable(self, item: WorkItemRef, detail: str, locked: bool) -> Decision:
        return Decision(
            UNREADABLE, item.ref, self.instance, detail=detail, locked=locked
        )

    def _decide(
        self,
        item: WorkItemRef,
        *,
        locked: bool,
        full: bool,
        fresh_for: float,
        settle: bool = True,
        deadline: Optional[float] = None,
        retry: bool = False,
        token: str = "",
    ) -> Decision:
        try:
            return self._decide_unsafe(
                item, locked, full, fresh_for, settle, deadline, retry, token
            )
        except Exception as exc:  # noqa: BLE001 — a failed check is "do not act"
            logger.exception("the ownership check of %s failed", item.ref)
            return self._unreadable(item, str(exc) or exc.__class__.__name__, locked)

    def _decide_unsafe(
        self,
        item: WorkItemRef,
        locked: bool,
        full: bool,
        fresh_for: float,
        settle: bool = True,
        deadline: Optional[float] = None,
        retry: bool = False,
        token: str = "",
    ) -> Decision:
        me = self.instance
        if item.provider not in LEASE_PROVIDERS:
            return Decision(ACT, item.ref, me, locked=locked)
        record = ownership_local.load(self.registry, item)
        # The two silent standings are this machine's own doing and only
        # `checkpoint resume` here ends them, so the ticket is not asked.
        if record.standing == ownership_local.SAVED:
            if full and locked:
                # A full read is a daemon start or an on-demand check: the moment
                # to learn that another instance resumed the item this one
                # saved, so that it reads as stood down and not as saved.
                # Either way this instance stays silent, so a read that fails
                # changes nothing.
                taken = self._saved_item_taken(item, me, record)
                if taken is not None:
                    return replace(taken, locked=locked)
            return Decision(SAVED_HERE, item.ref, me, owner=me, locked=locked)
        if record.standing == ownership_local.STOOD_DOWN:
            return Decision(
                OWNED_ELSEWHERE, item.ref, me, owner=record.owner, locked=locked
            )
        memo = self._memo(item)
        now = time.monotonic()
        recent = memo.admitted
        if (
            fresh_for > 0
            and token
            and recent is not None
            and recent.instance == me
            and memo.admitted_for == token
            and now - memo.admitted_at <= fresh_for
        ):
            # The read the intake made for this very delivery, a moment ago.
            # Nothing else is reused: an act that is not this delivery reads
            # the ticket itself, however recent the last answer is.
            return replace(recent, locked=locked)
        session = self.registry.find_by_work_item(item)
        refused = memo.refused
        if (
            not full
            and session is None
            and not record.known
            and refused is not None
            and refused.instance == me
            and now - memo.refused_at <= REFUSAL_SECONDS
        ):
            # Nothing of the item is held here, so nothing is stood down from:
            # the refusal just read stands for a short while.
            return replace(refused, locked=locked)
        cheap = not full and bool(record.comment_id) and bool(memo.cursor)
        read = self._read(
            item,
            full=not cheap,
            known=record.comment_id or None,
            since=memo.cursor if cheap else None,
            deadline=deadline,
            retry=retry,
        )
        return self._from_read(
            item, read, record, session, locked, sync=settle, token=token
        )

    def _read(
        self,
        item: WorkItemRef,
        *,
        full: bool,
        known: Optional[str],
        since: Optional[str],
        deadline: Optional[float],
        retry: bool,
    ) -> LeaseRead:
        """One read of the lease, within ``deadline`` or with retries."""
        try:
            store = self.store(item)
        except LeaseProviderError as exc:
            # No store for this item at all (its host is not one of this
            # instance's): an answer, not a fault to log with a traceback.
            return LeaseRead(
                READ_UNREADABLE,
                reason=str(exc),
                code=exc.code,
                transient=exc.transient,
            )

        def once() -> LeaseRead:
            return store.read(item, full=full, known_comment_id=known, since=since)

        if deadline is not None:
            return self._read_within(item, once, deadline)
        started = time.monotonic()
        read = once()
        if not retry:
            return read
        tries = 1
        for pause in self.retry_pauses:
            if not (read.unreadable and read.transient):
                return read
            if time.monotonic() - started + pause > RETRY_BUDGET:
                break
            self._sleep(pause)
            read = once()
            tries += 1
        if read.unreadable and read.transient:
            logger.warning(
                "could not read the ownership of %s after %d tries; not acting "
                "on it now: %s",
                item.ref,
                tries,
                read.reason,
            )
        return read

    @staticmethod
    def _read_within(
        item: WorkItemRef, once: Callable[[], LeaseRead], deadline: float
    ) -> LeaseRead:
        """``once()``, or ``UNREADABLE`` when it has not answered in
        ``deadline`` seconds. The read goes on in its own thread and its answer
        is dropped: a read changes nothing on this machine."""
        answer: List[LeaseRead] = []
        worker = threading.Thread(
            target=lambda: answer.append(once()),
            daemon=True,
            name=f"ownership-read-{item.slug}",
        )
        worker.start()
        worker.join(max(0.0, deadline))
        if answer:
            return answer[0]
        seconds = f"{deadline:g}"
        logger.warning(
            "the ownership of %s was not read within %ss; not acting on it now",
            item.ref,
            seconds,
        )
        return LeaseRead(
            READ_UNREADABLE,
            reason=str(LeaseProviderError(code=TIMED_OUT, seconds=seconds)),
            code=TIMED_OUT,
            transient=True,
        )

    def _from_read(
        self,
        item: WorkItemRef,
        read: LeaseRead,
        record: ownership_local.OwnershipRecord,
        session: Optional[Session],
        locked: bool,
        *,
        sync: bool = True,
        token: str = "",
    ) -> Decision:
        me = self.instance
        memo = self._memo(item)
        memo.refused = None
        if read.unreadable:
            memo.admitted = None
            return Decision(
                UNREADABLE, item.ref, me, detail=read.reason, read=read, locked=locked
            )
        memo.cursor = read.cursor or memo.cursor
        memo.has_comment = read.found
        memo.checkouts = read.checkouts
        tracked = session is not None or record.known
        if read.absent:
            if session is not None and locked and sync:
                # An item older than the ownership comment, or one whose first session
                # start could not post: the instance that holds its session
                # says so on the ticket.
                return self._claim(item, session, me, token=token)
            return self._admit(
                item, Decision(ACT, item.ref, me, read=read), locked, token
            )
        if read.owner != me:
            memo.admitted = None
            if tracked and locked:
                self._stand_down(item, read, me)
            refusal = Decision(
                OWNED_ELSEWHERE,
                item.ref,
                me,
                owner=read.owner,
                read=read,
                locked=locked,
            )
            if not tracked:
                memo.refused, memo.refused_at = refusal, time.monotonic()
            return refusal
        if read.state != ownership.STATE_WORKING:
            # The ticket says this instance saved the item, and the local record
            # does not (it was lost, or never written): the ticket is the truth.
            memo.admitted = None
            if tracked and locked:
                ownership_local.mark_saved(
                    self.registry,
                    item,
                    owner=me,
                    lease_state=read.state,
                    comment_id=read.comment_id,
                )
                pause_item_sessions(self.registry, item)
            return Decision(
                SAVED_HERE, item.ref, me, owner=me, read=read, locked=locked
            )
        if tracked and locked:
            note = (
                ownership_local.record_check
                if record.standing == ownership_local.OWNER
                else ownership_local.mark_owner
            )
            note(
                self.registry,
                item,
                owner=me,
                lease_state=read.state,
                comment_id=read.comment_id,
            )
        if sync and locked and session is not None and read.full:
            # A full read is a start-up or an on-demand check: the moment to
            # notice a branch that changed while nobody was looking.
            again = self._sync_checkouts(item, session, me)
            if again is not None:
                return self._from_read(item, again, record, session, locked, sync=False)
        return self._admit(
            item, Decision(ACT, item.ref, me, owner=me, read=read), locked, token
        )

    def _saved_item_taken(
        self, item: WorkItemRef, me: str, record: ownership_local.OwnershipRecord
    ) -> Optional[Decision]:
        """Stand down from an item this instance saved and another one now owns.

        ``None`` when the lease still names this instance, has no comment, or
        cannot be read: the item then stays saved here.
        """
        try:
            read = self.store(item).read(
                item, full=True, known_comment_id=record.comment_id or None
            )
        except Exception:  # noqa: BLE001 — a saved item stays saved and silent
            logger.exception("could not read the lease of saved item %s", item.ref)
            return None
        if not read.found or read.owner == me:
            return None
        self._stand_down(item, read, me)
        return Decision(OWNED_ELSEWHERE, item.ref, me, owner=read.owner, read=read)

    def _admit(
        self, item: WorkItemRef, decision: Decision, locked: bool, token: str = ""
    ) -> Decision:
        decision = replace(decision, locked=locked)
        memo = self._memo(item)
        memo.admitted, memo.admitted_at = decision, time.monotonic()
        memo.admitted_for = token
        return decision

    def _stand_down(self, item: WorkItemRef, read: LeaseRead, me: str) -> None:
        """Another instance holds the item: be silent for it from now on.

        Nothing is written to the ticket, and the checkouts and records
        stay where they are.
        """
        ownership_local.mark_stood_down(
            self.registry,
            item,
            owner=read.owner,
            lease_state=read.state,
            comment_id=read.comment_id,
        )
        pause_item_sessions(self.registry, item)
        logger.warning(
            "%s is owned by instance %s, not by this one (%s); standing down — "
            "its sessions are paused, and only `the-loop checkpoint resume` here "
            "takes it back",
            item.ref,
            read.owner,
            me,
        )
        eventlog.emit(
            "checkpoint.stood_down",
            level="warning",
            work_item=item.ref,
            instance=me,
            owner=read.owner,
        )

    # -- writing the comment ----------------------------------------------------------

    def _claim(
        self, item: WorkItemRef, session: Session, me: str, token: str = ""
    ) -> Decision:
        """Create the ownership comment of an item this instance holds a session
        for. When one appeared meanwhile, decide from it instead."""
        memo = self._memo(item)
        record = ownership_local.load(self.registry, item)
        lease = Lease(
            owner=me,
            state=ownership.STATE_WORKING,
            changed=ownership.now(),
            checkouts=tuple(self._checkouts(session) or ()),
        )
        result = self.store(item).create(
            item, lease, known_comment_id=record.comment_id or None
        )
        if result.ok:
            read = result.read
            memo.cursor = (read.cursor if read else "") or memo.cursor
            memo.has_comment = True
            memo.checkouts = lease.checkouts
            ownership_local.mark_owner(
                self.registry,
                item,
                owner=me,
                lease_state=lease.state,
                comment_id=result.comment_id,
            )
            logger.info("created the ownership comment of %s, naming %s", item.ref, me)
            return self._admit(
                item, Decision(ACT, item.ref, me, owner=me, read=read), True, token
            )
        if result.read is not None and result.read.found:
            # Refused because one exists, or lost to a newer one: that comment
            # is the lease now.
            return self._from_read(item, result.read, record, session, True)
        memo.admitted = None
        return Decision(
            UNREADABLE, item.ref, me, detail=result.reason, read=result.read
        )

    def _sync_checkouts(
        self, item: WorkItemRef, session: Session, me: str
    ) -> Optional[LeaseRead]:
        """Edit the comment's checkout list when it differs from what is held.

        ``None`` in two cases only: there was nothing to update, or the list
        was updated and read back naming this instance. Otherwise a read for
        the caller to decide from, which replaces the one it made before the
        write: the lease as the write found it when that names another owner
        or another state, and an unreadable one when the write could not be
        made or confirmed. The write reads the ticket twice, so its answer is
        newer than the caller's and may not be dropped for it.
        """
        memo = self._memo(item)
        local = self._checkouts(session)
        if not local or set(local) == set(memo.checkouts):
            return None
        result = self.store(item).write(
            item,
            Lease(
                owner=me,
                state=ownership.STATE_WORKING,
                changed=ownership.now(),
                checkouts=tuple(local),
            ),
            expect_owner=me,
            expect_state=ownership.STATE_WORKING,
            known_comment_id=ownership_local.load(self.registry, item).comment_id
            or None,
        )
        if result.ok:
            read = result.read
            memo.cursor = (read.cursor if read else "") or memo.cursor
            memo.checkouts = tuple(local)
            logger.info(
                "updated the checkouts in the ownership comment of %s", item.ref
            )
            return None
        after = result.read
        if (
            after is not None
            and after.found
            and (after.owner != me or after.state != ownership.STATE_WORKING)
        ):
            return after
        logger.warning(
            "could not update the checkouts in the ownership comment of %s; not "
            "acting on it now: %s",
            item.ref,
            result.reason,
        )
        if after is not None and after.unreadable:
            return after
        return LeaseRead(
            READ_UNREADABLE,
            reason=result.reason,
            code=PROVIDER_FAILED,
            transient=True,
        )

    def _checkouts(self, record: Session) -> Optional[List[Checkout]]:
        """The checkouts this instance holds for the item, as the comment lists
        them: the work item's own, then one per pull request whose session has a
        directory of its own. ``None`` when one of them cannot be named — a
        directory that is gone, a detached HEAD — so that a list is never
        written with a checkout missing from it.
        """
        found: List[Checkout] = []
        seen: set = set()
        endpoints = [record] + [pr for pr in record.pull_requests if pr.is_live]
        for endpoint in endpoints:
            if not endpoint.cwd:
                continue
            key = os.path.abspath(endpoint.cwd)
            if key in seen:
                continue
            seen.add(key)
            branch = self._branch_of(endpoint.cwd)
            if not branch:
                return None
            try:
                repository = checkpoint_git.validate_repository(
                    origin_repository(endpoint.work_item, self.config())
                )
                checkpoint_git.validate_ref_name(branch)
            except ValueError as exc:
                logger.debug("cannot name the checkout %s: %s", endpoint.cwd, exc)
                return None
            if endpoint is record:
                found.append(Checkout.work_item(repository, branch))
            else:
                found.append(
                    Checkout.pull_request(endpoint.work_item.number, repository, branch)
                )
        return found


# -- for a caller that has a config and no dispatcher ------------------------------------


def guard_for(
    config: Optional[Mapping[str, Any]] = None,
    *,
    registry: Optional[SessionRegistry] = None,
    stores: Union[StoreFactory, LeaseStore, None] = None,
) -> OwnershipGuard:
    """The guard of the instance ``config`` describes: its registry, its name as
    the dispatcher reads it, and the lease stores of its ticket systems."""
    from .instance import instance_config

    document = dict(config or {})
    return OwnershipGuard(
        registry or SessionRegistry(ownership_local.local_dir(document)),
        instance=instance_config(document).name,
        stores=stores,
        config=document,
    )


def check_item(
    ref: Ref,
    config: Optional[Mapping[str, Any]] = None,
    *,
    full: bool = True,
    registry: Optional[SessionRegistry] = None,
    stores: Union[StoreFactory, LeaseStore, None] = None,
) -> Decision:
    """Run the guard's check for one item on demand — what a verb calls before
    it acts for the item outside the daemon. Stands down, or creates the
    comment, exactly as the daemon's own check does."""
    return guard_for(config, registry=registry, stores=stores).check(ref, full=full)


def check_at_start(
    config: Optional[Mapping[str, Any]] = None,
    *,
    registry: Optional[SessionRegistry] = None,
    stores: Union[StoreFactory, LeaseStore, None] = None,
) -> Dict[str, Decision]:
    """The check a daemon makes before it accepts any event: every work
    item this instance holds a live session record for, read in full. Never
    raises."""
    try:
        return guard_for(config, registry=registry, stores=stores).check_all()
    except Exception:  # noqa: BLE001 — the daemon starts; each event checks again
        logger.exception("the ownership check at start failed")
        return {}
