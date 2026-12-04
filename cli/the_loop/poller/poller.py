"""Provider-agnostic poll loop driving the existing router/dispatcher (issue-34).

Webhooks are push; the poller is *pull* for hosts a webhook cannot reach. It
periodically asks each configured :class:`PollProvider` for the labelled work
items in its scope and synthesises the same ``RoutedEvent`` shape the webhook
receiver produces — so **all** downstream behaviour is reused unchanged: the
session registry (one session per work item — no duplicate spawns), the
per-session FIFO dispatcher, the tmux runner, the harness adapters and the
prompt templates.

The core knows nothing about GitHub (or any provider): a ``polling.sources``
config entry selects a provider by name, and the provider owns all
provider-specific discovery and event construction. The poller's own
responsibilities are ingress-agnostic:

* **spawn** a session for a labelled item that has none yet (delegated to the
  dispatcher's ``spawnOnUnmatched`` policy) — retried each cycle until it
  exists, so a session is never spawned twice for the same item;
* **forward** genuinely new comments to the matched session, deduped across
  polls/restarts by a durable :class:`PollState`;
* **close** a session whose work item has ended — a listing only ever contains
  *open* items, so the poller reconciles the registry against it and asks the
  provider about anything that disappeared (issue-94).

Stopping and starting it is meant to be invisible (issue-159): each work item's
ledger is persisted as soon as that item is done, a stop is honoured *within* a
cycle (and an interrupted cycle never reconciles closures — a partial listing is
not proof anything ended), and a shutdown hands back the retry budget of
dispatches that died queued.

Spec: docs/specs/issue-34/design.md; docs/specs/issue-94/design.md;
docs/specs/issue-159/design.md.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .. import __version__, eventlog, strings
from ..authz import (
    ORIGIN_RELAY,
    ORIGIN_SELF,
    is_authorized,
    is_authorized_on,
    is_self_authored,
    mark_self_authored,
)
from ..comments import post_issue_comment
from ..ghapi import GitHubClient
from ..control import ControlConfig, ControlStore, open_command, parse_command
from ..pollclocks import CLOCK_KEYS, PollClockStore
from ..reload import Reloader
from ..sessions import SessionRegistry, WorkItemRef
from ..workitem import (
    COLLABORATION_CHANNELS,
    COLLABORATORS,
    CONTROL,
    GRAPH,
    POLL,
    WorkItemStore,
)
from ..quizmarks import attestation_ticked, is_quiz_comment
from ..webhook.dispatcher import Dispatcher
from ..webhook.router import (
    SOURCE_POLL,
    quiz_attestation_event,
    quiz_taken_event,
)
from .base import (
    KIND_PULL_REQUEST,
    REPROBE_EVERY_CYCLES,
    Comment,
    Listing,
    PollProvider,
    ProviderError,
    ScopeFailure,
    WorkItem,
)

if TYPE_CHECKING:  # the roster is the dispatcher's, read here (issue-307)
    from ..collaborators import CollaboratorStore, GrantScope

logger = logging.getLogger("the-loop.poll")

# Per item, how many comment ids we remember across polls. The set is re-seeded
# from the live comment list every cycle, so this only caps a single very
# chatty thread; the newest comments always stay in the window.
#
# Raised from 500 with issue-246, which put three streams of ids into this one
# ledger — conversation comments, review bodies and inline review-thread
# comments — so the old bound is reached roughly three times sooner. It matters
# because of what eviction does here: an id dropped while it is still live
# upstream reads as new on the next cycle, is forwarded again, resolves, and is
# evicted again. That is a delivery loop, not a forgotten comment.
_SEEN_COMMENTS_CAP = 2000

# A record carrying only `poll` — the ledger of a thread once seen, with no
# session, no arming, no frozen graph and no roster — is asked whether it ended
# only once it has been absent from complete listings for this many cycles'
# worth of `polling.intervalSeconds` (one hour at the default), and at most this
# many such records are asked per provider per cycle, longest-absent first
# (issue-332, decision-115). Measured on the ledger's own timestamps rather
# than as a cycle counter: `poll --once` from cron never accumulates a count,
# and a count persisted per record would be a write per absent record per
# cycle. Constants, like `REPROBE_EVERY_CYCLES`: bounds on a background
# question, not policy.
LEDGER_RECHECK_EVERY_CYCLES = 60
LEDGER_CHECKS_PER_CYCLE = 20


def giveup_notice(*, ref: str, comment_id: str, comment_url: str, attempts: int) -> str:
    """The comment the poller posts when it abandons a comment (issue-240).

    A give-up used to be visible only in the local event log and as a 😕
    reaction, so a human who told an agent to do something had no way to learn
    the agent was never told. This is what says so on the ticket.

    Pure, and **deliberately unable to echo the comment it reports**: there is no
    parameter through which a commenter's body could reach a comment the-loop
    posts with the operator's own credentials. Everything here is either
    the-loop's own prose or a value it minted (the ref, the attempt count, the
    provider's own comment id/URL), which is what makes
    :func:`~the_loop.authz.mark_self_authored` safe to apply — it asserts
    authorship, and must never be applied to foreign text.
    """
    # The id is named even when a URL is available: the reader follows the link,
    # and an operator greps the event log by the same id `poll.comment_failed`
    # recorded.
    named = (
        strings.t(
            "poller.poller.giveup.named-link",
            comment_url=comment_url,
            comment_id=comment_id,
        )
        if comment_url
        else strings.t("poller.poller.giveup.named-id", comment_id=comment_id)
    )
    attempt_word = (
        strings.t("poller.poller.giveup.attempt-one")
        if attempts == 1
        else strings.t("poller.poller.giveup.attempt-many")
    )
    return mark_self_authored(
        strings.t(
            "poller.poller.giveup.body",
            named=named,
            ref=ref,
            attempts=attempts,
            attempt_word=attempt_word,
        )
    )


@dataclass
class PollConfig:
    """Python mirror of the provider-agnostic ``polling`` config block.

    Per-source (provider) settings live in ``sources``; a provider parses its
    own entry. Dispatch behaviour (registry dir, harness, runner, spawn policy,
    templates) is reused from ``routing``.

    Where the ledger is stored is no longer one of these settings: issue-128 put
    it under ``state.root`` with the rest of the portable state, and retired
    ``polling.stateFile`` (a file where there is now a directory) through the
    version-gated config migration.
    """

    interval_seconds: int = 60
    max_retries: int = 3
    sources: List[dict] = field(default_factory=list)
    #: CI monitoring on the poll ingress (issue-462): whether, and how often.
    ci: "PollCiConfig" = field(default_factory=lambda: PollCiConfig())

    @classmethod
    def from_mapping(cls, data: Optional[dict]) -> "PollConfig":
        data = data or {}
        return cls(
            interval_seconds=int(data.get("intervalSeconds", 60)),
            max_retries=max(1, int(data.get("maxRetries", 3))),
            sources=[dict(s) for s in (data.get("sources") or []) if s],
            ci=PollCiConfig.from_mapping(data.get("ci")),
        )


#: The default and the floor of `polling.ci.intervalSeconds` (issue-462).
CI_INTERVAL_DEFAULT = 300
CI_INTERVAL_MIN = 60


@dataclass
class PollCiConfig:
    """``polling.ci`` — reading a pull request's checks on the poll ingress.

    A webhook delivers CI; a poller has to ask. Asking costs three requests per
    pull request (the PR for its head, its check runs, its combined status), so
    it runs on its own, slower clock than the comment poll — and never more
    often than the poll cycle itself, which is what wakes it.
    """

    enabled: bool = True
    interval_seconds: int = CI_INTERVAL_DEFAULT

    @classmethod
    def from_mapping(cls, data: Optional[dict]) -> "PollCiConfig":
        data = data or {}
        raw = data.get("intervalSeconds", CI_INTERVAL_DEFAULT)
        interval = (
            raw
            if isinstance(raw, int) and not isinstance(raw, bool)
            else CI_INTERVAL_DEFAULT
        )
        return cls(
            enabled=bool(data.get("enabled", True)),
            interval_seconds=max(CI_INTERVAL_MIN, interval),
        )


class PollState:
    """The poller's per-item ledger — the ``poll`` half of a work-item record.

    It exists so the poller is idempotent across cycles *and* restarts (there is
    no webhook redelivery to lean on), and so a *failed* spawn/forward is retried
    a bounded number of times instead of being baselined as "processed" on the
    first attempt (issue-80). Per work item it tracks:

    - ``seenComments`` — **resolved** comment ids (delivered *or* given up after
      the retry budget), the baseline the poller ignores. Pruned to the live
      thread each cycle so it stays bounded.
    - ``commentAttempts`` — ``{comment_id: attempts}`` for comments still in
      flight (forwarded but not yet confirmed delivered). Only deliveries that
      may still be **retried** are counted: a comment the dispatcher refused on
      purpose — the work item is not started, its session is paused — or consumed
      as a control command is baselined into ``seenComments`` instead
      (``poll.comment_settled``, issue-270), because no number of retries would
      change that answer.
    - ``spawn`` — ``{attempts, gaveUp, deliveryId}`` for the presence/spawn
      retry (the presence delivery id is stored so the poller can tell an
      in-flight spawn from a failed one across cycles).
    - ``lastPolledAt`` / ``closureCheckedAt`` — the clocks, held here in memory
      like any other key but stored in ``<state.root>/local/poll-clocks.json``
      rather than in the record (issue-382): a clock reading is a fact about a
      cycle THIS machine ran, and rewriting it into a tracked file every cycle
      left every operator whose ``state.root`` is a repository with a dirty
      working tree. See :mod:`the_loop.pollclocks`.
    - ``gaveUp`` — ``{comments, version}``: comments **abandoned** after their
      retry budget was spent, and the CLI version that abandoned them. What makes
      an item stranded by a bug recoverable once the bug is fixed (issue-146);
      without it an abandoned comment is indistinguishable from a delivered one.

    Storage moved in issue-128: one file per work item under
    ``<state.root>/portable/``, written through
    :class:`the_loop.workitem.WorkItemStore`, instead of a single
    ``poll-state.json`` holding every item. Same contents, three consequences —
    it sits beside that item's control record (both are facts about the world),
    two machines now conflict only over an item they *both* worked, and a cycle
    writes only the items it touched. Entries are read lazily and written back by
    :meth:`flush` as soon as their work item is done (issue-159 — a poller killed
    mid-cycle then loses the item in flight rather than everything the cycle
    learned), with :meth:`save` as the end-of-cycle backstop; :meth:`forget`
    writes through immediately, because a work item that ended must not be
    resurrected by a later flush.
    """

    def __init__(self, store: WorkItemStore, clocks: Optional[PollClockStore] = None):
        self.store = store
        #: This machine's poll clocks (issue-382). ``lastPolledAt`` and
        #: ``closureCheckedAt`` stay ordinary keys of the in-memory ledger — every
        #: method above :meth:`_load` / :meth:`_store_ledger` is unaware of the
        #: split — and are peeled off on the way to disk, because a clock reading
        #: is a fact about a cycle THIS machine ran and the record is tracked in
        #: git. Defaults to the file beside the portable directory, which is the
        #: path :attr:`the_loop.state.StateLayout.poll_clocks` declares.
        self.clocks = clocks or PollClockStore.beside(store.root)
        self._items: Dict[str, dict] = {}
        #: Each ref's clock-free ledger **as it is on disk**, so a cycle that
        #: learned nothing rewrites nothing (issue-382, R1.6). Absent means
        #: "never read from disk", which always writes.
        self._stored: Dict[str, dict] = {}
        self._dirty: set = set()
        #: ``ref -> the work item whose record holds this ref's ledger``
        #: (issue-368, R10.1). A work item owns itself; a pull request that
        #: delivers one is owned by it, so one work item is one portable record
        #: however many pull requests deliver it. Resolved once per ref per
        #: process by :meth:`own`, which the poller calls before it touches the
        #: ledger of anything it has listed.
        self._owners: Dict[str, str] = {}

    @property
    def root(self) -> Path:
        return self.store.root

    # -- who holds this ref's ledger (issue-368) -------------------------------

    def own(self, ref: str, owner: str = "") -> str:
        """Record (and return) which work item's record holds ``ref``'s ledger.

        ``owner`` empty, or equal to ``ref``, means the ref is a work item in
        its own right — a plain issue, or a labelled pull request that delivers
        nothing this machine tracks (a review, or one that closes no issue).
        Those keep a record of their own, because they *are* the work item.
        """
        resolved = owner if owner and owner != ref else ref
        self._owners[ref] = resolved
        return resolved

    def owner(self, ref: str) -> str:
        """Where ``ref``'s ledger lives: a known owner, else the ref itself.

        Falls back to the portable records when this process has not resolved
        the ref yet, so a cycle that reads a ledger before it has listed the
        item — a closure sweep, a reconcile — still finds it under the owner
        that wrote it rather than starting a second one.
        """
        if ref not in self._owners:
            try:
                self._owners[ref] = self.store.owner_of(ref) or ref
            except (OSError, ValueError):
                return ref
        return self._owners[ref]

    def _load(self, ref: str) -> Optional[dict]:
        """``ref``'s ledger as it is on disk — under its owner, or its own."""
        owner = self.owner(ref)
        if owner == ref:
            return self.store.section(ref, POLL)
        return self.store.pull_request_ledger(owner, ref)

    def _store_ledger(self, ref: str, data: Optional[dict]) -> None:
        """Write ``ref``'s ledger: its clocks here, the rest where its owner keeps it.

        The clocks go first. The failure that matters is a crash between the two
        writes, and a clock ahead of its body means the next cycle re-reads
        comment ids the ledger is already idempotent about; a body ahead of its
        clock would mean a thread recorded as handled with nothing saying when —
        which is the case the closure schedule reads.

        The body is written only when it differs from what is on disk, so a
        cycle that learned nothing leaves the tracked record alone (issue-382).
        Removal (``data is None``) is unconditional: a ledger that must go, goes.
        """
        owner = self.owner(ref)
        if data is None:
            self.clocks.forget(ref)
            self._stored.pop(ref, None)
            if owner == ref:
                self.store.write_section(ref, POLL, None)
            else:
                self.store.write_pull_request_ledger(owner, ref, None)
            return
        self.clocks.put(ref, {key: data[key] for key in CLOCK_KEYS if data.get(key)})
        body = {key: value for key, value in data.items() if key not in CLOCK_KEYS}
        if ref in self._stored and self._stored[ref] == body:
            return
        if owner == ref:
            self.store.write_section(ref, POLL, body)
        else:
            self.store.write_pull_request_ledger(owner, ref, body)
        self._stored[ref] = dict(body)

    def _read(self, ref: str) -> dict:
        """This item's ledger, loaded on first touch. Never marks it dirty.

        The ledger handed back is the stored body plus this machine's clocks
        (issue-382). A clock the body still carries — written by a version from
        before the split — is the **fallback**, used only where the local file
        has none, so an upgrade neither re-dates every item nor makes one due
        for a closure question it was not due for. The first write strips it.

        A clock with no ledger beside it is **not** a ledger: an item whose
        `poll` section was cleared is unknown, exactly as before, so it is
        baselined on next sight rather than having its whole thread forwarded.
        """
        if ref not in self._items:
            section = self._load(ref)
            if section is None:
                return {}  # unknown is unknown: a stray clock is not a ledger
            body = dict(section)
            self._stored[ref] = {
                key: value for key, value in body.items() if key not in CLOCK_KEYS
            }
            body.update(self.clocks.get(ref))
            self._items[ref] = body
        return self._items[ref]

    def _item(self, ref: str) -> dict:
        """The ledger to mutate — created if absent, and flushed by `save`."""
        item = self._items.setdefault(ref, dict(self._read(ref)))
        self._dirty.add(ref)
        return item

    # -- CI (issue-462) ----------------------------------------------------------

    def ci_seen(self, ref: str, check: str) -> str:
        """The last ``<sha>:<conclusion>`` forwarded for ``check`` on ``ref``."""
        return str((self._read(ref).get("ciSeen") or {}).get(check, ""))

    def note_ci(self, ref: str, check: str, value: str) -> None:
        item = self._item(ref)
        seen = dict(item.get("ciSeen") or {})
        seen[check] = value
        item["ciSeen"] = seen

    def is_known(self, ref: str) -> bool:
        return ref in self._items or self._load(ref) is not None

    def seen_comments(self, ref: str) -> set:
        return set(self._read(ref).get("seenComments") or [])

    # -- comment retry ledger ---------------------------------------------------

    def comment_attempts(self, ref: str, comment_id: str) -> int:
        return int((self._read(ref).get("commentAttempts") or {}).get(comment_id, 0))

    def note_comment_attempt(self, ref: str, comment_id: str) -> int:
        """Record one delivery attempt for a comment; return the new count."""
        item = self._item(ref)
        attempts = dict(item.get("commentAttempts") or {})
        attempts[comment_id] = attempts.get(comment_id, 0) + 1
        item["commentAttempts"] = attempts
        return attempts[comment_id]

    def resolve_comment(self, ref: str, comment_id: str, gave_up: bool = False) -> None:
        """Mark a comment done: baseline it, drop its in-flight counter.

        ``gave_up`` distinguishes the two ways a comment becomes "done"
        (issue-146). They used to be recorded identically, which is why an item
        stranded by a bug stayed stranded after the bug was fixed: nothing could
        tell an abandoned comment from a delivered one, so no later cycle would
        ever look at it again. An abandonment is now recorded **with the CLI
        version that gave up**, which :meth:`rearm_gave_up_comments` reads.
        """
        item = self._item(ref)
        seen = list(item.get("seenComments") or [])
        if comment_id not in seen:
            seen.append(comment_id)
        item["seenComments"] = seen[-_SEEN_COMMENTS_CAP:]
        attempts = dict(item.get("commentAttempts") or {})
        attempts.pop(comment_id, None)
        item["commentAttempts"] = attempts
        if not gave_up:
            return
        record = dict(item.get("gaveUp") or {})
        abandoned = [c for c in (record.get("comments") or []) if c != comment_id]
        abandoned.append(comment_id)
        item["gaveUp"] = {
            "comments": abandoned[-_SEEN_COMMENTS_CAP:],
            "version": __version__,
        }

    def rearm_gave_up_comments(self, ref: str) -> List[str]:
        """Un-resolve comments abandoned by a **different** CLI version.

        Returns what it re-armed (empty when there is nothing, or when the
        give-up was recorded by the version now running). Their attempt counters
        were already dropped when they were resolved, so they come back with a
        full retry budget and flow through the ordinary candidate path.

        Version-gated rather than "on every poller start" on purpose: `poll
        --once` from cron would otherwise re-forward abandoned comments every
        minute, turning a bounded give-up into the endless retry it exists to
        prevent. An upgrade is the event that actually invalidates a give-up —
        the reason those events were abandoned may well be what the upgrade
        fixed — and by construction a fix only reaches an operator through one.
        """
        record = self._read(ref).get("gaveUp") or {}
        abandoned = [c for c in (record.get("comments") or []) if c]
        if not abandoned or str(record.get("version") or "") == __version__:
            return []
        item = self._item(ref)
        item["seenComments"] = [
            c for c in (item.get("seenComments") or []) if c not in set(abandoned)
        ]
        item["gaveUp"] = {}
        return abandoned

    def baseline_comments(
        self, ref: str, comment_ids: Sequence[str], polled_at: str, title: str = ""
    ) -> None:
        """First-sight baseline: mark the whole existing thread seen (the
        spawned session reads it itself), with no attempts pending."""
        ids = list(dict.fromkeys(comment_ids))[-_SEEN_COMMENTS_CAP:]
        spawn = dict(self._read(ref).get("spawn") or {})
        self._items[ref] = {
            "seenComments": ids,
            "commentAttempts": {},
            "spawn": spawn,
            "lastPolledAt": polled_at,
        }
        if title:
            self._items[ref]["title"] = title
        self._dirty.add(ref)

    # -- spawn retry ledger -----------------------------------------------------

    def _spawn(self, ref: str) -> dict:
        return self._read(ref).get("spawn") or {}

    def spawn_attempts(self, ref: str) -> int:
        return int(self._spawn(ref).get("attempts", 0))

    def spawn_gave_up(self, ref: str) -> bool:
        return bool(self._spawn(ref).get("gaveUp", False))

    def spawn_delivery_id(self, ref: str) -> str:
        return str(self._spawn(ref).get("deliveryId") or "")

    def note_spawn_attempt(self, ref: str, delivery_id: str) -> int:
        item = self._item(ref)
        spawn = dict(item.get("spawn") or {})
        spawn["attempts"] = int(spawn.get("attempts", 0)) + 1
        spawn["deliveryId"] = delivery_id
        spawn["gaveUp"] = False
        item["spawn"] = spawn
        return spawn["attempts"]

    def mark_spawn_gave_up(self, ref: str) -> None:
        item = self._item(ref)
        spawn = dict(item.get("spawn") or {})
        spawn["gaveUp"] = True
        item["spawn"] = spawn

    def reset_spawn(self, ref: str) -> None:
        """Clear spawn retry state — a session came up, or new activity re-arms
        a spawn that had been given up (issue-80, AC6)."""
        item = self._item(ref)
        item["spawn"] = {}

    # -- returning unspent budget (issue-159) -----------------------------------

    def release_comment_attempt(self, ref: str, comment_id: str) -> None:
        """Un-count one recorded attempt for a comment that was never delivered.

        An attempt is recorded when the poller *enqueues* an event, and the
        outcome is observed on a later cycle (issue-80). A shutdown that
        abandons the event while it is still queued therefore leaves an attempt
        spent on a dispatch that never happened — and three restarts would
        exhaust the budget and abandon a comment nothing ever tried to deliver.

        Deliberately does **not** touch ``seenComments``: the comment stays
        unresolved, exactly as if it had never been enqueued, so the next start
        rediscovers it as an ordinary candidate.
        """
        item = self._item(ref)
        attempts = dict(item.get("commentAttempts") or {})
        remaining = int(attempts.get(comment_id, 0)) - 1
        if remaining > 0:
            attempts[comment_id] = remaining
        else:
            attempts.pop(comment_id, None)
        item["commentAttempts"] = attempts

    def release_spawn_attempt(self, ref: str) -> None:
        """The spawn-ledger twin of :meth:`release_comment_attempt`.

        Also clears the in-flight delivery id, because the delivery it named
        died with the process — leaving it would make the next start read a
        presence event that no longer exists anywhere as "still in flight".
        """
        item = self._item(ref)
        spawn = dict(item.get("spawn") or {})
        remaining = int(spawn.get("attempts", 0)) - 1
        spawn["attempts"] = remaining if remaining > 0 else 0
        spawn["deliveryId"] = ""
        item["spawn"] = spawn

    def forget(self, ref: str) -> None:
        """Drop an item's whole ledger — it ended (issue-94).

        A **reopened** work item is then first-sight again: its thread is
        re-baselined and a fresh session spawned, instead of the item being
        skipped forever as already-known. Written through immediately so a later
        `save` cannot resurrect it.
        """
        self._items.pop(ref, None)
        self._dirty.discard(ref)
        self._store_ledger(ref, None)

    # -- the closure schedule (issue-332) --------------------------------------

    def absent_since(self, ref: str) -> str:
        """When the item was last listed or last asked about, whichever is later.

        The later of ``lastPolledAt`` (the last cycle that saw the item) and
        ``closureCheckedAt`` (the last cycle that asked the provider whether
        the unlisted item had ended and was not told *closed*). Both are
        :func:`_utcnow` strings, which order as text; a value that is not one
        is ignored, and ``""`` means neither is known — which the poller reads
        as *due now*: the cost of a bad stamp is one question and then a
        well-formed date.
        """
        item = self._read(ref)
        stamps: List[str] = [
            str(stamp)
            for stamp in (item.get("lastPolledAt"), item.get("closureCheckedAt"))
            if _parse_utc(stamp) is not None
        ]
        return max(stamps) if stamps else ""

    def note_closure_check(self, ref: str, checked_at: str) -> None:
        """Record that the provider was asked about this unlisted item and did
        not confirm it closed (issue-332).

        Written through at once, like :meth:`forget`: the whole point of the
        date is that the next cycle does not ask again. The rest of the ledger
        is kept — the item may be relabelled, and its baseline and give-up
        record are still what the poller needs then.
        """
        self._item(ref)["closureCheckedAt"] = checked_at
        self.flush(ref)

    # -- end of cycle -----------------------------------------------------------

    def finalize(
        self, ref: str, live_comment_ids: Sequence[str], polled_at: str, title: str = ""
    ) -> None:
        """Prune the ledger to the live thread and stamp the poll time.

        Comment ids no longer present upstream are dropped from both
        ``seenComments`` and ``commentAttempts`` (they can never reappear),
        keeping the record bounded — the same windowing the old flat baseline
        did, extended to the attempt counters.

        ``title`` caches the ticket's title in the portable record so the
        control plane can serve it (issue-283 B1): the listing already carried
        it, and without a cached copy every dashboard falls back to a bare
        ref-and-link. Refreshed each cycle, so a renamed ticket converges.
        """
        live = set(live_comment_ids)
        item = self._item(ref)
        seen = [c for c in (item.get("seenComments") or []) if c in live]
        item["seenComments"] = seen[-_SEEN_COMMENTS_CAP:]
        attempts = {
            cid: n
            for cid, n in (item.get("commentAttempts") or {}).items()
            if cid in live
        }
        item["commentAttempts"] = attempts
        record = dict(item.get("gaveUp") or {})
        abandoned = [c for c in (record.get("comments") or []) if c in live]
        # A comment that is gone upstream can never be re-armed, so the record
        # follows the same pruning as the rest of the ledger (issue-146).
        item["gaveUp"] = {**record, "comments": abandoned} if abandoned else {}
        item["lastPolledAt"] = polled_at
        if title:
            item["title"] = title

    def flush(self, ref: str) -> None:
        """Write **one** item's record, if this cycle changed it (issue-159).

        Called as soon as a work item is done rather than at the end of the
        cycle, so a poller killed while processing item 40 of 50 loses what it
        learned about item 40 and nothing else. Storage is unchanged — records
        were already one atomic file per work item — only the schedule is: same
        bytes, same records, written sooner.
        """
        if ref not in self._dirty:
            return
        self._store_ledger(ref, self._items[ref])
        self._dirty.discard(ref)

    def save(self) -> None:
        """Flush every item still dirty, each into its own record.

        The end-of-cycle backstop now that :meth:`flush` writes each item as it
        finishes: whatever a cycle touched outside the per-item path still lands.
        """
        for ref in sorted(self._dirty):
            self._store_ledger(ref, self._items[ref])
        self._dirty.clear()


@dataclass
class PollSummary:
    """What one poll cycle did (for logging / tests / --once output)."""

    items_seen: int = 0
    spawns: int = 0
    comments_forwarded: int = 0
    closures: int = 0  # sessions closed because their item ended (issue-94)
    ledger_checks: int = 0  # ledger-only records asked whether they ended (issue-332)
    ci_forwarded: int = 0  # CI results handed to the dispatcher's CI gate (issue-462)
    failures: int = 0  # events given up after exhausting the retry budget (issue-80)
    errors: List[str] = field(default_factory=list)
    interrupted: bool = False  # a stop was requested mid-cycle (issue-159)
    # Which scopes (repositories, for GitHub) answered, failed or were skipped
    # this cycle (issue-315) — what `the-loop status` names as degraded.
    scopes_polled: int = 0
    scopes_failed: List[ScopeFailure] = field(default_factory=list)
    scopes_skipped: List[ScopeFailure] = field(default_factory=list)


_UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime(_UTC_FORMAT)


def _parse_utc(stamp: object) -> Optional[datetime]:
    """A :func:`_utcnow` string back to an aware datetime, or ``None``.

    Only the one shape the poller itself writes is accepted; anything else —
    a hand-edited record, a legacy value — reads as *unknown* rather than
    raising, so a bad timestamp costs one question, never a cycle.
    """
    if not isinstance(stamp, str):
        return None
    try:
        return datetime.strptime(stamp, _UTC_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


@dataclass
class PollPlan:
    """The mutable part of a running poller: which providers, how often.

    Rebuilt from config on a hot reload; the dispatcher/registry (routing) are
    established once at start and are not part of the plan.
    """

    providers: List[PollProvider]
    interval_seconds: int
    ci: PollCiConfig = field(default_factory=PollCiConfig)


class Poller:
    """Poll each provider and feed discovered work to the shared dispatcher."""

    def __init__(
        self,
        providers: Sequence[PollProvider],
        registry: SessionRegistry,
        dispatcher: Dispatcher,
        config: PollConfig,
        state: PollState,
        reloader: Optional[Reloader] = None,
        authorized_users: Sequence[str] = (),
        control: Optional[ControlConfig] = None,
        control_store: Optional[ControlStore] = None,
        collaborator_store: Optional["CollaboratorStore"] = None,
        heartbeat: Optional[Callable[["PollSummary"], None]] = None,
        comment_client: Optional[GitHubClient] = None,
        publisher: Optional[Callable[[str, str, str, str, str], None]] = None,
    ):
        # The bus (issue-309): a comment this ingress drops as the agent's own, or
        # forwards as a human's, is published to the subscribed channels —
        # `comment.agent` / `comment.human`. Injected like the router's, so a
        # poller built without one publishes nothing.
        self.publisher = publisher
        self.providers = list(providers)
        self.registry = registry
        self.dispatcher = dispatcher
        self.config = config
        self.state = state
        self.reloader = reloader
        # Per-event delivery attempts before the poller gives up (issue-80).
        # Read once here — like the dispatch knobs a hot reload doesn't touch.
        self.max_retries = max(1, int(config.max_retries))
        # Prompt-injection guard: only these logins' comments are acted on, and
        # only an item one of them opened (or armed) is started (empty => fail
        # closed for human-authored input). See the_loop.authz, decision-074.
        self.authorized_users = list(authorized_users)
        # Called with each cycle's summary so `the-loop status` can report
        # progress, not just liveness (issue-191). Injected rather than owned:
        # the run loop should not hold a file handle, and a poller under test
        # should not write one. A raising heartbeat must never end a cycle, so
        # it is called defensively below.
        self._heartbeat = heartbeat
        # Execution control (issue-106). The dispatcher owns *executing* the
        # commands; the poller only needs to know whether a work item has been
        # started, so it does not keep offering presence events the dispatcher
        # is bound to refuse (and spend the issue-80 retry budget on). Both
        # default to the dispatcher's, read per cycle rather than snapshotted,
        # so a hot-reloaded control policy is honoured without a restart.
        self._control = control
        self._control_store = control_store
        self._collaborator_store = collaborator_store
        # issue-488: per quiz comment, how many times the poller has seen its
        # box go from ticked to unticked — the doorbell's version, so a re-tick
        # (the very same body) rings again while an unchanged tick does not.
        self._quiz_ticked: Set[str] = set()
        self._quiz_untick: Dict[str, int] = {}
        # Each pull request's reviewers as last seen (issue-557), so a change —
        # a review asked for, withdrawn or submitted — rebuilds that pull
        # request's quiz banner. In memory on purpose: a restart rebuilds each
        # banner once, which writes nothing when nothing changed.
        self._reviewers: Dict[str, str] = {}
        self._closure_store: Optional[ControlStore] = None
        # Work items whose abandoned comments this *run* has already considered
        # re-arming (issue-146) — the check is once per item per run, and the
        # re-arm itself only fires when a different CLI version recorded the
        # give-up, so a long-running poller never revisits it.
        self._rearm_considered: set = set()
        # Attempts this process has recorded but not yet seen resolved, keyed by
        # the delivery id they were spent on: `{delivery_id: (ref, comment_id)}`,
        # with an empty comment id meaning a presence/spawn attempt. Read only by
        # `release_abandoned` (issue-159), to hand back the budget of events that
        # died queued in the dispatcher at shutdown. In-memory on purpose: it
        # answers "did *this* process abandon that event?", which no other
        # process can answer — and a SIGKILL, where there is no shutdown to roll
        # back, must leave the ledger exactly as the per-item flush left it.
        self._attempted: Dict[str, tuple] = {}
        # How the give-up notice reaches GitHub (issue-240). Injectable for the
        # same reason `SessionAnnouncer`/`GitHubReactor` are: tests drive the
        # notice without a network.
        self._comment_client = comment_client
        self._warned_missing_token = False
        # When the CI pass last ran (issue-462), on the monotonic clock: in
        # memory, so a restart reads CI on its first cycle — the ledger's
        # `ciSeen` is what keeps that from forwarding a result twice.
        self._ci_last: Optional[float] = None
        self._ci_due = False

    @property
    def control(self) -> ControlConfig:
        return (
            self._control
            if self._control is not None
            else self.dispatcher.config.control
        )

    @property
    def control_store(self) -> ControlStore:
        if self._control_store is not None:
            return self._control_store
        return self.dispatcher.control_store

    @property
    def closure_store(self) -> ControlStore:
        """The closure stamps, read over the poll ledger's own directory (issue-329).

        Built over ``state.store`` rather than taken from the dispatcher: the
        ledger and the stamp are two sections of the same record, so the
        directory the poller writes `poll` into is by construction the one the
        dispatcher stamps `ended` into.
        """
        if self._closure_store is None:
            store = self.state.store
            self._closure_store = ControlStore(store.root, legacy=store.legacy)
        return self._closure_store

    @property
    def collaborator_store(self) -> "CollaboratorStore":
        """The work-item collaborator rosters (issue-307).

        The dispatcher's, exactly as ``control_store`` is: one roster per work item,
        in one directory, whichever ingress reads it.
        """
        if self._collaborator_store is not None:
            return self._collaborator_store
        return self.dispatcher.collaborator_store

    @property
    def grant_scope(self) -> "GrantScope":
        """Which rosters a comment's author is asked about.

        The dispatcher's, so the poller, the router and the spawn seam give one
        answer. Without it — a test double, or a poller handed a roster of its
        own — the scope is the poller's roster alone and can prove no delivery,
        so a grant covers the work item and no pull request.
        """
        if self._collaborator_store is None:
            scope = getattr(self.dispatcher, "grant_scope", None)
            if scope is not None:
                return scope
        from ..collaborators import GrantScope

        return GrantScope(self.collaborator_store)

    # -- one cycle --------------------------------------------------------------

    def poll_once(self, stop_event: Optional[threading.Event] = None) -> PollSummary:
        """Run a single discovery→dispatch pass over every provider.

        ``stop_event`` makes a shutdown observable *inside* the cycle
        (issue-159): without it, `SIGTERM` was only ever checked between cycles,
        so a stop could take as long as every remaining item's dispatch — up to
        ``routing.dispatchTimeoutSeconds`` each — and every item processed in
        that window is a session spawned after the operator asked it to stop.
        The item in flight always finishes; nothing below it starts.
        """
        summary = PollSummary()
        self._ci_due = self._ci_is_due()
        for provider in self.providers:
            if stop_event is not None and stop_event.is_set():
                summary.interrupted = True
                break
            self._poll_provider(provider, summary, stop_event)
        self.state.save()
        # Distinct scopes: a repository whose issues AND pull requests failed is
        # one degraded scope, not two.
        degraded = list(
            dict.fromkeys(
                s.scope for s in summary.scopes_failed + summary.scopes_skipped
            )
        )
        logger.info(
            "poll cycle: %d item(s), %d spawn(s), %d comment(s) forwarded%s%s%s%s%s",
            summary.items_seen,
            summary.spawns,
            summary.comments_forwarded,
            f", {summary.closures} closed" if summary.closures else "",
            f", {summary.failures} gave up" if summary.failures else "",
            f", {len(summary.errors)} error(s)" if summary.errors else "",
            f", {len(degraded)} scope(s) degraded" if degraded else "",
            " (interrupted by a stop request)" if summary.interrupted else "",
        )
        eventlog.emit(
            "poll.cycle",
            items_seen=summary.items_seen,
            spawns=summary.spawns,
            comments_forwarded=summary.comments_forwarded,
            closures=summary.closures or None,
            ledger_checks=summary.ledger_checks or None,
            ci_forwarded=summary.ci_forwarded or None,
            failures=summary.failures or None,
            errors=summary.errors or None,
            scopes_polled=summary.scopes_polled or None,
            scopes_degraded=degraded or None,
            interrupted=summary.interrupted or None,
        )
        self._beat(summary)
        return summary

    def _beat(self, summary: PollSummary) -> None:
        """Record the cycle in the heartbeat, if one was injected.

        Swallows everything: a health file that cannot be written is a reason to
        warn, never a reason to stop delivering events (the writer itself already
        warns once on ``OSError``).
        """
        if self._heartbeat is None:
            return
        try:
            self._heartbeat(summary)
        except Exception:  # noqa: BLE001 — o11y must never break ingress
            logger.exception("recording the poll heartbeat failed; continuing")

    def _poll_provider(
        self,
        provider: PollProvider,
        summary: PollSummary,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        try:
            listing = provider.listing()
        except ProviderError as exc:
            logger.error("polling %s failed: %s", provider.describe(), exc)
            eventlog.emit(
                "poll.provider_error",
                level="error",
                provider=provider.describe(),
                error=str(exc),
                will_retry=True,
            )
            summary.errors.append(f"{provider.describe()}: {exc}")
            return
        self._record_scopes(provider, listing, summary)
        open_refs = set()
        for item in listing.items:
            if stop_event is not None and stop_event.is_set():
                # Stop between work items, never inside one: an item abandoned
                # half-processed is exactly the partially-written state the
                # per-item flush exists to prevent (issue-159).
                logger.info(
                    "stop requested; ending this poll cycle after %d item(s) of %s",
                    summary.items_seen,
                    provider.describe(),
                )
                summary.interrupted = True
                return
            summary.items_seen += 1
            # An item's *linked* refs, not just its own: a session registered
            # against an issue is still live while its PR is open and labelled.
            open_refs.update(ref.ref for ref in provider.refs(item))
            try:
                self._process_item(provider, item, summary)
            except ProviderError as exc:
                logger.error("processing %s failed: %s", item.ref, exc)
                eventlog.emit(
                    "poll.item_error",
                    level="error",
                    work_item=item.ref,
                    error=str(exc),
                    will_retry=True,
                )
                summary.errors.append(f"{item.ref}: {exc}")
            finally:
                # Persist what this item learned before touching the next one —
                # including after a failure, so an attempt already spent cannot
                # be spent twice by the next start (issue-159, AC3.2).
                self.state.flush(item.ref)
        if self._ci_due:
            self._poll_ci(provider, listing.items, summary, stop_event)
        # Only ever reached on a SUCCESSFUL and COMPLETE listing: the
        # ProviderError path above returns first, and so does an interrupted
        # walk. Reconciliation closes every active session whose item is absent
        # from `open_refs`, so a partial set would read as "everything below the
        # interruption closed" and end live sessions — the same reason issue-94
        # skips it for a failed listing (issue-159, AC4.2). A listing that is
        # complete for some scopes and failed for others (issue-315) reconciles
        # the former and leaves the latter alone: the rule, at the finer grain.
        self._reconcile_closures(provider, open_refs, summary, listing.degraded)

    # -- CI (issue-462) ------------------------------------------------------------

    def _ci_is_due(self) -> bool:
        """Whether this cycle reads CI: enabled, and its own interval has passed."""
        ci = self.config.ci
        if not ci.enabled:
            return False
        now = time.monotonic()
        if self._ci_last is not None and now - self._ci_last < ci.interval_seconds:
            return False
        self._ci_last = now
        return True

    def _poll_ci(
        self,
        provider: PollProvider,
        items: Sequence[WorkItem],
        summary: PollSummary,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        """Read the checks of every listed pull request a live session owns, and
        hand each **new** completed result to the dispatcher (issue-462).

        The dispatcher's CI gate does the judging, exactly as for a webhook: a
        failure wakes the session with the healing section, a pass resets its
        count. What this adds is only *seeing* the result: ``ciSeen`` in the
        item's ledger holds the last ``<sha>:<conclusion>`` forwarded per check,
        so a result is forwarded once across cycles and restarts. A PR with no
        live session is not read at all — its result could reach nobody.
        """
        for item in items:
            if stop_event is not None and stop_event.is_set():
                summary.interrupted = True
                return
            refs = provider.refs(item)
            if not any(self.registry.record_owning(ref) for ref in refs):
                continue
            try:
                events = provider.ci_events(item, refs)
            except ProviderError as exc:
                logger.warning("reading the checks of %s failed: %s", item.ref, exc)
                eventlog.emit(
                    "poll.item_error",
                    level="warning",
                    work_item=item.ref,
                    error=f"checks: {exc}",
                    will_retry=True,
                )
                summary.errors.append(f"{item.ref} checks: {exc}")
                continue
            for check, value, routed in events:
                if self.state.ci_seen(item.ref, check) == value:
                    continue
                # Recorded before the hand-off: at most once. A result lost to a
                # failed dispatch is superseded by the next push's, and the
                # session can always ask `the-loop pr status`.
                self.state.note_ci(item.ref, check, value)
                summary.ci_forwarded += 1
                self.dispatcher.handle(routed)
            self.state.flush(item.ref)

    def _record_scopes(
        self, provider: PollProvider, listing: Listing, summary: PollSummary
    ) -> None:
        """Log, event and count what a listing could not ask (issue-315).

        A transient failure is an error every cycle it recurs, like a provider
        failure was. A permanent one is a *warning*, once: the provider has
        already stopped asking, and while it stays skipped the only trace is
        the heartbeat — which is what `the-loop status` renders as degraded —
        so a log is not the same line every minute for a condition that only an
        operator can change. A recovery is said once too.
        """
        name = provider.describe()
        for failure in listing.failures:
            summary.errors.append(f"{failure.scope}: {failure.error}")
            summary.scopes_failed.append(failure)
            if failure.permanent:
                logger.warning(
                    "polling %s: %s cannot be listed and will not be retried "
                    "every cycle — %s. Re-probed every %d cycles, on a config "
                    "reload and on restart; `the-loop status` shows it as "
                    "degraded meanwhile",
                    name,
                    failure.scope,
                    failure.error,
                    REPROBE_EVERY_CYCLES,
                )
                eventlog.emit(
                    "poll.scope_degraded",
                    level="warning",
                    provider=name,
                    scope=failure.scope,
                    error=failure.error,
                    retry_after_cycles=REPROBE_EVERY_CYCLES,
                )
                continue
            logger.error(
                "polling %s: %s could not be listed (the source's other scopes "
                "were still polled): %s",
                name,
                failure.scope,
                failure.error,
            )
            eventlog.emit(
                "poll.scope_error",
                level="error",
                provider=name,
                scope=failure.scope,
                error=failure.error,
                will_retry=True,
            )
        for skip in listing.skipped:
            summary.scopes_skipped.append(skip)
            logger.debug("polling %s: %s skipped — %s", name, skip.scope, skip.error)
        for scope in listing.recovered:
            logger.info(
                "polling %s: %s answers again; polling it normally", name, scope
            )
            eventlog.emit("poll.scope_recovered", provider=name, scope=scope)
        summary.scopes_polled += len(listing.polled)

    def _reconcile_closures(
        self,
        provider: PollProvider,
        open_refs: set,
        summary: PollSummary,
        degraded: Optional[set] = None,
    ) -> None:
        """Close sessions whose work item has ended (issue-94).

        A poll source lists only *open* items, so an issue that is closed or a
        PR that is merged simply disappears — nothing in the per-item loop can
        notice it. This walks the other way round, from the **registry**: every
        active session this source owns whose item is no longer in the listing
        is checked once against the provider, and a genuinely ended item is
        closed through the dispatcher's normal close path.

        Registry-driven rather than diffing successive listings, so it also
        catches items that ended while the poller was down — there is no memory
        to lose across restarts. Under any doubt (still open, or the provider
        could not answer) the session is left running.

        ``degraded`` names the scopes this cycle's listing could not ask
        (issue-315); a session in one of them is not even checked, because its
        absence from ``open_refs`` says nothing about it.
        """
        degraded = degraded or set()
        tracked, ledger_only = self._candidate_sets()
        for ref in tracked:
            if ref.ref in open_refs or not provider.owns(ref):
                continue
            if self.dispatcher.is_closing(ref.ref):
                # Held for the session's endgame (issue-405 P2): the closure is
                # already known and will finish on its own; asking again would
                # only redeliver it.
                continue
            if (
                self.closure_store.ended(ref) is not None
                and self.registry.find_by_work_item(ref) is None
            ):
                # Stamped, and no live session here: nothing on this machine
                # still waits. A live session beside a stamp — the stamp arrived
                # from another machine through the tracked directory — is still
                # asked, so the session ends through the close path as before.
                continue
            if provider.scope_of(ref) in degraded:
                logger.debug(
                    "%s is in a scope this cycle could not list; not asking "
                    "whether it ended",
                    ref.ref,
                )
                continue
            self._ask_closure(provider, ref, summary)

        # The ledger-only set (issue-332): the same question, on a schedule.
        # Nothing urgent waits on these, so they are asked only once absent for
        # a window, at most a cap per cycle, longest-absent first — and a
        # non-closure (still open, or unanswerable) dates the record so the
        # next cycle moves on to the rest rather than asking the same head of
        # the queue again. Ownership and the degraded scope are skips, not
        # questions: they do not spend the cap.
        now = _utcnow()
        cutoff = datetime.now(timezone.utc) - timedelta(
            seconds=LEDGER_RECHECK_EVERY_CYCLES
            * max(1, int(self.config.interval_seconds))
        )
        asked = 0
        for ref in self._ledger_candidates(ledger_only, open_refs, cutoff):
            if not provider.owns(ref) or provider.scope_of(ref) in degraded:
                continue
            if asked >= LEDGER_CHECKS_PER_CYCLE:
                logger.debug(
                    "%d ledger-only record(s) asked this cycle (the cap); the "
                    "rest wait for a later cycle",
                    asked,
                )
                break
            asked += 1
            summary.ledger_checks += 1
            if not self._ask_closure(provider, ref, summary):
                self.state.note_closure_check(ref.ref, now)

    def _ask_closure(
        self, provider: PollProvider, ref: WorkItemRef, summary: PollSummary
    ) -> bool:
        """Ask the provider whether an unlisted item ended; close it if so.

        ``True`` only when a closure was dispatched. A still-open item and an
        unanswerable one both leave the item exactly as it is and answer
        ``False`` — the caller decides what, if anything, that costs.
        """
        try:
            closure = provider.closure(ref)
        except ProviderError as exc:
            logger.warning("could not check whether %s is still open: %s", ref.ref, exc)
            eventlog.emit(
                "poll.item_error",
                level="warning",
                work_item=ref.ref,
                error=str(exc),
                will_retry=True,
            )
            summary.errors.append(f"{ref.ref}: {exc}")
            return False
        if closure is None:
            return False  # still open (e.g. the label was removed) — leave it
        logger.info(
            "%s is %s upstream; closing its session",
            ref.ref,
            closure.state,
        )
        eventlog.emit(
            "poll.closure_detected",
            work_item=ref.ref,
            state=closure.state,
            kind=closure.kind or None,
        )
        # The dispatcher's closed branch runs inline: the record is stamped
        # `ended` (its `poll` section is what makes it tracked) before the
        # ledger is forgotten below, so a ledger-only record ends as a stamped
        # record, never as a deleted one (issue-332, A4).
        self.dispatcher.handle(provider.closure_event(ref, closure))
        self.state.forget(ref.ref)
        summary.closures += 1
        return True

    def _candidate_sets(self) -> Tuple[List[WorkItemRef], List[WorkItemRef]]:
        """What this machine tracks, and what it has merely seen — in ref order.

        **Tracked** (issue-329): every session record whatever its status, plus
        every portable record that is armed (`control`), frozen (`graph`) or
        has a roster (`collaborators`). The active-sessions rule was the gap —
        a paused, stopped or never-here item never learned it had ended — and
        these are asked every cycle they are absent and unstamped, because
        something on the board waits on them.

        **Ledger-only** (issue-332): a record carrying `poll` and none of those
        three, with no session record — the ledger of a thread once seen. It
        puts no urgent flag on the board, and asking about it every cycle would
        cost one provider call per unlabelled open item per cycle, forever; so
        it is returned separately, for :meth:`_ledger_candidates` to put on a
        schedule. Stamped records are filtered by the callers, so after one
        question each the sets are bounded by what is still open.
        """
        tracked: Dict[str, WorkItemRef] = {}
        for session in self.registry.list_sessions():
            tracked.setdefault(session.work_item.ref, session.work_item)
        ledger_only: Dict[str, WorkItemRef] = {}
        store = self.state.store
        for ref in store.refs():
            if ref in tracked:
                continue
            try:
                item = WorkItemRef.parse(ref)
            except ValueError:
                logger.debug("not reconciling %r: not a work-item ref", ref)
                continue
            if any(
                store.section(ref, name) is not None
                for name in (CONTROL, GRAPH, COLLABORATORS, COLLABORATION_CHANNELS)
            ):
                tracked[ref] = item
            elif store.section(ref, POLL) is not None:
                ledger_only[ref] = item
        return (
            [tracked[ref] for ref in sorted(tracked)],
            [ledger_only[ref] for ref in sorted(ledger_only)],
        )

    def _ledger_candidates(
        self, ledger_only: Sequence[WorkItemRef], open_refs: set, cutoff: datetime
    ) -> List[WorkItemRef]:
        """The ledger-only records due a question this cycle, longest-absent first.

        Due means: not listed this cycle, not stamped `ended`, and the later of
        the last listing that saw it and the last check that asked about it is
        no later than ``cutoff`` — or unknown. Longest-absent first, so that
        under the per-cycle cap the likeliest-closed records are asked first
        and, once asked, dated or stamped, the head of the queue always moves.
        """
        due: List[Tuple[str, WorkItemRef]] = []
        for ref in ledger_only:
            if ref.ref in open_refs or self.closure_store.ended(ref) is not None:
                continue
            since = self.state.absent_since(ref.ref)
            when = _parse_utc(since)
            if when is not None and when > cutoff:
                continue
            due.append((since, ref))
        due.sort(key=lambda entry: (entry[0], entry[1].ref))
        return [ref for _, ref in due]

    def _resolve_owner(self, item: WorkItem) -> str:
        """Which work item's portable record holds ``item``'s poll ledger.

        One record per work item (issue-368, R10.1). An issue is its own work
        item and always owns its ledger. A **pull request** is asked two
        questions, and both are answered from a record **the-loop itself
        wrote** (issue-370, R1.1):

        1. this machine's session records — the binding
           ``the-loop sessions link-pr`` writes when the-loop opens a pull
           request, and the same resolution every event takes, so the poller and
           the dispatcher agree;
        2. the portable records — a pull request already ledgered somewhere
           keeps that owner.

        There used to be a third: the router's linkage on the listed item — the
        closing references, the ``issue-<n>`` branch convention, the closing
        keywords. It is gone. Those sources answer "whose conversation hears
        this event?", which is re-decided on every delivery and wrong only until
        the next one; ownership is a durable filing in ``portable/`` that
        nothing un-does, and filing it from metadata anyone can author is how a
        pull request the work item's owner never heard of ended up tracked
        against it. Delivery still reads them (R1.3) — this is the one place
        that no longer does.

        A pull request that answers neither is a work item **in its own right**
        — a review (issue-279), a pull request that closes no issue, or one
        the-loop did not open — and keeps a record of its own, because it *is*
        the work item (R10.3).
        """
        ref = item.ref
        if item.kind != KIND_PULL_REQUEST:
            return self.state.own(ref)
        registry = getattr(self.dispatcher, "registry", None)
        try:
            record = registry.record_owning(ref) if registry is not None else None
        except (OSError, ValueError):  # a registry fault never picks an owner
            record = None
        if record is not None and record.work_item.ref != ref:
            return self.state.own(ref, record.work_item.ref)
        try:
            ledgered = self.state.store.owner_of(ref)
        except (OSError, ValueError):
            ledgered = None
        if ledgered:
            return self.state.own(ref, ledgered)
        return self.state.own(ref)

    def _process_item(
        self, provider: PollProvider, item: WorkItem, summary: PollSummary
    ) -> None:
        refs = provider.refs(item)
        if not refs:
            return
        ref = item.ref
        # WHOSE record holds this item's ledger, decided BEFORE anything writes
        # one (issue-368, R10.2). A labelled pull request is listed as an item
        # of its own, and used to be baselined under a portable record of its
        # own — so one work item delivered by three pull requests produced four
        # records and four index entries.
        self._resolve_owner(item)
        # A listed item is open (issue-329): a closure stamp on it — the item
        # was reopened while the daemon was down, or the stamp was forged on a
        # tracked repository — is cleared before anything else reads it.
        if self.closure_store.clear_ended(ref):
            logger.info("%s is listed again; its closure stamp is cleared", ref)
            eventlog.emit("work_item.reopened", work_item=ref, source="poll")

        comments = provider.list_comments(item)
        live_ids = [c.id for c in comments if c.id]
        first_sight = not self.state.is_known(ref)
        # A pull request whose reviewers changed (issue-557): ring its quiz
        # banner. The dispatcher decides whether there is a banner to rebuild —
        # a pull request that delivers nothing, or has no code quiz, costs no
        # request — and nothing about the item's own processing changes.
        if item.kind == KIND_PULL_REQUEST and item.provider == "github":
            reviewers = str((item.raw or {}).get("reviewers") or "")
            if reviewers and self._reviewers.get(ref) != reviewers:
                self._reviewers[ref] = reviewers
                self.dispatcher.refresh_quiz_banner(ref)

        # Authorization guard (prompt-injection remediation). Who OPENED the work
        # item is evidence about exactly one thing: whether the poller may start
        # work on it by itself — a presence event spawns a session whose *subject*
        # is that item, and a listing carries the label but never who applied it,
        # so the author is the only proxy available for "a human wanted this"
        # (issue-197, decision-074). It is not evidence about a comment, which
        # carries its own author; those are judged one by one below, exactly as
        # the webhook path judges an event by its actor.
        item_authorized = self._authorized_on(item.provider, item.author)
        # An authorized user's *recorded* arming command is better evidence of the
        # same thing — it names who asked and when — so either satisfies the
        # presence gate. Only the dispatcher writes that record, and only for a
        # NAMED allowlisted actor; a later stop/pause/cleanup revokes it, because
        # `start_requested` reads the last command.
        spawn_authorized = item_authorized or self.control_store.start_requested(ref)
        if item.author and not spawn_authorized:
            logger.warning(
                "not starting %s by myself: its author %r is not in "
                "authorizedUsers, and nobody has started it. Everything else on "
                "it is still acted on — an authorized user's comment is judged "
                "by its own author, and %s starts the item",
                ref,
                item.author,
                (
                    f"commenting {self.control.keyword('start')!r} on it"
                    if self.control.enabled and self.control.keyword("start")
                    else "`the-loop sessions start`"
                ),
            )
            eventlog.emit(
                "poll.unauthorized",
                level="warning",
                work_item=ref,
                actor=item.author,
            )
        # Resolved through stored bindings (issue-172): a PR whose linkage GitHub
        # no longer reports has only its own ref here, and asking the registry
        # directly would call it session-less — so a running item would be
        # treated as first sight, its whole thread baselined away, and a second
        # session armed against the PR.
        has_session = any(self.registry.record_owning(wi) is not None for wi in refs)

        # First sight: baseline the existing thread (the spawned session reads it
        # itself, matching webhook "only events going forward"), arm the spawn,
        # and stop. Only spawn when the item is vouched for (the input fed to
        # /the-loop:work-on is that item's own body).
        #
        # Except for control commands nobody has processed yet (issue-119).
        # Baselining means "resolved, never look at this again" — true of an
        # ordinary comment, false of an instruction to the-loop that has not run.
        # Those flow through the ordinary comment path below instead, so a start
        # posted BEFORE the poller first saw the item behaves exactly like one
        # posted after it (which is all the webhook path ever sees, label and
        # comment being two deliveries). Asked unconditionally: the method's own
        # guards are per COMMENT, so who opened the item never silences an
        # authorized user's instruction (issue-197).
        if first_sight:
            pending = self._pending_control_ids(ref, comments, provider, item.provider)
            # A reviewer's `quiz-taken` already on the thread is handed on now,
            # as the same body-less signal a later one becomes, and is then
            # baselined with everything else. It is deliberately NOT added to
            # `pending`: that set decides whether this first sight may spawn,
            # and a keyword anyone can type must have no say in that.
            for comment in comments:
                if comment.id and self._is_quiz_reply(item, comment, provider):
                    self._hand_on_quiz_reply(item, refs, ref, comment)
            self.state.baseline_comments(
                ref,
                [cid for cid in live_ids if cid not in pending],
                _utcnow(),
                title=item.title,
            )
            if not pending:
                if spawn_authorized and not has_session:
                    self._try_spawn(provider, item, refs, summary)
                return
            # Fall through to the known-item path with `pending` unbaselined: it
            # forwards them (in thread order) and takes the arming decision ONCE,
            # after they have been applied — so presence and a control-triggered
            # spawn are never enqueued for the same item on the same cycle.
            logger.info(
                "%s: first sight, and %d control comment(s) on it were never "
                "processed; handling them now instead of baselining them",
                ref,
                len(pending),
            )

        # Known item. Before reading the baseline, give comments that an OLDER
        # CLI abandoned one more chance (issue-146): the reason they were
        # abandoned may be exactly what the upgrade fixed, and until they are
        # un-resolved the item stays stuck forever with no signal.
        self._maybe_rearm(ref)

        # Sort unresolved comments into candidates (authorized, non-self) to
        # forward, and dropped ones (unauthorized, or issue-64 self-marked
        # replies) which are baselined so they are never re-evaluated —
        # matching the old unconditional baseline for those.
        # A ticked quiz box (issue-488). the-loop's own comment, so the loop
        # below baselines it on first sight and never reads it again — but its
        # body is re-fetched every cycle anyway, so a tick is visible here for
        # the cost of a string check. Only a work item with a live session has
        # a gate to ring; the dispatcher dedupes by comment, body and version,
        # so an unchanged tick rings once rather than every cycle.
        # GitHub only: Jira cannot say who ticked, so its quiz asks for a reply.
        if has_session and item.provider == "github":
            for comment in comments:
                body = comment.body or ""
                if not (
                    comment.id
                    and is_quiz_comment(body)
                    and provider.comment_origin(comment) == ORIGIN_SELF
                ):
                    continue
                if not attestation_ticked(body):
                    if comment.id in self._quiz_ticked:
                        self._quiz_ticked.discard(comment.id)
                        self._quiz_untick[comment.id] = (
                            self._quiz_untick.get(comment.id, 0) + 1
                        )
                    continue
                self._quiz_ticked.add(comment.id)
                version = f"u{self._quiz_untick.get(comment.id, 0)}"
                self.dispatcher.handle(
                    quiz_attestation_event(refs, comment.id, body, version)
                )

        seen = self.state.seen_comments(ref)
        candidates = []
        narrowed: Dict[str, List[WorkItemRef]] = {}
        for comment in comments:
            if not comment.id or comment.id in seen:
                continue
            # A reviewer's `quiz-taken` (issue-557): the one keyword accepted
            # from someone who is not an authorized user, so it is recognised
            # HERE, before the allow-list below would drop the comment unread.
            # What goes on is a signal with the author's login and no body; the
            # comment itself is resolved and never becomes a candidate, so it
            # can reach no session whoever wrote it. Conversation comments only
            # — a review body is input for the session, not a keyword's place.
            if self._is_quiz_reply(item, comment, provider):
                self._hand_on_quiz_reply(item, refs, ref, comment)
                self.state.resolve_comment(ref, comment.id)
                continue
            # Two ways to be an input, one of them narrower: the
            # global allow-list, or a collaborator grant that covers THIS
            # item — its own roster, and for a pull request the roster of
            # the work item proven to deliver it. The grant buys delivery
            # and nothing else — `spawn_authorized` above and
            # `_pending_control_ids` below keep asking `is_authorized`
            # alone, so a collaborator can neither arm the item nor command
            # the daemon.
            origin = provider.comment_origin(comment)
            if item.provider == "github":
                allowed = is_authorized(comment.author, self.authorized_users)
                if not allowed:
                    # A collaborator's comment is handed on with only the refs
                    # their grant covers: an event reaches every session one of
                    # its refs resolves to.
                    covered = self.grant_scope.covered(
                        comment.author,
                        refs,
                        pull_request=ref if item.kind == KIND_PULL_REQUEST else None,
                    )
                    if covered:
                        allowed = True
                        narrowed[comment.id] = covered
            else:
                # Another tracker's comment is judged on that tracker's ids
                # (issue-475, R7) — and a collaborator roster holds GitHub logins,
                # so it grants nothing there. A relay the provider verified came
                # from its service account is the operator's words.
                allowed = origin == ORIGIN_RELAY or self._authorized_on(
                    item.provider, comment.author
                )
            if not allowed or origin == ORIGIN_SELF:
                if origin == ORIGIN_SELF:
                    self._publish("agent", ref, comment)
                else:
                    # Refused for its author, and said so. The id goes into
                    # `seenComments` on the next line, so this is the one
                    # moment an operator can learn the comment was seen and
                    # refused rather than not seen yet. Ids and the login only:
                    # the body is a stranger's text and stays out of the log.
                    eventlog.emit(
                        "poll.comment_dropped",
                        work_item=ref,
                        comment_id=comment.id,
                        actor=comment.author or "",
                        reason="unauthorized",
                        provider=item.provider,
                    )
                self.state.resolve_comment(ref, comment.id)
                continue
            if self.state.comment_attempts(ref, comment.id) == 0:
                # First sight only: a forward retried on a later cycle must not
                # re-publish the comment to every channel each time.
                self._publish("human", ref, comment)
            candidates.append(comment)
        # A genuinely-new comment (never attempted) re-arms a spawn that had been
        # given up — a new comment retriggers the item (issue-80, AC6).
        genuinely_new = any(
            self.state.comment_attempts(ref, c.id) == 0 for c in candidates
        )

        # Spawn only when there is a reason to: genuinely new activity, or a spawn
        # already in progress (attempts recorded). A dormant known item with no
        # session and no new activity must not spontaneously spawn.
        if spawn_authorized and not has_session:
            if genuinely_new:
                self.state.reset_spawn(ref)
            if genuinely_new or self.state.spawn_attempts(ref) > 0:
                self._try_spawn(provider, item, refs, summary)
        elif has_session:
            self.state.reset_spawn(ref)

        # Forwarded whoever opened the item: every candidate has already passed
        # the guards that apply to a comment — its own author is allowlisted, and
        # it is not one of the-loop's own replies (issue-197).
        for comment in candidates:
            self._process_comment(
                provider, item, comment, narrowed.get(comment.id, refs), summary
            )

        self.state.finalize(ref, live_ids, _utcnow(), title=item.title)

    def _try_spawn(
        self,
        provider: PollProvider,
        item: WorkItem,
        refs: List[WorkItemRef],
        summary: PollSummary,
    ) -> None:
        """Spawn a session for a labelled item, bounded by the retry budget.

        Called once the spawn is *armed* (first sight, new activity, or a spawn
        already in progress). Unlike the old ``first_sight or new_comments``
        guard, a failed spawn no longer suppresses later attempts: the poller
        retries each cycle until a session exists or the budget is spent, then
        logs a terminal failure and gives up until new activity re-arms it
        (issue-80).
        """
        ref = item.ref
        if self.state.spawn_gave_up(ref):
            return
        if self._awaiting_start(item):
            return
        # A prior presence still enqueued/processing? Wait — don't pile a second
        # spawn behind it, and don't count it a failure (a spawn can outlast a
        # poll cycle).
        last_did = self.state.spawn_delivery_id(ref)
        if last_did:
            status = self.dispatcher.delivery_status(last_did, refs)
            if status == "inflight":
                return
            if status == "done":  # session came up — belt and suspenders
                self._attempted.pop(last_did, None)
                self.state.reset_spawn(ref)
                return
            if status == "settled":
                # The dispatcher refused this presence on purpose (issue-270).
                # Resolved, not spent: a refusal must not accumulate toward
                # `maxRetries` and must not become a terminal `poll.spawn_failed`.
                # Reset rather than give up — the refusal says "not now", not
                # "never here", and `_try_spawn` is only reached again on
                # genuinely new activity.
                self._attempted.pop(last_did, None)
                self.state.reset_spawn(ref)
                return
        attempts = self.state.spawn_attempts(ref)
        if attempts >= self.max_retries:
            logger.error(
                "giving up spawning a session for %s after %d attempt(s); "
                "further polls ignore it until new activity arrives",
                ref,
                attempts,
            )
            eventlog.emit(
                "poll.spawn_failed",
                level="error",
                work_item=ref,
                attempts=attempts,
                will_retry=False,
            )
            self.state.mark_spawn_gave_up(ref)
            self._attempted.pop(last_did, None)  # resolved: nothing left to release
            summary.failures += 1
            return
        event = provider.presence_event(item, refs)
        self.dispatcher.handle(event)
        self.state.note_spawn_attempt(ref, event.delivery_id)
        self._attempted[event.delivery_id] = (ref, "")
        summary.spawns += 1

    def _publish(self, kind: str, ref: str, comment: Comment) -> None:
        """Hand a comment to the bus as ``comment.<kind>`` — best-effort."""
        if self.publisher is None or not comment.body:
            return
        from ..channels.envelope import has_envelope

        if has_envelope(comment.body):
            return  # the bus's own record (A10): its source channel has it
        try:
            self.publisher(kind, ref, comment.author or "", comment.body, comment.url)
        except Exception:  # noqa: BLE001 — the bus never touches ingress
            logger.exception("comment publisher raised for %s", ref)

    def _authorized_on(self, provider: str, actor: Optional[str]) -> bool:
        """``actor`` on the allow-list of ``provider``'s tracker (issue-475, R7).

        GitHub: :func:`is_authorized` over this poller's logins, as before. Any
        other provider: the exact id on that channel of the dispatcher's
        principals — a missing actor is unauthorized there.
        """
        if provider == "github":
            return is_authorized(actor, self.authorized_users)
        principals = getattr(getattr(self.dispatcher, "config", None), "principals", [])
        return is_authorized_on(provider, actor, principals or [])

    def _is_quiz_reply(
        self, item: WorkItem, comment: Comment, provider: PollProvider
    ) -> bool:
        """Is this comment a reviewer's open `quiz-taken` keyword?

        A GitHub conversation comment — a review body is input for a session,
        not a keyword's place — that is not the-loop's own and is exactly the
        keyword. Who wrote it is deliberately not asked: this is the one keyword
        that needs no authorization.
        """
        return bool(
            item.provider == "github"
            and (comment.raw or {}).get("kind", "conversation") == "conversation"
            and provider.comment_origin(comment) != ORIGIN_SELF
            and open_command(comment.body, self.control)
        )

    def _hand_on_quiz_reply(
        self, item: WorkItem, refs: Sequence[WorkItemRef], ref: str, comment: Comment
    ) -> None:
        """Give the dispatcher one reply as a signal: who and where, no text."""
        self.dispatcher.handle(
            quiz_taken_event(
                list(refs),
                WorkItemRef.parse(ref),
                comment.id,
                comment.author,
                SOURCE_POLL,
                item.kind == KIND_PULL_REQUEST,
            )
        )

    def _pending_control_ids(
        self,
        ref: str,
        comments: Sequence[Comment],
        provider: Optional[PollProvider] = None,
        provider_name: str = "github",
    ) -> set:
        """Ids of comments carrying a control command nobody has processed (issue-119).

        The poller's *only* job here is to decide which comments are still
        unresolved; what a command means, who may issue it and what it does stay
        where they belong — :meth:`Dispatcher.handle`, which re-checks for a
        **named** authorized actor, refuses a start on an unarmed item, and is
        the single writer of the :class:`ControlStore`. So this returns comment
        ids and nothing else: no control state is recorded here, no spawn is
        triggered here, and no text from a body escapes this method.

        A comment qualifies only when it passes the very guards the known-item
        forward path applies to any candidate — authorized author (an empty
        allowlist authorizes nobody), not the-loop's own self-marked body — and
        carries an **unambiguous** command. An ambiguous body (two conflicting
        keywords) is left to the baseline: it carries no command to catch up
        on, and like any other conversation that predates first sight it is
        not replayed (issue-498 routes it as conversation only when it is
        new). ``control.enabled: false`` yields no commands at all, i.e. the
        pre-issue-119 behaviour verbatim.

        A work item that **already has a control record** is skipped entirely:
        the record is the-loop's own durable answer to "has this been
        processed?", so re-reading the thread could only replay commands it has
        already acted on — e.g. re-applying a `stop` that a later
        `the-loop sessions start` (whose comment is self-marked, hence invisible
        here) has since superseded. This makes a first sight able to *bootstrap*
        control state, never to overwrite it.
        """
        if self.control_store.get(ref) is not None:
            return set()
        control = self.control
        pending = set()
        for comment in comments:
            if not comment.id:
                continue
            origin = (
                provider.comment_origin(comment)
                if provider is not None
                else (ORIGIN_SELF if is_self_authored(comment.body) else "")
            )
            if origin != ORIGIN_RELAY and not self._authorized_on(
                provider_name, comment.author
            ):
                continue
            if origin == ORIGIN_SELF:
                continue
            if parse_command(comment.body, control).command:
                pending.add(comment.id)
        return pending

    def _awaiting_start(self, item: WorkItem) -> bool:
        """Whether this item is labelled but nobody has started it (issue-106).

        A presence event for such an item would be refused by the dispatcher —
        correctly — but the poller has no way to tell a *refusal* from a
        *failure*, so it would retry it every cycle until the issue-80 budget is
        spent and then log a terminal `poll.spawn_failed`. Every labelled,
        unstarted item in the operator's repos would produce that noise.

        So the poller simply does not arm presence while a start is missing. The
        start command still gets through: it arrives as an ordinary comment
        event, which the dispatcher executes (and spawns from) on its own path —
        including a start that was already on the thread the first time the item
        was seen, which :meth:`_pending_control_ids` keeps out of the first-sight
        baseline for exactly this reason (issue-119).
        """
        control = self.control
        if not (control.enabled and control.require_start_command):
            return False
        if self.control_store.start_requested(item.ref):
            return False
        logger.debug(
            "%s is labelled but not started; not arming a spawn (comment %r on "
            "it, or run `the-loop sessions start`, to begin)",
            item.ref,
            control.keyword("start"),
        )
        return True

    def _maybe_rearm(self, ref: str) -> None:
        """Once per run per item: re-arm comments an older CLI gave up on.

        A give-up is a statement about a *failing* environment ("three attempts,
        this is not working"); a new CLI version is the one event that can
        invalidate it. :meth:`PollState.rearm_gave_up_comments` owns that gate and
        returns nothing when the running version is the one that gave up, so this
        is a no-op on every ordinary cycle — including repeated `poll --once`
        runs, which must not re-forward abandoned comments every minute.
        """
        if ref in self._rearm_considered:
            return
        self._rearm_considered.add(ref)
        rearmed = self.state.rearm_gave_up_comments(ref)
        if not rearmed:
            return
        logger.info(
            "%s: %d comment(s) were abandoned by an earlier the-loop version; "
            "re-arming them with a fresh retry budget (the-loop %s)",
            ref,
            len(rearmed),
            __version__,
        )
        eventlog.emit(
            "poll.rearmed",
            work_item=ref,
            comments=rearmed,
            version=__version__,
        )

    def _process_comment(
        self,
        provider: PollProvider,
        item: WorkItem,
        comment: Comment,
        refs: List[WorkItemRef],
        summary: PollSummary,
    ) -> None:
        """Forward a comment to its session with bounded retries (issue-80).

        Observes the async dispatch outcome via the dispatcher's durable dedup
        state instead of guessing at enqueue time: a delivered comment is
        baselined, an in-flight one is left to finish, and only a genuinely
        failed one spends a retry — giving up (with an audit log) after the
        budget is exhausted so later polls ignore it.
        """
        ref = item.ref
        event = provider.comment_event(item, comment, refs)
        status = self.dispatcher.delivery_status(event.delivery_id, refs)
        if status == "done":
            self._attempted.pop(event.delivery_id, None)
            self.state.resolve_comment(ref, comment.id)
            return
        if status == "settled":
            # Settled on an earlier cycle, or by a worker after this cycle
            # recorded an attempt (a session paused between enqueue and
            # dispatch). Either way the retry counter must not be left standing.
            self._settle_comment(
                ref,
                comment,
                self.dispatcher.delivery_outcome(event.delivery_id),
                event.delivery_id,
            )
            return
        if status == "inflight":
            return
        attempts = self.state.comment_attempts(ref, comment.id)
        if attempts >= self.max_retries:
            logger.error(
                "giving up forwarding comment %s on %s after %d attempt(s); "
                "further polls ignore it",
                comment.id,
                ref,
                attempts,
            )
            eventlog.emit(
                "poll.comment_failed",
                level="error",
                work_item=ref,
                comment_id=comment.id,
                actor=comment.author,
                attempts=attempts,
                will_retry=False,
            )
            self.state.resolve_comment(ref, comment.id, gave_up=True)
            self._attempted.pop(event.delivery_id, None)  # resolved, one way or another
            summary.failures += 1
            # The ledger is written FIRST, on purpose (issue-240): a slow or
            # hanging `gh` must never sit between "we gave up" and "it is
            # recorded", or a process killed in that window would retry a comment
            # it had already announced as abandoned.
            self._report_giveup(item, comment, attempts)
            return
        self.dispatcher.handle(event)
        outcome = self.dispatcher.delivery_outcome(event.delivery_id)
        if outcome:
            # Settled by the very call above — the item is not started, its
            # session is paused, or the comment WAS a control command. Resolved
            # here, before any attempt is recorded, so the ledger never claims a
            # pending retry for a delivery nobody is attempting (issue-270).
            self._settle_comment(ref, comment, outcome, event.delivery_id)
            return
        attempt = self.state.note_comment_attempt(ref, comment.id)
        self._attempted[event.delivery_id] = (ref, comment.id)
        eventlog.emit(
            "poll.comment_forwarded",
            work_item=ref,
            comment_id=comment.id,
            actor=comment.author,
            attempt=attempt,
        )
        summary.comments_forwarded += 1

    def _settle_comment(
        self, ref: str, comment: Comment, outcome: str, delivery_id: str
    ) -> None:
        """Resolve a comment the dispatcher is finished with (issue-270).

        Baselined — **not** abandoned. The difference is `gaveUp`, which records
        the CLI version that gave up so a later one can re-arm the comment
        (issue-146): a give-up is a statement about a *failing environment*, and
        an upgrade can invalidate it. A settlement is a decision, and re-arming a
        decision would re-forward the comment after the next upgrade — replay
        semantics nobody asked for, on a schedule nobody chose (the owner's call
        on the ticket was that the session re-reads the thread instead).

        `outcome` is the dispatcher's own literal and is recorded, not branched
        on: which suppressions and consumptions exist is the dispatcher's
        vocabulary, not the poller's.
        """
        self._attempted.pop(delivery_id, None)
        self.state.resolve_comment(ref, comment.id)
        logger.info(
            "%s: comment %s was not delivered as an event (%s); baselining it — "
            "nothing is replayed, and a session reads the thread itself",
            ref,
            comment.id,
            outcome,
        )
        eventlog.emit(
            "poll.comment_settled",
            work_item=ref,
            comment_id=comment.id,
            actor=comment.author,
            outcome=outcome,
            will_retry=False,
        )

    def _report_giveup(
        self, work_item: WorkItem, comment: Comment, attempts: int
    ) -> None:
        """Tell the ticket that ``comment`` was abandoned (issue-240).

        Best-effort in one direction only: it can fail to appear, and it can
        never change what the ledger already recorded — the caller writes the
        give-up before calling this, and every failure here is swallowed. A
        notice must not end a poll cycle.

        Posted **once** per abandoned comment, which follows from the caller's
        control flow rather than from bookkeeping here: the give-up baselines the
        comment id, so no later cycle reaches this branch for it again.

        Addressed to the **polled item**, not to ``refs[0]``: a PR's refs lead
        with the issue it is linked to (issue-93), which is the right target for
        *routing* the event and the wrong one for *answering* a comment — the
        human wrote it on the PR, and that is where they will look for the reply.
        """
        item = WorkItemRef(
            provider=work_item.provider,
            owner=work_item.owner,
            repo=work_item.repo,
            number=work_item.number,
            host=work_item.host,
        )
        try:
            ok, error = post_issue_comment(
                item,
                giveup_notice(
                    ref=item.ref,
                    comment_id=comment.id,
                    comment_url=comment.url,
                    attempts=attempts,
                ),
                api=self.dispatcher.config.announce.github,
                client=self._comment_client,
            )
        except Exception as exc:  # noqa: BLE001 — a notice never ends a cycle
            logger.warning(
                "could not report the abandoned comment %s on %s: %s",
                comment.id,
                item.ref,
                exc,
            )
            eventlog.emit(
                "poll.giveup_report_failed",
                level="warning",
                work_item=item.ref,
                comment_id=comment.id,
                error=str(exc),
            )
            return
        if ok:
            eventlog.emit(
                "poll.giveup_reported",
                work_item=item.ref,
                comment_id=comment.id,
                attempts=attempts,
            )
            return
        if error.startswith("no GitHub token"):
            # One warning per process, then silence — a machine without a token
            # would otherwise log this on every give-up.
            if not self._warned_missing_token:
                self._warned_missing_token = True
                logger.warning("%s — abandoned comments cannot be reported", error)
        elif "is not a GitHub one" in error or "unusable repo coordinates" in error:
            # A Jira (or other) provider has no GitHub endpoint. Not an error.
            logger.debug("%s; not reporting the abandoned comment", error)
        else:
            logger.warning(
                "could not report the abandoned comment %s on %s: %s",
                comment.id,
                item.ref,
                error,
            )
        eventlog.emit(
            "poll.giveup_report_failed",
            level="warning",
            work_item=item.ref,
            comment_id=comment.id,
            error=error,
        )

    # -- shutdown (issue-159) ---------------------------------------------------

    def release_abandoned(self, delivery_ids: Sequence[str]) -> int:
        """Hand back the retry budget of events that died queued at shutdown.

        The poller records an attempt when it *enqueues* an event and reads the
        outcome on a later cycle (issue-80). A shutdown drains what it can and
        the process then exits, so anything left in the dispatcher's queues was
        counted as an attempt but never delivered — and with
        ``polling.maxRetries`` at its default, three restarts would permanently
        abandon a comment nothing ever tried to deliver (the give-up is
        version-gated, issue-146, so nothing re-arms it until an upgrade).

        Takes the delivery ids :meth:`Dispatcher.stop` reports as abandoned,
        keeps the ones *this* process spent an attempt on, and un-counts them.
        The events stay **unresolved** — no baseline is written — so the next
        start rediscovers them with the budget it started with. Returns how many
        were released, for the log line.
        """
        released = 0
        for delivery_id in delivery_ids or ():
            entry = self._attempted.pop(delivery_id, None)
            if entry is None:
                continue
            ref, comment_id = entry
            if comment_id:
                self.state.release_comment_attempt(ref, comment_id)
            else:
                self.state.release_spawn_attempt(ref)
            released += 1
        if released:
            logger.info(
                "shutdown: %d dispatch(es) were still queued and never "
                "delivered; their retry attempts were returned so the next "
                "start retries them with a full budget",
                released,
            )
            eventlog.emit("poll.attempts_released", released=released)
        self.state.save()
        return released

    # -- hot reload -------------------------------------------------------------

    def _maybe_reload(self) -> None:
        """Swap in a fresh plan if the config file changed since last cycle."""
        if self.reloader is None:
            return
        plan = self.reloader.poll_for_change()
        if plan is None:
            return
        self.providers = plan.providers
        self.config.interval_seconds = plan.interval_seconds
        self.config.ci = plan.ci
        logger.info(
            "hot-reloaded polling: %d source(s), interval=%ss",
            len(plan.providers),
            plan.interval_seconds,
        )
        eventlog.emit(
            "config.reloaded",
            detail=(
                f"polling: {len(plan.providers)} source(s), "
                f"interval={plan.interval_seconds}s"
            ),
        )

    # -- run loop ---------------------------------------------------------------

    def run(
        self,
        once: bool = False,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        """Poll forever (or once), waking early when ``stop_event`` is set.

        The config file is re-checked before every cycle (hot reload): edits to
        ``polling.sources`` / ``intervalSeconds`` take effect on the next cycle
        with no restart.

        The event is passed *into* the cycle as well as checked around it
        (issue-159), so a stop is honoured within one work item rather than
        within one cycle.
        """
        stop_event = stop_event or threading.Event()
        while not stop_event.is_set():
            self._maybe_reload()
            try:
                self.poll_once(stop_event)
            except Exception:  # noqa: BLE001 — one bad cycle must not kill the loop
                logger.exception("poll cycle raised; continuing")
            if once:
                return
            stop_event.wait(self.config.interval_seconds)
