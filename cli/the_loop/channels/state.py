"""Thread bindings, per-work-item conversations, read cursors and the questions
the-loop is still waiting on — one JSON file per channel type (issue-245 D4,
issue-312, issue-349).

Local, not portable: a binding is a handle into one deployment's conversation
(a Slack thread this machine's bot started), and the cursor records what THIS
deployment already mirrored and delivered — carried elsewhere it would suppress
replies the other machine never processed, or double-process the ones it did.
Registered in :data:`the_loop.state.GENERATED_PATHS` and documented in
``docs/cli/state.md`` like every other generated file.

Three maps since issue-312. ``threads`` (thread ts → work item, channel) is the
**reader's** map — the poll transport iterates it, the socket transport looks a
``thread_ts`` up in it. ``conversations`` (work item → channel, thread, opened,
origin, permalink) is the **writer's** answer to "where does this work item's
next message go": keyed by work item, so one work item has one thread by
construction, and a file written before issue-312 (threads only) is backfilled
from its newest binding on load. ``cursors`` is unchanged.

A fourth map since issue-349: ``pending`` (message ts -> the question the-loop asked
about it). It is the one piece of state a kickoff has ever needed -- a member's
top-level message, held while they are asked **which repository** it goes in, so a
pick can finish opening it. Unlike the other three it is **transient by
construction**: a record is invisible past :data:`PENDING_TTL_SECONDS`, the map is
capped at :data:`PENDING_CAP`, and an answered record is *claimed* (popped under the
lock) before the issue is created, which is what makes two presses open one issue.

Every mutation is a read-modify-write, and four writers share the file — the
agent's session (``the-loop ask``, the graph's ``notify`` hook), the two daemons'
ingress and the poll watcher's thread — so the critical section is
:meth:`ChannelState.locked`: an exclusive ``flock`` on a **sibling** lock file
(a lock on the state file itself would be released by the atomic ``os.replace``
that writes it). Without ``flock`` the section runs unlocked, once logged.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import (
    Any,
    Callable,
    ClassVar,
    Dict,
    Iterator,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
    Union,
)

from .. import runlock

logger = logging.getLogger("the-loop.channels")

__all__ = [
    "CONVERSATION_ORIGINS",
    "DELIVERY_CAP",
    "LISTEN_MODES",
    "PENDING_CAP",
    "PENDING_TTL_SECONDS",
    "ROOM_MODE",
    "SNAPSHOT_CAP",
    "SUBJECT_CAP",
    "THREAD_CAP",
    "ChannelState",
    "ChannelStores",
    "canonical",
    "identity",
]

#: A conversation's ``mode`` when it is a whole channel rather than a thread
#: (issue-378): the work item was declared into a room of its own, so every
#: update is a top-level message there. Absent on every thread record.
ROOM_MODE = "channel"

#: How many conversations one channel file remembers. Past the cap the OLDEST
#: binding is dropped: an unmapped thread is inert (the pipeline drops its
#: replies as ``unmapped``), so forgetting an old conversation only means the
#: bot stops listening to it — never that it mis-attributes a reply.
THREAD_CAP = 200

#: How a conversation came to be bound: the-loop opened a root for an event;
#: a member's top-level message became the work item (``work-item.create``);
#: the binding predates issue-312 and was derived from the thread map;
#: the-loop opened the root when the work item **started** (issue-317) — before
#: any event, on the dispatcher's spawn path; or the work item was **declared**
#: into a collaboration channel after its conversation had started somewhere
#: else, so the root was re-opened there (issue-375).
CONVERSATION_ORIGINS: Tuple[str, ...] = (
    "event",
    "kickoff",
    "legacy",
    "start",
    "declared",
)

#: How long an unanswered kickoff question stays answerable (issue-349 R3.2).
#: A day is phone-shaped: long enough to answer in the morning, short enough that
#: the answer still refers to a message right above it in the thread.
PENDING_TTL_SECONDS = 24 * 60 * 60

#: How many outstanding questions one channel file remembers (R3.3). Smaller than
#: :data:`THREAD_CAP` on purpose — a question is transient, a binding is not — and
#: past it the OLDEST goes, so a burst of new questions can never bury a fresh one.
PENDING_CAP = 50

#: How many thread snapshots one channel file remembers (issue-389 R4.4): the
#: newest ts `record-context` recorded per thread, so a second one appends
#: only what is new. Past the cap the OLDEST goes — forgetting one only means
#: the next `record-context` on that thread records it whole again.
SNAPSHOT_CAP = 200

#: How many room messages are remembered as being about a pull request.
#: Past it the oldest goes, and a reply under that message is
#: attributed to the room's work item, as every such reply was before.
SUBJECT_CAP = 200

#: How many work items' room-delivery memory one channel file keeps (issue-393
#: B2). Past the cap the OLDEST goes — forgetting one only degrades that item's
#: room to classic delivery (post everything), never to silence.
DELIVERY_CAP = 200

#: How many events' posted messages one work item's delivery memory keeps
#: (issue-549): the top message and long-form part timestamps per event id, so
#: a replay posts only what is missing. Past the cap the OLDEST goes — an event
#: that old is long out of the outbox's replay window.
POSTED_CAP = 50

#: How many changes one work item's recap record keeps (issue-549 R9): the
#: newest; the recap line names at most a handful of them anyway.
CHANGES_CAP = 30

#: How many announced waits one work item's memory keeps (issue-549 R7.3).
WAITS_CAP = 50

#: What a declared room hears (issue-389, decision-133 D1): only a message that
#: mentions the bot (``mentions``, the default), or every message (``all``, an
#: authorized user's switch). Read off the declaration; anything else is
#: ``mentions``, the quieter mode.
LISTEN_MODES: Tuple[str, ...] = ("mentions", "all")

_LOCK_WARNED = False


def canonical(work_item: str) -> str:
    """``work_item`` as :class:`WorkItemRef` spells it — so ``github:o/r#7`` and
    ``github:github.com/o/r#7`` are one conversation (issue-312 R1.3). A string
    that is not a work-item ref (a standing session's) is its own key."""
    from ..sessions import WorkItemRef

    try:
        return WorkItemRef.parse(work_item).ref
    except ValueError:
        return work_item


def identity(work_item: str) -> str:
    """The key two spellings of one work item share (issue-549 R11.2): the ref
    with the GitHub owner and repository case-folded, everything else exact
    (:func:`the_loop.graph.refs.identity_key`). Lookups compare by it; records
    keep the spelling they were written under."""
    from ..graph.refs import identity_key

    return identity_key(canonical(work_item))


#: Set on a conversation record that differs from another only in the case of
#: its owner/repo, once a write has merged the two (issue-549 R11.3): the record
#: stays readable, and its thread stays attributed, but it is never chosen as
#: the place the next message goes while the record it names exists.
MERGED_INTO = "mergedInto"


def _is_work_item(key: str) -> bool:
    """Whether ``key`` names a work item — as opposed to a standing session.

    A standing session (``standing:<name>``) belongs to no work item: it has no
    portable record to hold its binding and no ticket anywhere, so its thread
    binding and its cursor stay in this machine's channel file, beside the
    per-channel kickoff cursors. Everything the-loop tracks per work item goes
    to that work item's records (issue-368).
    """
    from ..sessions import WorkItemRef

    try:
        WorkItemRef.parse(key)
    except ValueError:
        return False
    return True


def _now() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


@dataclass
class ChannelStores:
    """Where a work item's channel facts live **outside** this file (issue-368).

    Two of the four maps below are not this file's to keep:

    * a **binding** — which thread carries which work item's conversation — is a
      remote entity the-loop created. It is true whoever runs the daemon, so it
      belongs in that work item's portable record; the machine that opened the
      thread must not be the only one that knows, or a second machine opens a
      second root and drops replies in the first as ``unmapped``. It stays in
      the OPERATOR's record rather than the work item's repository because a
      channel id, a thread ts and a workspace permalink are the operator's
      workspace's, not the repository's;
    * a **cursor** — the last reply THIS deployment mirrored — is a statement
      about this machine, so it sits with the handles in the session record.

    What stays in the file is what belongs to no work item: the per-channel
    kickoff cursors and the pending questions.

    ``None`` anywhere a :class:`ChannelStores` is expected means "no stores" —
    the file answers for everything, which is what a test with a bare path and
    every pre-issue-368 deployment get.
    """

    channel: str
    portable_dir: str
    registry_dir: str

    @classmethod
    def beside(
        cls, state_path: Union[str, Path], channel: str = "slack"
    ) -> "ChannelStores":
        """The stores under the same ``state.root`` as ``<root>/channels/<c>.json``.

        The layout is one root with three directories (decision-046), so the
        channel file's grandparent *is* that root. Derived rather than passed so
        every construction site of a channel keeps its one argument.
        """
        root = Path(state_path).parent.parent
        return cls(
            channel=channel,
            portable_dir=str(root / "portable"),
            registry_dir=str(root / "local"),
        )

    # -- bindings, in the operator's portable records --------------------------

    def _store(self):
        from ..workitem import WorkItemStore

        return WorkItemStore(self.portable_dir)

    def bindings(self) -> Dict[str, Dict[str, str]]:
        """``{work item: {channel, thread, opened, origin, permalink}}``.

        Read from every portable record that carries one. A record without a
        binding for this channel contributes nothing, and an unreadable
        directory answers ``{}`` — a channel that cannot find its bindings
        drops replies as ``unmapped``, which is what it already did for an
        unknown thread.
        """
        found: Dict[str, Dict[str, str]] = {}
        try:
            store = self._store()
            for _, record in store._records():  # noqa: SLF001 — same package's store
                entry = (record.get("channels") or {}).get(self.channel)
                if isinstance(entry, dict) and (entry.get("thread") or _is_room(entry)):
                    found[str(record["ref"])] = {
                        str(k): str(v) for k, v in entry.items()
                    }
        except (OSError, ValueError, KeyError) as exc:
            logger.warning("could not read the channel bindings: %s", exc)
        return found

    def write_binding(self, work_item: str, record: Dict[str, str]) -> None:
        """Record (or replace) ``work_item``'s conversation on this channel."""
        try:
            store = self._store()
            channels = dict(store.section(work_item, "channels") or {})
            channels[self.channel] = dict(record)
            store.write_section(work_item, "channels", channels)
        except (OSError, ValueError) as exc:
            logger.warning("could not record %s's channel binding: %s", work_item, exc)

    def drop_binding(self, work_item: str) -> None:
        """Forget ``work_item``'s conversation on this channel."""
        try:
            store = self._store()
            channels = dict(store.section(work_item, "channels") or {})
            if channels.pop(self.channel, None) is None:
                return
            store.write_section(work_item, "channels", channels or None)
        except (OSError, ValueError) as exc:
            logger.warning("could not drop %s's channel binding: %s", work_item, exc)

    # -- declarations, in the same portable records (issue-375) ----------------

    def _declarations(self):
        from ..workchannels import CollaborationChannelStore

        return CollaborationChannelStore(self.portable_dir)

    def declared(self, work_item: str) -> str:
        """The channel ``work_item`` was DECLARED to live in, or ``""``.

        The difference from :meth:`bindings` is the difference the feature turns
        on: a binding says where this work item's conversation *is*, a
        declaration says where it *belongs*. When the two disagree the channel
        moves the conversation; when there is no declaration the operator's
        central channel answers, exactly as it did before issue-375.
        """
        if not work_item:
            return ""
        try:
            declarations = self._declarations()
            record = declarations.for_type(work_item, self.channel)
            if record is None:
                # Declared under another casing of the owner/repo (issue-549
                # R11.2): the same work item, so the same room.
                for spelled in self._other_spellings(work_item):
                    record = declarations.for_type(spelled, self.channel)
                    if record is not None:
                        break
        except (OSError, ValueError) as exc:
            logger.debug("could not read %s's declared channel: %s", work_item, exc)
            return ""
        return record.target if record else ""

    def room_owner(self, work_item: str, proof: Optional[Any] = None) -> str:
        """The ref whose declared room ``work_item``'s events belong in:
        itself, or the work item proven to deliver it when that one declared a
        room and it did not.

        ``proof`` confirms a candidate the session registry names
        (:mod:`roomowner`); without one nothing is proven and the answer is the
        ref itself. The records are read only when some work item declared a
        room at all, so an instance without rooms pays nothing and answers as
        before.
        """
        if not work_item or proof is None or self.declared(work_item):
            return work_item
        if not self.declared_targets():
            return work_item
        from . import roomowner

        return roomowner.room_owner(
            work_item,
            declared=self.declared,
            bound=lambda ref: roomowner.proven_owner(ref, self.registry_dir, proof),
        )

    def _other_spellings(self, work_item: str) -> List[str]:
        """The refs of portable records that name ``work_item`` under another
        casing of its owner/repo, in file order (issue-549 R11.2)."""
        wanted = identity(work_item)
        written = canonical(work_item)
        return [
            ref
            for ref in self._store().refs()
            if ref != written and identity(ref) == wanted
        ]

    def declared_work_item(self, target: str) -> str:
        """The work item that declared ``target`` — ``""`` when none did.

        The reverse lookup the ingress reads to decide whose conversation a room
        is. A target two work items claim answers ``""``: see
        :meth:`the_loop.workchannels.CollaborationChannelStore.declared_by`.
        """
        if not target:
            return ""
        try:
            return self._declarations().declared_by(f"{self.channel}@{target}")
        except (OSError, ValueError) as exc:
            logger.debug("could not read the declaration for %s: %s", target, exc)
            return ""

    def listen_mode(self, target: str) -> str:
        """What the room ``target`` hears (issue-389 R2): ``all`` when its
        declaration says so, else ``mentions`` — for an undeclared channel too,
        since the mention rule is the default everywhere."""
        work_item = self.declared_work_item(target)
        if not work_item:
            return "mentions"
        try:
            record = self._declarations().for_type(work_item, self.channel)
        except (OSError, ValueError) as exc:
            logger.debug("could not read %s's listen mode: %s", target, exc)
            return "mentions"
        mode = str(getattr(record, "listen", "") or "") if record else ""
        return mode if mode in LISTEN_MODES else "mentions"

    def declared_targets(self) -> Dict[str, str]:
        """``{target: work item}`` for every declared channel of this type."""
        try:
            return self._declarations().targets(self.channel)
        except (OSError, ValueError) as exc:
            logger.debug("could not read the channel declarations: %s", exc)
            return {}

    # -- cursors, in this machine's session records ----------------------------

    def _registry(self):
        from ..sessions import SessionRegistry

        return SessionRegistry(self.registry_dir)

    def cursor(self, work_item: str, thread: str) -> str:
        """What this machine has already mirrored in ``thread``, or ``""``."""
        if not work_item:
            return ""
        try:
            return self._registry().cursor(work_item, self.channel, thread)
        except (OSError, ValueError) as exc:
            logger.debug("could not read %s's read cursor: %s", work_item, exc)
            return ""

    def advance(self, work_item: str, thread: str, ts: str) -> bool:
        """Record that ``thread`` is mirrored up to ``ts`` on this machine."""
        if not work_item:
            return False
        try:
            return self._registry().advance_cursor(work_item, self.channel, thread, ts)
        except (OSError, ValueError) as exc:
            logger.debug("could not advance %s's read cursor: %s", work_item, exc)
            return False


@dataclass
class ChannelState:
    #: Set by the gateway client (issue-496): ``(provider, key, work_item)`` for every
    #: thread bound to a work item. ``None`` publishes nothing.
    publisher: ClassVar[Optional[Callable[[str, str, str], None]]] = None
    """The bindings (thread → work item), the conversations (work item → thread),
    the cursors (thread → last-seen ts) and the pending questions (message ts →
    the kickoff the-loop is waiting on an answer for)."""

    threads: Dict[str, Dict[str, str]] = field(default_factory=dict)
    cursors: Dict[str, str] = field(default_factory=dict)
    conversations: Dict[str, Dict[str, str]] = field(default_factory=dict)
    #: Unanswered kickoff questions (issue-349): message ts → ``{channel, author,
    #: text, options, asked}``. Insertion-ordered, so the cap drops the oldest.
    pending: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    #: Thread snapshots `record-context` recorded (issue-389): ``<channel>:<thread
    #: ts>`` → ``{workItem, last, count, at}``. Insertion-ordered; the cap drops
    #: the oldest. Local like the cursors — what THIS deployment recorded.
    snapshots: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    #: The delivery memory (issue-393 B2; every conversation since issue-549):
    #: work item → ``{lastNode, lastEvent, progressTs{phase}, gateTs{node},
    #: gateMessage{node: {channel, text, url}},
    #: phaseSelectionTs, posted{eventId: {channel, top, parts[]}},
    #: status{channel, ts, emoji}, announced{wait: at}, lastHuman, recapAt,
    #: changes[{at, kind, value}]}`` — what THIS
    #: deployment has already shown in the room, so RoomPolicy can collapse a
    #: transition, suppress a gate's duplicate announcements, edit a phase's
    #: progress message in place, and thread an acknowledgement under the message
    #: it answers. Local like the cursors and transient by nature: a file written
    #: before B2 loads it as an empty map (never a crash), and a lost record
    #: degrades delivery to classic (post everything, top-level), never to
    #: silence. Insertion-ordered; the cap drops the oldest.
    delivery: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    #: Room messages that are about a pull request rather than the room's own
    #: work item: ``<channel>:<message ts>`` → ``{workItem}``. In a
    #: declared room a bound pull request's event is a top-level message in its
    #: work item's conversation, so this is the only record of which pull
    #: request a reply in that message's thread is about. Local and transient
    #: like the delivery memory: a file without the key loads it empty, and a
    #: lost entry sends the reply to the room's work item. Insertion-ordered;
    #: the cap drops the oldest.
    subjects: Dict[str, Dict[str, str]] = field(default_factory=dict)
    #: True when :meth:`load` derived a conversation from a pre-issue-312 file —
    #: the next writer saves so the file converges on the keyed shape (R3.4).
    backfilled: bool = field(default=False, repr=False, compare=False)
    #: Where the bindings and the cursors actually live (issue-368). ``None``
    #: keeps everything in the file, which is the pre-issue-368 behaviour and
    #: what a bare path still gets.
    stores: Optional[ChannelStores] = field(default=None, repr=False, compare=False)
    #: Work items whose binding this instance changed, and threads whose cursor
    #: it advanced — so a save writes the two records it touched rather than
    #: every record it read.
    _dirty_bindings: set = field(default_factory=set, repr=False, compare=False)
    _dirty_cursors: set = field(default_factory=set, repr=False, compare=False)
    #: Threads whose cursor this file keeps because no session record on this
    #: machine can hold it. Seeded from what the file already carries, so a
    #: cursor written before issue-368 is honoured until its work item has a
    #: session record to move it into.
    _file_cursors: set = field(default_factory=set, repr=False, compare=False)

    @classmethod
    def load(
        cls, path: Union[str, Path], stores: Optional[ChannelStores] = None
    ) -> "ChannelState":
        """The state at ``path`` — empty on a missing or unreadable file.

        Corrupt state resolves to empty rather than raising: the cost is
        re-reading a thread from its root (the marker and the cursor default
        make that harmless), while a crash here would take the daemon with it.
        A pre-issue-312 file (no ``conversations``) is backfilled: each work
        item's conversation is its **newest** binding, marked ``legacy``.
        """
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # An absent or corrupt file is empty, not store-less: the bindings
            # are not in this file any more, and a first run has no file at all.
            return cls(stores=stores)._with_bindings()
        if not isinstance(raw, dict):
            return cls(stores=stores)._with_bindings()
        threads = raw.get("threads")
        cursors = raw.get("cursors")
        conversations = raw.get("conversations")
        # A file written before issue-349 has no `pending` key: it loads as an
        # empty map and is written back with the key by the next writer. No
        # migration, no version — a question nobody asked is simply not pending.
        pending = raw.get("pending")
        snapshots = raw.get("snapshots")
        # A file written before issue-393 has no `delivery` key: empty map, same
        # as `pending`/`snapshots` before it. A lost or absent record just means
        # RoomPolicy has no memory for that item and falls back to classic.
        delivery = raw.get("delivery")
        subjects = raw.get("subjects")
        state = cls(
            threads={
                str(ts): {str(k): str(v) for k, v in info.items()}
                for ts, info in (threads or {}).items()
                if isinstance(info, dict)
            },
            cursors={str(ts): str(cur) for ts, cur in (cursors or {}).items()},
            conversations={
                str(item): {str(k): str(v) for k, v in info.items()}
                for item, info in (conversations or {}).items()
                if isinstance(info, dict) and info.get("thread")
            },
            pending={
                str(ts): _pending_record(info)
                for ts, info in (pending or {}).items()
                if isinstance(info, dict) and info.get("asked")
            },
            # A file written before issue-389 has no `snapshots` key: it loads
            # as an empty map, exactly as `pending` did before issue-349.
            snapshots={
                str(key): _snapshot_record(info)
                for key, info in (snapshots or {}).items()
                if isinstance(info, dict) and info.get("last")
            },
            delivery={
                str(item): _delivery_record(info)
                for item, info in (delivery or {}).items()
                if isinstance(info, dict)
            },
            subjects={
                str(key): {"workItem": str(info.get("workItem"))}
                for key, info in (subjects or {}).items()
                if isinstance(info, dict) and info.get("workItem")
            },
            stores=stores,
        )
        for ts, info in state.threads.items():  # oldest → newest: newest wins
            work_item = info.get("workItem") or ""
            if not work_item:
                continue
            known = state.conversations.get(work_item)
            if known is None or known.get("origin") == "legacy":
                if known is None:
                    state.backfilled = True
                state.conversations[work_item] = _record(
                    ts, info.get("channel", ""), origin="legacy"
                )
        state._file_cursors = {
            key for key in state.cursors if not key.startswith("channel:")
        }
        return state._with_bindings()

    def save(self, path: Union[str, Path]) -> None:
        """Atomic write (tmp + rename), directories created on demand.

        With :class:`ChannelStores` the two maps that are not this file's are
        written where they belong first — a changed binding into its work
        item's portable record, an advanced cursor into its session record —
        and this file keeps only what belongs to no work item: the per-channel
        kickoff cursors and the pending questions (issue-368). Only what THIS
        instance changed is written out, so a save costs the records it touched
        rather than every record it read.
        """
        self._flush_stores()
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._file_payload(), indent=2)
        fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload + "\n")
            os.replace(tmp, target)
        except OSError as exc:
            logger.warning("could not write channel state %s: %s", target, exc)
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def _with_bindings(self) -> "ChannelState":
        """Overlay the bindings the portable records hold (issue-368).

        They WIN over anything this file still carries: a binding in the file
        was written before the change and is honoured only until the work
        item's next write puts it in its record (R5.4) — it is never written
        back here. Without stores this is a no-op, which is the pre-issue-368
        behaviour a bare path still gets.
        """
        if self.stores is None:
            return self
        # Whatever this FILE still holds was written before issue-368, and this
        # file stops carrying bindings on the next save — so every one of them
        # is marked for migration into its work item's portable record (R5.4).
        # Without this the first save would drop a binding nobody had copied.
        self._dirty_bindings.update(
            key for key in self.conversations if _is_work_item(key)
        )
        for work_item, record in self.stores.bindings().items():
            self.conversations[work_item] = dict(record)
            thread = record.get("thread") or ""
            if thread:
                self.threads[thread] = {
                    "workItem": work_item,
                    "channel": record.get("channel", ""),
                }
        return self

    def _file_payload(self) -> Dict[str, Any]:
        """What this file keeps.

        With stores, only what belongs to no work item (issue-368): the
        per-channel kickoff cursors — keyed ``channel:<id>``, which can never
        collide with a thread ts — and the pending questions. Without them, all
        four maps, exactly as before.
        """
        if self.stores is None:
            return {
                "threads": self.threads,
                "cursors": self.cursors,
                "conversations": self.conversations,
                "pending": self.pending,
                "snapshots": self.snapshots,
                "delivery": self.delivery,
                "subjects": self.subjects,
            }
        kept = {
            item: record
            for item, record in self.conversations.items()
            if not _is_work_item(item)
        }
        payload: Dict[str, Any] = {
            "cursors": {
                key: value
                for key, value in self.cursors.items()
                if key.startswith("channel:") or key in self._file_cursors
            },
            "pending": self.pending,
            "snapshots": self.snapshots,
            "delivery": self.delivery,
            "subjects": self.subjects,
        }
        if kept:
            # A standing session's conversation is nobody's work item, so it
            # keeps both halves of its binding here (issue-368).
            payload["conversations"] = kept
            payload["threads"] = {
                thread: info
                for thread, info in self.threads.items()
                if not _is_work_item(info.get("workItem") or "")
            }
        return payload

    def _flush_stores(self) -> None:
        """Write the bindings and cursors this instance changed to their homes."""
        stores = self.stores
        if stores is None:
            return
        for work_item in sorted(self._dirty_bindings):
            if not _is_work_item(work_item):
                continue  # a standing session's binding stays in this file
            record = self.conversations.get(work_item)
            if record is None:
                stores.drop_binding(work_item)
            else:
                stores.write_binding(work_item, record)
        for thread in sorted(self._dirty_cursors):
            work_item = (self.threads.get(thread) or {}).get("workItem") or ""
            if _is_work_item(work_item) and stores.advance(
                work_item, thread, self.cursors.get(thread, "")
            ):
                self._file_cursors.discard(thread)
            else:
                # No session record here to hold it — an armed work item whose
                # session has not spawned, or one whose local resources were
                # released. The cursor is still this machine's, so it stays in
                # this machine's channel file: losing it would re-process every
                # reply in that thread on the next cycle, and at-most-once is
                # the one contract a cursor exists for.
                self._file_cursors.add(thread)
        self._dirty_bindings.clear()
        self._dirty_cursors.clear()

    @classmethod
    @contextmanager
    def locked(
        cls, path: Union[str, Path], stores: Optional[ChannelStores] = None
    ) -> Iterator["ChannelState"]:
        """Load ``path`` under an exclusive lock held until the block ends.

        The caller mutates and :meth:`save`\\ s inside the block; every writer
        of one state file goes through here so a bind never races an advance
        and two first events for one work item open one thread (issue-312
        R1.4). The lock is ``<path>.lock``, ``flock``\\ ed through
        :mod:`the_loop.runlock`'s platform check; without ``flock`` the block
        runs unlocked — today's behaviour — and says so once at debug.
        """
        global _LOCK_WARNED
        target = Path(path)
        if not runlock.HAVE_FLOCK:
            if not _LOCK_WARNED:
                logger.debug(
                    "channel state %s: no flock on this platform — read-modify-"
                    "write runs unlocked",
                    target,
                )
                _LOCK_WARNED = True
            yield cls.load(target, stores)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        lock_fd = os.open(
            str(target) + ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600
        )
        try:
            runlock.fcntl.flock(lock_fd, runlock.fcntl.LOCK_EX)
            yield cls.load(target, stores)
        finally:
            try:
                runlock.fcntl.flock(lock_fd, runlock.fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)

    def bind(
        self,
        thread: str,
        work_item: str,
        channel_id: str,
        *,
        origin: str = "event",
        permalink: str = "",
        mode: str = "",
    ) -> None:
        """Record that ``thread`` carries ``work_item``'s conversation.

        Writes both maps: the reader's (thread → work item) and the writer's
        (work item → thread). A work item bound again moves to the new thread;
        the old thread stays readable and still attributed, as before.

        With ``mode="channel"`` and an empty ``thread`` (issue-378) the
        conversation is the room ``channel_id`` itself: only the writer's map is
        written, because there is no thread for the reader to look up — a
        message in the room is attributed through the declaration instead.
        """
        work_item = self._conversation_key(work_item) if work_item else work_item
        if thread:
            self.threads.pop(thread, None)  # re-binding moves it to newest
            self.threads[thread] = {"workItem": work_item, "channel": channel_id}
            # Read through the class, never the instance: a plain function stored on
            # the ClassVar would bind as a method and arrive with one argument too many.
            publisher = ChannelState.publisher
            if publisher is not None and work_item:
                # issue-496 (R5.7): a gateway learns the thread belongs to the work item
                try:
                    publisher("slack", f"{channel_id}:{thread}", work_item)
                except Exception:  # noqa: BLE001 — a binding never fails on its publisher
                    logger.exception("channel binding publisher failed for %s", thread)
        if work_item:
            self.conversations[work_item] = _record(
                thread, channel_id, origin=origin, permalink=permalink, mode=mode
            )
            self._dirty_bindings.add(work_item)
            self._merge_spellings(work_item)
        while len(self.threads) > THREAD_CAP:
            oldest = next(iter(self.threads))
            dropped = self.threads.pop(oldest, None) or {}
            self.cursors.pop(oldest, None)
            item = dropped.get("workItem") or ""
            if item and self.conversations.get(item, {}).get("thread") == oldest:
                self.conversations.pop(item, None)
                self._dirty_bindings.add(item)

    def unbind(self, work_item: str) -> None:
        """Forget ``work_item``'s conversation and the thread that carried it:
        a pull request that joined its work item's room keeps no
        conversation of its own, and a reply in the thread it left is unmapped,
        as the pointer left there says."""
        if not work_item:
            return
        key = self._conversation_key(work_item)
        record = self.conversations.pop(key, None)
        if record is None:
            return
        self._dirty_bindings.add(key)
        thread = record.get("thread") or ""
        if thread and (self.threads.get(thread) or {}).get("workItem") == key:
            self.threads.pop(thread, None)
            self.cursors.pop(thread, None)

    def note_subject(self, channel_id: str, ts: str, work_item: str) -> None:
        """Record that the room message ``ts`` in ``channel_id`` is about
        ``work_item`` — under the caller's lock. Past :data:`SUBJECT_CAP` the
        oldest goes."""
        if not (channel_id and ts and work_item):
            return
        key = f"{channel_id}:{ts}"
        self.subjects.pop(key, None)
        self.subjects[key] = {"workItem": canonical(work_item)}
        while len(self.subjects) > SUBJECT_CAP:
            self.subjects.pop(next(iter(self.subjects)), None)

    def subject_for(self, channel_id: str, ts: str) -> str:
        """The pull request the room message ``ts`` is about, or ``""``."""
        if not (channel_id and ts):
            return ""
        return (self.subjects.get(f"{channel_id}:{ts}") or {}).get("workItem", "")

    def _conversation_key(self, work_item: str) -> str:
        """The key ``work_item``'s conversation is held under (issue-549 R11.3).

        Matched by :func:`identity`, so a spelling that differs only in the case
        of the owner/repo finds the conversation already bound. When two records
        match, the one bound **first** wins (the oldest ``opened``, file order
        on a tie), and a record a write already merged away loses to any other.
        No match is the canonical spelling itself, which is where a first bind
        writes.
        """
        key = canonical(work_item)
        wanted = identity(key)
        matches = [k for k in self.conversations if identity(k) == wanted]
        if not matches:
            return key
        live = [k for k in matches if not self.conversations[k].get(MERGED_INTO)]
        return min(
            live or matches,
            key=lambda k: str(self.conversations[k].get("opened") or ""),
        )

    def _merge_spellings(self, key: str) -> None:
        """Mark every other-casing record of ``key``'s work item merged into it.

        The records are kept, not dropped: their threads stay attributed to the
        work item and readable (R11.3). The mark only stops a merged record from
        winning a later lookup because a re-bind made ``key``'s record younger.
        """
        wanted = identity(key)
        for other, record in self.conversations.items():
            if other != key and identity(other) == wanted:
                if record.get(MERGED_INTO) != key:
                    record[MERGED_INTO] = key
                    self._dirty_bindings.add(other)

    def thread_for(self, work_item: str) -> Optional[Tuple[str, str]]:
        """``(channel_id, thread_ts)`` of ``work_item``'s conversation, or None —
        also None for a **room** conversation, which has no thread to reply in
        or to read (issue-378); the writer's view is :meth:`conversation_for`."""
        record = (
            self.conversations.get(self._conversation_key(work_item))
            if work_item
            else None
        )
        if record and record.get("thread"):
            return (record.get("channel", ""), record["thread"])
        return None

    def conversation_for(self, work_item: str) -> Optional[Tuple[str, str]]:
        """``(channel_id, thread_ts)`` of where ``work_item``'s next message goes
        (issue-378): a thread, or a room with ``thread_ts == ""``. None when the
        work item has no conversation on this channel."""
        record = (
            self.conversations.get(self._conversation_key(work_item))
            if work_item
            else None
        )
        if not record:
            return None
        if record.get("thread"):
            return (record.get("channel", ""), record["thread"])
        if _is_room(record) and record.get("channel"):
            return (record["channel"], "")
        return None

    def conversation(self, work_item: str) -> Optional[Dict[str, str]]:
        """The per-work-item record — channel, thread, opened, origin, permalink."""
        record = (
            self.conversations.get(self._conversation_key(work_item))
            if work_item
            else None
        )
        return dict(record) if record else None

    def work_item_for(self, thread: str) -> Optional[str]:
        info = self.threads.get(thread)
        return info.get("workItem") if info else None

    def cursor(self, thread: str) -> str:
        """The last-processed ts in ``thread`` — the thread root when new.

        With stores, a thread's cursor is read from the work item's session
        record on this machine (issue-368); a work item with no session here
        has none, and the thread is read from its root, exactly as an unknown
        thread always was.
        """
        if thread in self.cursors:
            return self.cursors[thread]
        if self.stores is not None:
            work_item = (self.threads.get(thread) or {}).get("workItem") or ""
            recorded = self.stores.cursor(work_item, thread)
            if recorded:
                self.cursors[thread] = recorded
                return recorded
        return thread

    def advance(self, thread: str, ts: str) -> None:
        self.cursors[thread] = ts
        if not thread.startswith("channel:"):
            self._dirty_cursors.add(thread)

    # -- pending kickoff questions (issue-349) ---------------------------------

    def ask(
        self,
        ts: str,
        channel_id: str,
        author: str,
        text: str,
        options: Sequence[str],
    ) -> None:
        """Record that ``ts`` is waiting on an answer (R3.1).

        Sweeps the expired first, then caps: past :data:`PENDING_CAP` the OLDEST
        question goes, exactly as :data:`THREAD_CAP` drops the oldest binding.
        Forgetting a question only means the member is never able to answer it —
        never that the wrong message is opened.
        """
        self.prune_pending()
        self.pending.pop(ts, None)  # re-asking moves it to newest
        self.pending[ts] = {
            "channel": channel_id,
            "author": author,
            "text": text,
            "options": [str(option) for option in options],
            "asked": _now(),
        }
        while len(self.pending) > PENDING_CAP:
            self.pending.pop(next(iter(self.pending)), None)

    def pending_for(self, ts: str) -> Optional[Dict[str, Any]]:
        """The live question about ``ts``, or ``None`` when there is none — an
        EXPIRED record reads as absent (R3.2) rather than being deleted here, so
        no read path has to write. The sweep is :meth:`prune_pending`'s."""
        record = self.pending.get(ts)
        if not record or _expired(record):
            return None
        return dict(record)

    def claim(self, ts: str) -> Optional[Dict[str, Any]]:
        """Pop ``ts``'s question if it is live, else ``None`` (R3.4).

        The answer-once rule, and the reason it is a pop rather than a flag: the
        caller claims under the state lock and publishes outside it, so a second
        press arriving in between finds nothing to answer. An expired record is
        removed too — it was never answerable.
        """
        record = self.pending.pop(ts, None)
        if not record or _expired(record):
            return None
        return dict(record)

    def restore(self, ts: str, record: Dict[str, Any]) -> None:
        """Put a claimed question back after the create failed (R3.5) — so the
        picker the press report left in place still answers something."""
        self.pending[ts] = dict(record)

    def forget(self, ts: str) -> None:
        """Drop ``ts``'s question — the post of the question itself failed, so a
        record nobody can see must not suppress the next one (R3.7)."""
        self.pending.pop(ts, None)

    def prune_pending(self) -> None:
        """Drop every expired question. Called on write, never on read."""
        for ts in [ts for ts, rec in self.pending.items() if _expired(rec)]:
            self.pending.pop(ts, None)

    # -- thread snapshots (issue-389 R4.4) ------------------------------------------

    def snapshot_for(self, key: str) -> Optional[Dict[str, Any]]:
        """What `record-context` last recorded of the thread ``key``
        (``<channel>:<thread ts>``), or ``None``."""
        record = self.snapshots.get(key)
        return dict(record) if record else None

    def note_snapshot(self, key: str, work_item: str, last: str, count: int) -> None:
        """Record that ``key`` is snapshotted up to ``last`` — under the caller's
        lock. A re-recorded thread moves to newest; past :data:`SNAPSHOT_CAP` the
        oldest goes."""
        self.snapshots.pop(key, None)
        self.snapshots[key] = {
            "workItem": canonical(work_item) if work_item else "",
            "last": last,
            "count": int(count),
            "at": _now(),
        }
        while len(self.snapshots) > SNAPSHOT_CAP:
            self.snapshots.pop(next(iter(self.snapshots)), None)

    # -- room-delivery memory (issue-393 B2) ----------------------------------------

    def delivery_for(self, work_item: str) -> Dict[str, Any]:
        """This work item's room-delivery memory — an empty record when there is
        none (a first message, a lost file), so a caller reads it without a
        None-check and RoomPolicy falls back to classic delivery."""
        key, others = self._delivery_keys(work_item)
        records = [self.delivery[k] for k in (*others, key) if k in self.delivery]
        return _merged_delivery(records)

    def _delivery_keys(self, work_item: str) -> Tuple[str, List[str]]:
        """Where ``work_item``'s delivery memory is written, and the records under
        other casings of its owner/repo that are read with it (issue-549 R11.2).

        The key follows the conversation's spelling when there is one, else the
        first record already kept, else the canonical spelling.
        """
        wanted = identity(work_item)
        matches = [k for k in self.delivery if identity(k) == wanted]
        conversation = self._conversation_key(work_item)
        if conversation in self.conversations:
            key = conversation
        elif matches:
            key = matches[0]
        else:
            key = canonical(work_item)
        return key, [k for k in matches if k != key]

    def posted_for(self, work_item: str, event_id: str) -> Dict[str, Any]:
        """What was already posted for ``event_id`` — ``{channel, top, parts}`` —
        or ``{}`` (issue-549: a replay resumes after the last message that
        landed)."""
        if not event_id:
            return {}
        return dict(self.delivery_for(work_item)["posted"].get(event_id) or {})

    def remember_posted(
        self, work_item: str, event_id: str, record: Mapping[str, Any]
    ) -> None:
        """Record what the conversation now holds for ``event_id`` — under the
        caller's lock, before the next Slack call (issue-549)."""
        if event_id:
            self.remember_delivery(work_item, posted={event_id: dict(record)})

    def remember_delivery(self, work_item: str, **changes: Any) -> None:
        """Merge ``changes`` into this work item's delivery memory — under the
        caller's lock. Only the keys given are touched; the item moves to newest,
        and past :data:`DELIVERY_CAP` the oldest is dropped (its room degrades to
        classic, never to silence).

        Nested maps (``progressTs``, ``gateTs``) merge key-by-key so remembering
        one phase's progress ts does not forget another's; scalar keys replace.
        """
        key, others = self._delivery_keys(work_item)
        record = _merged_delivery(
            [self.delivery[k] for k in (*others, key) if k in self.delivery]
        )
        for other in others:  # merged into ``key`` on this write (R11.2)
            self.delivery.pop(other, None)
        for field_name, value in changes.items():
            if field_name == "posted" and isinstance(value, dict):
                posted = dict(record.get("posted") or {})
                for event_id, entry in value.items():
                    posted.pop(str(event_id), None)  # move to newest
                    posted[str(event_id)] = entry
                record["posted"] = posted
            elif field_name == "changes" and isinstance(value, list):
                record["changes"] = list(record.get("changes") or []) + list(value)
            elif field_name == "announced":
                # None forgets every announced wait (the work item stopped
                # waiting); a map adds to them (issue-549 R7.3)
                merged = dict(record.get("announced") or {}) if value else {}
                merged.update({str(k): str(v) for k, v in (value or {}).items()})
                record["announced"] = merged
            elif field_name in ("progressTs", "gateTs") and isinstance(value, dict):
                # a None value forgets that key: an answered gate (issue-549 R11.6)
                merged = dict(record.get(field_name) or {})
                merged.update({str(k): str(v) for k, v in value.items() if v})
                for k, v in value.items():
                    if v is None:
                        merged.pop(str(k), None)
                record[field_name] = merged
            elif field_name == "gateMessage" and isinstance(value, dict):
                merged = dict(record.get(field_name) or {})
                for k, v in value.items():
                    if v is None:
                        merged.pop(str(k), None)
                    else:
                        merged[str(k)] = v
                record[field_name] = merged
            else:
                record[field_name] = value
        self.delivery.pop(key, None)  # move to newest
        self.delivery[key] = _delivery_record(record)
        while len(self.delivery) > DELIVERY_CAP:
            self.delivery.pop(next(iter(self.delivery)), None)


def _pending_record(info: Dict[str, Any]) -> Dict[str, Any]:
    """One question as it is held in memory — every field coerced, ``options``
    kept a list of strings. A record read back from disk is data the daemon
    itself wrote, but it is parsed like anything else: a malformed ``options``
    contributes nothing, which can only make the offered set smaller."""
    raw = info.get("options")
    options: List[str] = (
        [str(option) for option in raw] if isinstance(raw, (list, tuple)) else []
    )
    return {
        "channel": str(info.get("channel") or ""),
        "author": str(info.get("author") or ""),
        "text": str(info.get("text") or ""),
        "options": options,
        "asked": str(info.get("asked") or ""),
    }


def _snapshot_record(info: Dict[str, Any]) -> Dict[str, Any]:
    """One snapshot note as it is held in memory — every field coerced."""
    try:
        count = int(info.get("count") or 0)
    except (TypeError, ValueError):
        count = 0
    return {
        "workItem": str(info.get("workItem") or ""),
        "last": str(info.get("last") or ""),
        "count": count,
        "at": str(info.get("at") or ""),
    }


def _merged_delivery(records: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """One delivery record from several kept for one work item under different
    casings (issue-549): nested maps merge key by key, and a later record's
    non-empty scalar wins — the caller passes the record it writes to last."""
    merged = _delivery_record({})
    for raw in records:
        record = _delivery_record(dict(raw))
        for name, value in record.items():
            if isinstance(value, dict):
                merged[name] = {**merged[name], **value}
            elif value:
                merged[name] = value
    return merged


def _delivery_record(info: Dict[str, Any]) -> Dict[str, Any]:
    """One work item's room-delivery memory, every field coerced (issue-393 B2).

    A malformed or partial record loads to its empty shape rather than raising —
    the worst it costs is a duplicate room message, never a crash or a lost
    delivery.
    """

    def _str_map(value: Any) -> Dict[str, str]:
        if not isinstance(value, dict):
            return {}
        return {str(k): str(v) for k, v in value.items() if v}

    return {
        "lastNode": str(info.get("lastNode") or ""),
        "lastEvent": str(info.get("lastEvent") or ""),
        "progressTs": _str_map(info.get("progressTs")),
        "gateTs": _str_map(info.get("gateTs")),
        # What each open gate's message says and where it is (issue-549
        # R11.6): node → ``{channel, text, url}``, so the message can be edited
        # to its outcome once the gate is answered, on GitHub or from Slack.
        "gateMessage": _gate_messages(info.get("gateMessage")),
        "phaseSelectionTs": str(info.get("phaseSelectionTs") or ""),
        # The node the session last spoke for (issue-393 B9/R12.3), so a later
        # runtime template for it is suppressed.
        "sessionSpokeFor": str(info.get("sessionSpokeFor") or ""),
        # The thread of the last in-thread mention delivered for the item
        # (issue-507), so the agent's answer is posted where it was asked.
        "replyChannel": _str_or_empty(info.get("replyChannel")),
        "replyThread": _ts_or_empty(info.get("replyThread")),
        # What was posted per event id (issue-549): a replay posts only the
        # missing parts. The newest POSTED_CAP events are kept.
        "posted": _posted_map(
            info.get("posted"), live=_str_map(info.get("progressTs")).values()
        ),
        # The status message and the status reaction the-loop put on it
        # (issue-549 R8): ``{channel, ts, emoji}``, so only a reaction it added
        # itself is ever removed.
        "status": _status_record(info.get("status")),
        # Waits already announced with a mention (issue-549 R7.3): wait → when.
        "announced": _capped_map(info.get("announced"), WAITS_CAP),
        # When an authorized human last spoke in the conversation, and when a
        # recap was last posted (issue-549 R9), as epoch seconds.
        "lastHuman": _str_or_empty(info.get("lastHuman")),
        "recapAt": _str_or_empty(info.get("recapAt")),
        # The loop's own changes, for the recap line (issue-549 R9.3).
        "changes": _changes(info.get("changes")),
    }


def _gate_messages(value: Any) -> Dict[str, Dict[str, str]]:
    """The open gates' messages, coerced; a malformed entry is dropped (its
    message is then simply not edited when the gate is answered)."""
    if not isinstance(value, dict):
        return {}
    out: Dict[str, Dict[str, str]] = {}
    for node, entry in value.items():
        if not isinstance(entry, dict):
            continue
        channel = _str_or_empty(entry.get("channel"))
        if channel:
            out[str(node)] = {
                "channel": channel,
                "text": _str_or_empty(entry.get("text")),
                "url": _str_or_empty(entry.get("url")),
            }
    return out


def _capped_map(value: Any, cap: int) -> Dict[str, str]:
    if not isinstance(value, dict):
        return {}
    out = {str(k): str(v) for k, v in value.items() if v}
    while len(out) > cap:
        out.pop(next(iter(out)), None)
    return out


def _changes(value: Any) -> List[Dict[str, str]]:
    """The recap's change records, coerced, the newest :data:`CHANGES_CAP`."""
    if not isinstance(value, list):
        return []
    out = [
        {
            "at": _str_or_empty(entry.get("at")),
            "kind": _str_or_empty(entry.get("kind")),
            "value": _str_or_empty(entry.get("value")),
        }
        for entry in value
        if isinstance(entry, dict) and entry.get("kind")
    ]
    return out[-CHANGES_CAP:]


def _status_record(value: Any) -> Dict[str, str]:
    """The status reaction record, coerced; malformed → none (the next event
    adds a reaction and removes nothing)."""
    if not isinstance(value, dict):
        return {}
    ts = _ts_or_empty(value.get("ts"))
    channel = _str_or_empty(value.get("channel"))
    emoji = _str_or_empty(value.get("emoji"))
    if not (ts and channel and emoji):
        return {}
    return {"channel": channel, "ts": ts, "emoji": emoji}


def _posted_map(value: Any, live: Any = ()) -> Dict[str, Dict[str, Any]]:
    """The per-event posted record, coerced and capped to the newest
    :data:`POSTED_CAP` events. A malformed entry is dropped: the worst it costs
    is a duplicate message on a replay, never a crash.

    ``live`` names the messages still edited in place (the progress messages):
    the newest two records of each are kept past the cap, because a later edit reads
    it to find the message's replies (R6.2)."""
    if not isinstance(value, dict):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for event_id, entry in value.items():
        if not isinstance(entry, dict):
            continue
        parts = entry.get("parts")
        out[str(event_id)] = {
            "channel": _str_or_empty(entry.get("channel")),
            "top": _ts_or_empty(entry.get("top")),
            "parts": [
                p for p in (parts if isinstance(parts, list) else []) if _ts_or_empty(p)
            ],
        }
    live_tops = {str(ts) for ts in live if ts}
    newest: Dict[str, List[str]] = {}
    for event_id, entry in out.items():
        if entry["top"] in live_tops:
            newest.setdefault(entry["top"], []).append(event_id)
    # the newest two per message: an edit in flight is the newest, and the one
    # before it is what that edit reads to find the replies
    pinned = {event_id for ids in newest.values() for event_id in ids[-2:]}
    for event_id in list(out):
        if len(out) <= POSTED_CAP + len(pinned):
            break
        if event_id not in pinned:
            out.pop(event_id)
    return out


#: A Slack message ts — the only shape a reply thread may hold (issue-507).
_SLACK_TS = re.compile(r"^\d+\.\d+$")


def _str_or_empty(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _ts_or_empty(value: Any) -> str:
    """``value`` when it is a Slack ts, else ``""`` — a malformed reply thread
    never reaches Slack as a ``thread_ts`` (critic C3)."""
    return value if isinstance(value, str) and _SLACK_TS.match(value) else ""


def _expired(record: Dict[str, Any]) -> bool:
    """Whether a pending question is past :data:`PENDING_TTL_SECONDS`.

    An unparseable or absent ``asked`` is **expired**, not eternal: a record the
    daemon cannot date is one it cannot honour, and the fail-closed direction
    here is to refuse the answer rather than open an issue from a message of
    unknown age.
    """
    stamp = str(record.get("asked") or "")
    try:
        asked = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return True
    if asked.tzinfo is None:
        asked = asked.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - asked).total_seconds() > PENDING_TTL_SECONDS


def _record(
    thread: str,
    channel_id: str,
    *,
    origin: str,
    permalink: str = "",
    mode: str = "",
) -> Dict[str, str]:
    record = {
        "channel": channel_id,
        "thread": thread,
        "opened": _now(),
        "origin": origin if origin in CONVERSATION_ORIGINS else "event",
        "permalink": permalink or "",
    }
    if mode == ROOM_MODE:
        # A room conversation (issue-378): the channel itself, no thread. The key
        # is written only for a room, so every record from before the feature —
        # and every thread — reads exactly as it did.
        record["mode"] = ROOM_MODE
    return record


def _is_room(record: Optional[Mapping[str, Any]]) -> bool:
    return bool(record) and str(record.get("mode") or "") == ROOM_MODE
