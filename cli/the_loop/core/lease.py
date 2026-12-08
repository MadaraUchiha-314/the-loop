"""The ownership lease: one comment on the ticket, found, created and edited
in place.

:mod:`the_loop.ownership` is the comment's text. This module is the comment on a
ticket:

* :class:`LeaseProvider` — the five things the store asks of a ticket system,
  with :class:`GitHubLeaseProvider` and :class:`JiraLeaseProvider`. A test or a
  second instance in a test injects its own (``tests/checkpoint_fakes.py``).
* :class:`LeaseStore` — :meth:`~LeaseStore.read`, :meth:`~LeaseStore.create` and
  :meth:`~LeaseStore.write`, the same on every provider.

**Which comment counts.** A comment whose whole body is
the ownership comment's form (:func:`the_loop.ownership.parse`) *and* whose
author *and last editor*, by the provider's own metadata, are the-loop's account
or an authorized user. The text of a comment is never evidence of who wrote it:
anyone can paste a marker and an attribution line. Of the comments that count,
the most recently updated one is the lease and the rest are reported as
duplicates.

**Which comment is ignored.** A comment by anyone else, and a comment that
carries the marker without having the ownership comment's skeleton
(:func:`the_loop.ownership.has_skeleton`) — a reply that quotes the ownership
comment in a code fence, in a block quote or inside a longer message must not
become a newer ownership comment, and must not make ownership unreadable for
every instance either. It is ignored on purpose, also when it is newer than
the real one.

**Which comment makes ownership unreadable.** Three, and each only when it is
newer than every comment that counts:

* a marked comment by a trusted author that somebody who is *not* trusted
  edited last. A collaborator with write access can edit any comment, so the
  author alone proves nothing about the text. The comment is not believed. It
  is not ignored either: ignoring it would turn the real lease into "no owner",
  and the instance holding the item would post a second comment while another
  instance felt free to start. So nobody acts until a trusted account edits the
  comment back or deletes it;
* a comment by a trusted author that has the skeleton — the heading on the
  first line, as :func:`the_loop.ownership.render` writes it, and the
  ownership marker on a line of its own below — and is not the form: the real
  ownership comment, damaged (a note added under its fields or after its
  markers, a value changed by hand). **This is decided from the comment alone, never from who reads it**:
  the instance that owns the item, another instance that has never read it and
  a ``checkpoint`` verb in a new process all read it as unreadable. Were it
  ignored by a reader that does not know the comment's id, that reader would
  see "no owner", start the item and post a second comment, and the real owner
  would then stand down;
* the comment this process last read as the lease (its id is passed in, or
  remembered from this store's last read) when it still carries the marker and
  is no longer the form, whatever is left of its skeleton.

**Failing closed.** No method here raises for a provider failure.
A read answers ``found``, ``absent`` or ``unreadable``, and "could not look" is
always the last, never ``absent``: a caller that cannot read ownership must not
act. That includes the question "which account is the-loop's own?": when a
comment's author is not on the allow-list and the provider cannot say who the
token belongs to, the read is unreadable — never "that comment does not count",
which would make the-loop's own comment vanish and a second one be posted.
:meth:`LeaseStore.create` asks the same question before it posts, so a token
that can never answer it posts nothing; the diagnostic is logged once, not per
event. A write answers ``ok`` only when the comment was read back naming the
instance that wrote it.

**What a read costs.** The own-account answer and each comment's last editor
are remembered per client for the life of the process (the editor per comment
id and change time), so a check that finds nothing new makes no request beyond
the comments themselves. The one exception is a comment whose change time
moved while the ticket system records no edit of it: that is asked again.

**A write is read, write, read again.** Neither provider edits a comment on a
condition, so :meth:`LeaseStore.write` reads the lease, refuses when it is no
longer the one the caller decided on — its owner, and its state and change
stamp when the caller states them — edits the comment in place, and reads
again. Not finding its own name there, it reports ``lost``. This narrows the
window between two writers and does not close it.

Every provider call is bounded: a provider is built on a client that has a
request timeout (``timeout=``, 30 seconds by default).
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Protocol,
    Sequence,
    Set,
    Tuple,
    Union,
)

from .. import ownership, strings
from ..authz import is_authorized_on, resolve_authorized_users
from ..ghapi import GitHubApiConfig, GitHubApiError, GitHubClient
from ..ghhost import trusted_hosts
from ..identity import parse_authorized_users
from ..jiraapi import JiraApiConfig, JiraApiError, JiraClient, issue_key_for
from ..ownership import Checkout, Lease
from ..sessions.registry import WorkItemRef

logger = logging.getLogger("the-loop.lease")

__all__ = [
    "ABSENT",
    "EDITED_BY_UNTRUSTED",
    "EDITOR_UNKNOWN",
    "FOUND",
    "GitHubLeaseProvider",
    "JiraLeaseProvider",
    "LeaseComment",
    "LeaseCopy",
    "LeaseProvider",
    "LeaseProviderError",
    "LeaseRead",
    "LeaseStore",
    "MALFORMED",
    "NOT_CONFIGURED",
    "NO_COMMENT_ID",
    "OWN_ACCOUNT_UNKNOWN",
    "PROVIDER_FAILED",
    "TIMED_OUT",
    "UNREADABLE",
    "UNTRUSTED_HOST",
    "WRONG_PROVIDER",
    "WRITE_ABSENT",
    "WRITE_ERROR",
    "WRITE_LOST",
    "WRITE_OK",
    "WRITE_REFUSED",
    "WriteResult",
    "provider_for",
    "store_for",
    "untrusted_host",
]

DEFAULT_TIMEOUT = 30.0

Ref = Union[str, WorkItemRef]


# Why a read or a write failed. A code, so that a caller decides on it (retry a
# provider failure, never a damaged comment) and the words come from the
# strings catalogue where they are shown.
#: The ticket system did not answer, or answered with an error.
PROVIDER_FAILED = "provider-failed"
#: The provider could not say which account the-loop's token belongs to.
OWN_ACCOUNT_UNKNOWN = "own-account-unknown"
#: A comment was edited and the provider could not say by whom.
EDITOR_UNKNOWN = "editor-unknown"
#: A trusted author's marked comment was last edited by somebody not trusted.
EDITED_BY_UNTRUSTED = "edited-by-untrusted"
#: The comment known to be the lease is no longer the ownership comment's form.
MALFORMED = "malformed"
#: The work item is on another ticket system than the provider asked.
WRONG_PROVIDER = "wrong-provider"
#: The work item's ticket system is not configured on this instance.
NOT_CONFIGURED = "not-configured"
#: The ticket system accepted a new comment and did not say which.
NO_COMMENT_ID = "no-comment-id"
#: The read did not finish within the time its caller allowed.
TIMED_OUT = "timed-out"
#: The work item is on a host this instance is not configured for. Nothing is
#: sent there: a request would carry the instance's credential.
UNTRUSTED_HOST = "untrusted-host"


def _describe(code: str, detail: str, attrs: Mapping[str, Any]) -> str:
    """The catalogue's words for a failure code; ``detail`` (a ticket system's
    own message) for a failure that has none."""
    ref = str(attrs.get("ref") or "")
    provider = str(attrs.get("provider") or "")
    if code == WRONG_PROVIDER:
        return strings.t("core.lease.error.wrong-provider", ref=ref, provider=provider)
    if code == NOT_CONFIGURED:
        return strings.t("core.lease.error.not-configured", ref=ref, provider=provider)
    if code == NO_COMMENT_ID:
        return strings.t("core.lease.error.no-comment-id", provider=provider)
    if code == OWN_ACCOUNT_UNKNOWN:
        return strings.t("core.lease.error.own-account", provider=provider)
    if code == EDITOR_UNKNOWN:
        return strings.t("core.lease.error.editor-unknown")
    if code == EDITED_BY_UNTRUSTED:
        return strings.t(
            "core.lease.error.edited-by-untrusted",
            editor=str(attrs.get("editor") or "-"),
        )
    if code == TIMED_OUT:
        return strings.t(
            "core.lease.error.timed-out", seconds=str(attrs.get("seconds") or "")
        )
    if code == UNTRUSTED_HOST:
        return strings.t(
            "core.lease.error.untrusted-host",
            ref=ref,
            host=str(attrs.get("host") or ""),
            hosts=str(attrs.get("hosts") or ""),
            setting=str(attrs.get("setting") or ""),
        )
    return detail or code


class LeaseProviderError(Exception):
    """A ticket system could not be read or written.

    ``code`` says why (the constants above) and ``attrs`` hold what the
    catalogue's sentence for it names; ``str()`` renders that sentence.
    ``detail`` is a ticket system's own message, for a failure that has no
    sentence here. ``transient`` is whether asking again may help.
    """

    def __init__(
        self,
        detail: str = "",
        *,
        code: str = PROVIDER_FAILED,
        transient: Optional[bool] = None,
        **attrs: Any,
    ):
        self.code = code
        self.detail = str(detail or "")
        self.attrs: Dict[str, Any] = dict(attrs)
        self.transient = (
            code in (PROVIDER_FAILED, OWN_ACCOUNT_UNKNOWN, EDITOR_UNKNOWN)
            if transient is None
            else bool(transient)
        )
        super().__init__(self.detail or code)

    def __str__(self) -> str:
        return _describe(self.code, self.detail, self.attrs)


# -- what a provider is ---------------------------------------------------------------


@dataclass(frozen=True)
class LeaseComment:
    """One comment as the store needs it: every fact is the provider's metadata."""

    id: str  # stable, and what an edit takes: GitHub's REST id, Jira's comment id
    author: str  # GitHub login; Jira accountId (Cloud) or user key (Data Center)
    body: str
    created: str = ""
    updated: str = ""
    url: str = ""
    #: Who changed the comment last, as the provider states it. ``None``: this
    #: listing does not say, and the provider's ``last_editor`` is asked when
    #: the comment was edited. ``""``: nobody the provider can name.
    editor: Optional[str] = None
    #: GitHub's GraphQL id of the comment: what its edit history is asked by.
    node_id: str = ""


class LeaseProvider(Protocol):
    """What the store asks of a ticket system. Each method raises on failure
    (:class:`LeaseProviderError` by convention; the store treats any exception
    the same way)."""

    #: ``"github"`` or ``"jira"``: which form of the comment is written and read.
    name: str
    #: Whether :meth:`list_comments` can answer ``since``. When it cannot, the
    #: store reads the whole thread every time.
    supports_since: bool

    def list_comments(self, ref: WorkItemRef, *, since: str = "") -> List[LeaseComment]:
        """The item's comments; with ``since`` (a UTC second), those updated at
        or after it."""
        ...

    def get_comment(self, ref: WorkItemRef, comment_id: str) -> Optional[LeaseComment]:
        """One comment of this item by id; ``None`` when it is gone or belongs to
        another item."""
        ...

    def create_comment(self, ref: WorkItemRef, body: str) -> str:
        """Post ``body`` as a new comment; its id."""
        ...

    def edit_comment(self, ref: WorkItemRef, comment_id: str, body: str) -> None:
        """Replace one comment's body in place."""
        ...

    def is_trusted_author(self, ref: WorkItemRef, author: str) -> bool:
        """Whether ``author``, on ``ref``'s ticket system, is the-loop's own
        account or an authorized user.

        Raises (:data:`OWN_ACCOUNT_UNKNOWN`) when the answer depends on which
        account is the-loop's own and that cannot be looked up: "not trusted"
        would then be a guess, and the store must fail closed instead.
        """
        ...

    # Two more, which a provider may leave out:
    #
    # ``own_account(ref) -> str`` — the-loop's own account on the item's ticket
    # system; raises when it cannot be looked up. Asked before a comment is
    # posted: a comment whose author could not be recognised afterwards is
    # never created.
    #
    # ``last_editor(ref, comment) -> Optional[str]`` — who made the latest edit
    # of ``comment``, for a ticket system whose listing does not say
    # (``LeaseComment.editor`` is ``None``); ``""`` for an edit by nobody it
    # can name; ``None`` when it records no edit at all; raises when it cannot
    # be looked up. A provider with neither is trusted on the author alone.


# -- what a read and a write answer ----------------------------------------------------

FOUND = "found"
ABSENT = "absent"
UNREADABLE = "unreadable"


@dataclass(frozen=True)
class LeaseCopy:
    """A valid ownership comment that is not the newest: a duplicate."""

    comment_id: str
    author: str
    updated: str
    url: str = ""
    lease: Optional[Lease] = None  # None: it does not parse


@dataclass(frozen=True)
class LeaseRead:
    """What a read found.

    ``status`` is :data:`FOUND` (``lease`` is set), :data:`ABSENT` (the item has
    no ownership comment) or :data:`UNREADABLE` (the provider failed, or the
    newest comment that matters is damaged or was edited by somebody not
    trusted; ``reason`` says which in words and ``code`` as one of the failure
    codes). A caller treats unreadable as "do not act". ``transient`` is whether
    reading again may answer differently: true for a provider failure, false
    for a comment that somebody has to repair.

    ``cursor`` is what to pass as ``since`` to the next read: the latest change
    time the provider reported, so it is the provider's clock, never this
    machine's. Empty when the thread was empty or the read failed; a read
    without ``since`` is a full read.
    """

    status: str
    lease: Optional[Lease] = None
    comment_id: str = ""
    comment_url: str = ""
    author: str = ""
    updated: str = ""
    duplicates: Tuple[LeaseCopy, ...] = ()
    reason: str = ""
    full: bool = True
    cursor: str = ""
    code: str = ""
    transient: bool = False

    @property
    def found(self) -> bool:
        return self.status == FOUND

    @property
    def absent(self) -> bool:
        return self.status == ABSENT

    @property
    def unreadable(self) -> bool:
        return self.status == UNREADABLE

    @property
    def owner(self) -> str:
        return self.lease.owner if self.lease else ""

    @property
    def state(self) -> str:
        return self.lease.state if self.lease else ""

    @property
    def changed(self) -> str:
        return self.lease.changed if self.lease else ""

    @property
    def checkouts(self) -> Tuple[Checkout, ...]:
        return self.lease.checkouts if self.lease else ()


WRITE_OK = "ok"
WRITE_REFUSED = "refused"
WRITE_LOST = "lost"
WRITE_ABSENT = "absent"
WRITE_ERROR = "error"


@dataclass(frozen=True)
class WriteResult:
    """What a create or a write did.

    * :data:`WRITE_OK` — written, and read back naming the writer.
    * :data:`WRITE_REFUSED` — nothing written: the lease is not the expected one
      — its owner, its state or its change stamp — (``write``), or a comment
      already exists (``create``).
    * :data:`WRITE_ABSENT` — nothing written: ``write`` found no comment to edit.
    * :data:`WRITE_LOST` — written, and the read after it names another
      instance. The caller undoes what it started.
    * :data:`WRITE_ERROR` — the lease could not be read, written or read back.
      ``written`` says whether the edit went out before the failure.

    ``read`` is the last read made: after the write when ``written``, before it
    otherwise. Only :data:`WRITE_OK` is success.
    """

    status: str
    read: Optional[LeaseRead] = None
    reason: str = ""
    written: bool = False
    comment_id: str = ""

    @property
    def ok(self) -> bool:
        return self.status == WRITE_OK

    @property
    def refused(self) -> bool:
        return self.status == WRITE_REFUSED

    @property
    def lost(self) -> bool:
        return self.status == WRITE_LOST


# -- the store -------------------------------------------------------------------------

_OLDEST = datetime.min.replace(tzinfo=timezone.utc)
_CURSOR_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _when(text: str) -> datetime:
    """A provider's time as an aware datetime; one that does not read sorts as
    the oldest, so it never makes its comment the newest."""
    value = (text or "").strip()
    if not value:
        return _OLDEST
    for candidate in (value, value.replace("Z", "+00:00")):
        try:
            parsed = datetime.fromisoformat(candidate)
            break
        except ValueError:
            continue
    else:
        try:  # Jira's 2026-12-07T18:00:02.000+0000 on an older Python
            parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f%z")
        except ValueError:
            return _OLDEST
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _changed_at(comment: LeaseComment) -> datetime:
    return _when(comment.updated or comment.created)


def _is_number(text: str) -> bool:
    """ASCII digits only: ``str.isdigit`` alone also accepts other scripts'."""
    return text.isascii() and text.isdigit()


def _newest_first(comment: LeaseComment) -> Tuple[datetime, int, str]:
    serial = int(comment.id) if _is_number(comment.id) else 0
    return (_changed_at(comment), serial, comment.id)


def _edited(comment: LeaseComment) -> bool:
    """Whether the provider's two times say the comment changed after it was
    posted. A comment with either time missing cannot be told, and reads as
    not edited: both ticket systems state both."""
    if not comment.created or not comment.updated:
        return False
    return _when(comment.updated) != _when(comment.created)


def _cursor(comments: Sequence[LeaseComment], floor: str = "") -> str:
    times = [_changed_at(c) for c in comments]
    if floor:
        times.append(_when(floor))
    latest = max(times, default=_OLDEST)
    if latest == _OLDEST:
        return floor
    return latest.astimezone(timezone.utc).strftime(_CURSOR_FORMAT)


def _item(ref: Ref) -> WorkItemRef:
    return ref if isinstance(ref, WorkItemRef) else WorkItemRef.parse(str(ref))


def _error(exc: BaseException) -> str:
    return str(exc).strip() or exc.__class__.__name__


@dataclass(frozen=True)
class _Candidate:
    """A comment that decides ownership when it is the newest of its kind:
    with a ``lease`` it counts; without one it makes ownership unreadable."""

    comment: LeaseComment
    lease: Optional[Lease] = None
    code: str = ""
    reason: str = ""


class LeaseStore:
    """The ownership lease of any work item on one ticket system."""

    def __init__(self, provider: LeaseProvider):
        self.provider = provider
        # The comment this store last read as each item's lease: the one that
        # is "damaged", not "a mention", when it stops being the form.
        self._known: Dict[str, str] = {}

    # -- reading -----------------------------------------------------------------

    def read(
        self,
        ref: Ref,
        *,
        full: bool,
        known_comment_id: Optional[str] = None,
        since: Optional[str] = None,
    ) -> LeaseRead:
        """Who owns ``ref``. Never raises for a provider failure.

        ``full=True`` reads every comment: at daemon start and in every
        ``checkpoint`` verb. ``full=False`` is the check before each act: the
        known comment (``known_comment_id``) plus the comments changed since the
        last check (``since``, the previous read's ``cursor``). That is enough to
        see a take-over, which edits the known comment, and a second ownership
        comment, which is a changed comment. The read is full all the same when
        either value is missing, when the known comment is gone or no longer a
        valid ownership comment, and on a provider that cannot list by change
        time. ``LeaseRead.full`` says which was done.

        ``known_comment_id`` also matters to a full read: it names the comment
        that makes ownership unreadable when it is damaged (the module
        docstring). Without one, the comment this store last read as the item's
        lease is used.

        A malformed ``ref`` is the caller's mistake and raises :class:`ValueError`.
        """
        item = _item(ref)
        known = str(known_comment_id or "") or self._known.get(item.ref, "")
        try:
            cheap = (
                not full
                and bool(known_comment_id)
                and bool(since)
                and self.provider.supports_since
            )
            if cheap:
                found = self._changed(item, known, str(since))
                if found is not None:
                    return found
            comments = self.provider.list_comments(item)
            return self._decide(
                item, comments, full=True, cursor=_cursor(comments), known=known
            )
        except Exception as exc:  # noqa: BLE001 — every failure is "unreadable"
            logger.debug("could not read the lease of %s: %s", item.ref, exc)
            return LeaseRead(
                UNREADABLE,
                reason=strings.t(
                    "core.lease.read-failed", ref=item.ref, error=_error(exc)
                ),
                code=str(getattr(exc, "code", "") or PROVIDER_FAILED),
                transient=bool(getattr(exc, "transient", True)),
            )

    def _changed(
        self, item: WorkItemRef, known_id: str, since: str
    ) -> Optional[LeaseRead]:
        """The cheap read, or ``None`` when only a full read will do."""
        known = self.provider.get_comment(item, known_id)
        if known is None or self._candidate(item, known, known_id) is None:
            return None
        changed = self.provider.list_comments(item, since=since)
        # The listing is the later of the two requests: its copy of the known
        # comment is the fresher one.
        merged = {known.id: known, **{c.id: c for c in changed}}
        return self._decide(
            item,
            list(merged.values()),
            full=False,
            cursor=_cursor(changed, floor=since),
            known=known_id,
        )

    def _trusted(self, item: WorkItemRef, account: str) -> bool:
        """An account-less comment (a deleted account) is trusted for nothing.
        May raise: the own-account question could not be answered."""
        return bool(account) and self.provider.is_trusted_author(item, account)

    def _last_editor(self, item: WorkItemRef, comment: LeaseComment) -> Optional[str]:
        """Who edited ``comment`` last; ``None`` when it was never edited, or the
        provider has no way to say (it is then trusted on its author). May raise."""
        if not _edited(comment):
            return None
        if comment.editor is not None:
            return comment.editor
        lookup = getattr(self.provider, "last_editor", None)
        if lookup is None:
            return None
        # ``None`` from the provider: it records no edit of the comment, so
        # the author's trust decides, as for a comment never edited.
        found = lookup(item, comment)
        return None if found is None else str(found)

    def _candidate(
        self, item: WorkItemRef, comment: LeaseComment, known: str
    ) -> Optional[_Candidate]:
        """What ``comment`` is to the lease; ``None`` for a comment that is
        ignored (the module docstring gives the rules). The provider is
        asked about the author and the editor only for a comment that carries
        the marker or is the known one. May raise."""
        parsed = ownership.parse(comment.body, self.provider.name)
        is_known = bool(known) and comment.id == known
        if not (parsed.marked or is_known):
            return None
        if not self._trusted(item, comment.author):
            return None
        editor = self._last_editor(item, comment)
        if editor is not None and not self._trusted(item, editor):
            return _Candidate(
                comment,
                code=EDITED_BY_UNTRUSTED,
                reason=_describe(EDITED_BY_UNTRUSTED, "", {"editor": editor}),
            )
        if parsed.lease is not None:
            return _Candidate(comment, lease=parsed.lease)
        if not parsed.marked:
            return None
        # Damaged, or only a mention? The body answers, the same for every
        # reader; the known id adds the comment whose skeleton is gone too.
        if is_known or ownership.has_skeleton(comment.body, self.provider.name):
            return _Candidate(comment, code=MALFORMED, reason=parsed.reason)
        return None

    def _decide(
        self,
        item: WorkItemRef,
        comments: Sequence[LeaseComment],
        *,
        full: bool,
        cursor: str,
        known: str = "",
    ) -> LeaseRead:
        found = [self._candidate(item, c, known) for c in comments]
        candidates = sorted(
            (c for c in found if c is not None),
            key=lambda candidate: _newest_first(candidate.comment),
            reverse=True,
        )
        if not candidates:
            return LeaseRead(ABSENT, full=full, cursor=cursor)
        newest, older = candidates[0], candidates[1:]
        duplicates = tuple(
            LeaseCopy(
                comment_id=c.comment.id,
                author=c.comment.author,
                updated=c.comment.updated or c.comment.created,
                url=c.comment.url,
                lease=c.lease,
            )
            for c in older
        )
        if newest.lease is not None:
            self._known[item.ref] = newest.comment.id
        return LeaseRead(
            FOUND if newest.lease is not None else UNREADABLE,
            lease=newest.lease,
            comment_id=newest.comment.id,
            comment_url=newest.comment.url,
            author=newest.comment.author,
            updated=newest.comment.updated or newest.comment.created,
            duplicates=duplicates,
            reason=newest.reason,
            full=full,
            cursor=cursor,
            code=newest.code,
        )

    # -- writing -----------------------------------------------------------------

    def create(
        self, ref: Ref, lease: Lease, *, known_comment_id: Optional[str] = None
    ) -> WriteResult:
        """Post the ownership comment of an item that has none.

        Reads first: when a valid ownership comment exists, nothing is posted and
        the result is :data:`WRITE_REFUSED` with that comment in ``read`` — the
        caller then decides whether to :meth:`write`. After posting, reads again
        and reports :data:`WRITE_LOST` when the lease names another instance
        (two instances created at the same moment, and the other's is newer).

        Nothing is posted either when the provider cannot say which account
        the-loop's own is (:data:`WRITE_ERROR`): the new comment's author could
        not be recognised afterwards, and every later check would post another.
        """
        item = _item(ref)
        before = self.read(item, full=True, known_comment_id=known_comment_id)
        if before.unreadable:
            return WriteResult(WRITE_ERROR, before, reason=before.reason)
        if not before.absent:
            return WriteResult(
                WRITE_REFUSED,
                before,
                reason=strings.t("core.lease.exists", ref=item.ref, owner=before.owner),
                comment_id=before.comment_id,
            )
        own_account = getattr(self.provider, "own_account", None)
        try:
            if own_account is not None:
                own_account(item)
            body = ownership.render(lease, self.provider.name)
            comment_id = str(self.provider.create_comment(item, body))
        except Exception as exc:  # noqa: BLE001 — reported, never raised
            return self._write_failed(item, before, exc)
        return self._confirm(item, lease, comment_id)

    def write(
        self,
        ref: Ref,
        lease: Lease,
        *,
        expect_owner: str,
        expect_state: Optional[str] = None,
        expect_changed: Optional[str] = None,
        known_comment_id: Optional[str] = None,
    ) -> WriteResult:
        """Edit the ownership comment in place to state ``lease``.

        The ``expect_*`` arguments are the lease the caller's decision was made
        on. ``expect_owner`` is its owner: the caller's own name for a change of
        state or checkouts, the previous owner's for a resume or a take-over.
        ``expect_state`` is the state it had; a caller that decided on the
        state passes it, because the same owner in another state is another
        answer — an item its owner saved may be resumed by anyone, and one it
        works may not. ``expect_changed`` is its change stamp, for a caller
        that must write over exactly the lease it read. ``None`` leaves a
        field unchecked.

        Read, refuse when the lease is no longer that one, edit, read again
        (see the module docstring). A refusal carries the lease as it is in
        ``read``, for the caller to decide on again. Never posts a comment:
        with none to edit the result is :data:`WRITE_ABSENT`, and
        :meth:`create` is the call.
        """
        item = _item(ref)
        before = self.read(item, full=True, known_comment_id=known_comment_id)
        if before.unreadable:
            return WriteResult(WRITE_ERROR, before, reason=before.reason)
        if before.absent:
            return WriteResult(
                WRITE_ABSENT,
                before,
                reason=strings.t("core.lease.absent", ref=item.ref),
            )
        if before.owner != expect_owner:
            return WriteResult(
                WRITE_REFUSED,
                before,
                reason=strings.t(
                    "core.lease.refused",
                    ref=item.ref,
                    owner=before.owner,
                    expected=expect_owner,
                ),
                comment_id=before.comment_id,
            )
        if expect_state is not None and before.state != expect_state:
            return WriteResult(
                WRITE_REFUSED,
                before,
                reason=strings.t(
                    "core.lease.refused-state",
                    ref=item.ref,
                    owner=before.owner,
                    state=before.state,
                    expected=expect_state,
                ),
                comment_id=before.comment_id,
            )
        if expect_changed is not None and before.changed != expect_changed:
            return WriteResult(
                WRITE_REFUSED,
                before,
                reason=strings.t(
                    "core.lease.refused-changed",
                    ref=item.ref,
                    owner=before.owner,
                    changed=before.changed,
                    expected=expect_changed,
                ),
                comment_id=before.comment_id,
            )
        try:
            body = ownership.render(lease, self.provider.name)
            self.provider.edit_comment(item, before.comment_id, body)
        except Exception as exc:  # noqa: BLE001 — reported, never raised
            return self._write_failed(item, before, exc)
        return self._confirm(item, lease, before.comment_id)

    @staticmethod
    def _write_failed(
        item: WorkItemRef, before: LeaseRead, exc: BaseException
    ) -> WriteResult:
        logger.debug("could not write the lease of %s: %s", item.ref, exc)
        return WriteResult(
            WRITE_ERROR,
            before,
            reason=strings.t(
                "core.lease.write-failed", ref=item.ref, error=_error(exc)
            ),
            comment_id=before.comment_id,
        )

    def _confirm(self, item: WorkItemRef, lease: Lease, comment_id: str) -> WriteResult:
        """The read after the write: did this instance's name stay?"""
        after = self.read(item, full=True)
        if after.unreadable:
            return WriteResult(
                WRITE_ERROR,
                after,
                reason=strings.t(
                    "core.lease.unconfirmed", ref=item.ref, error=after.reason
                ),
                written=True,
                comment_id=comment_id,
            )
        if after.owner != lease.owner:
            return WriteResult(
                WRITE_LOST,
                after,
                reason=strings.t(
                    "core.lease.lost",
                    ref=item.ref,
                    owner=after.owner or "-",
                    expected=lease.owner,
                ),
                written=True,
                comment_id=comment_id,
            )
        return WriteResult(WRITE_OK, after, written=True, comment_id=after.comment_id)


# -- GitHub ----------------------------------------------------------------------------


# -- what is remembered about a client -------------------------------------------------

#: How many comments' last editors one client remembers.
_EDITORS_KEPT = 2048

_MEMORY_LOCK = threading.Lock()
#: The (provider, host) pairs whose own-account failure was already logged as a
#: warning. Cleared for a pair when its lookup works again.
_WARNED: Set[Tuple[str, str]] = set()


def _memory(client: Any, kind: str) -> Dict[Any, Any]:
    """What this process learned through ``client`` and need not ask again.

    Kept on the client object, so it lives exactly as long as the credential
    it was learned with: the clients are shared per configuration
    (``GitHubClient.shared``), and the watcher, which builds a new provider
    every cycle, still asks once.
    """
    with _MEMORY_LOCK:
        store = getattr(client, "_lease_memory", None)
        if not isinstance(store, dict):
            store = {}
            try:
                setattr(client, "_lease_memory", store)
            except Exception:  # noqa: BLE001 — a client that keeps nothing asks again
                pass
        return store.setdefault(kind, {})


def _own_account(
    client: Any, provider: str, host: str, lookup: Callable[[], Any]
) -> str:
    """The account the-loop's token belongs to on ``host``; raises
    :data:`OWN_ACCOUNT_UNKNOWN` when the provider does not say.

    Remembered once known: an account does not change under a token. A failure
    is never remembered, and is logged as a warning once per host until a
    lookup works again — a token that can never answer would otherwise say so
    on every event.
    """
    known = _memory(client, "own-account")
    found = str(known.get(host) or "")
    if found:
        return found
    detail = ""
    try:
        found = str(lookup() or "")
    except Exception as exc:  # noqa: BLE001 — every failure is "not known"
        detail = _error(exc)
    key = (provider, host)
    if found:
        known[host] = found
        with _MEMORY_LOCK:
            _WARNED.discard(key)
        return found
    with _MEMORY_LOCK:
        first = key not in _WARNED
        _WARNED.add(key)
    (logger.warning if first else logger.debug)(
        "cannot tell which %s account the-loop's token belongs to%s%s. Until it "
        "can, an ownership comment by an account that is not in "
        "routing.authorizedUsers cannot be told from the-loop's own, so "
        "ownership reads as unreadable and no ownership comment is posted. If "
        "the token can never answer this (a GitHub App installation token "
        "cannot), use one that can. This is logged once, not per event.",
        provider,
        f" on {host}" if host else "",
        f" ({detail})" if detail else "",
    )
    raise LeaseProviderError(detail, code=OWN_ACCOUNT_UNKNOWN, provider=provider)


def _transient(exc: BaseException) -> bool:
    """Whether a ticket system's failure may pass: no HTTP status (a timeout, a
    refused connection), a rate limit, or a server error."""
    status = getattr(exc, "status", None)
    return not isinstance(status, int) or status == 429 or status >= 500


def _authorized_entries(config: Optional[Mapping[str, Any]]) -> List[Any]:
    routing = (config or {}).get("routing")
    entries = routing.get("authorizedUsers") if isinstance(routing, Mapping) else None
    return list(entries or [])


class GitHubLeaseProvider:
    """The lease in an issue comment, through :class:`~the_loop.ghapi.GitHubClient`.

    ``config`` is the CLI config document: ``integrations.github.api`` for the
    client and ``routing.authorizedUsers`` for the allow-list. Trusted authors
    are the token's own login and the authorized GitHub logins.
    """

    name = "github"
    supports_since = True

    def __init__(
        self,
        config: Optional[Mapping[str, Any]] = None,
        *,
        client: Optional[GitHubClient] = None,
        timeout: float = DEFAULT_TIMEOUT,
    ):
        self.client = client or GitHubClient.shared(
            GitHubApiConfig.from_cli_config(config), timeout=timeout
        )
        self.authorized = set(resolve_authorized_users(_authorized_entries(config)))
        self.hosts = tuple(trusted_hosts(config))

    def _coordinates(self, ref: WorkItemRef) -> WorkItemRef:
        """``ref``, once it is a GitHub item on a host this instance trusts.

        Every method passes here before it touches the client. One provider
        serves every item of the process, so the host is judged per call: the
        client would build a session for any host it is handed, with the token.
        """
        if ref.provider != "github":
            raise LeaseProviderError(
                code=WRONG_PROVIDER, ref=ref.ref, provider=self.name
            )
        _require_host(ref, self.hosts, _GITHUB_HOST_SETTING)
        return ref

    @staticmethod
    def _comment(found: Any) -> LeaseComment:
        return LeaseComment(
            id=found.id,
            author=found.author,
            body=found.body,
            created=found.created_at,
            updated=found.updated_at or found.created_at,
            url=found.url,
            node_id=str(getattr(found, "node_id", "") or ""),
        )

    def _do(self, call: Any) -> Any:
        try:
            return call()
        except GitHubApiError as exc:
            raise LeaseProviderError(str(exc), transient=_transient(exc)) from None

    def list_comments(self, ref: WorkItemRef, *, since: str = "") -> List[LeaseComment]:
        item = self._coordinates(ref)
        found = self._do(
            lambda: self.client.list_issue_comments_rest(
                item.owner, item.repo, item.number, since=since, host=item.host
            )
        )
        return [self._comment(c) for c in found]

    def get_comment(self, ref: WorkItemRef, comment_id: str) -> Optional[LeaseComment]:
        item = self._coordinates(ref)
        if not _is_number(str(comment_id)):
            return None
        found = self._do(
            lambda: self.client.get_issue_comment(
                item.owner, item.repo, comment_id, host=item.host
            )
        )
        # An id is unique in a repository, not on an issue: a comment of another
        # item is not this item's ownership comment.
        if found is None or found.number != str(item.number):
            return None
        return self._comment(found)

    def create_comment(self, ref: WorkItemRef, body: str) -> str:
        item = self._coordinates(ref)
        made = self._do(
            lambda: self.client.create_comment(
                item.owner, item.repo, item.number, body, host=item.host
            )
        )
        comment_id = str(made.get("id") or "")
        if not comment_id:
            raise LeaseProviderError(
                code=NO_COMMENT_ID, provider=self.name, transient=False
            )
        return comment_id

    def edit_comment(self, ref: WorkItemRef, comment_id: str, body: str) -> None:
        item = self._coordinates(ref)
        self._do(
            lambda: self.client.edit_comment(
                item.owner, item.repo, comment_id, body, host=item.host
            )
        )

    def own_account(self, ref: WorkItemRef) -> str:
        """The login the token belongs to on ``ref``'s host. Raises when GitHub
        does not say (``viewer_login`` answers ``""`` for every failure)."""
        item = self._coordinates(ref)
        return _own_account(
            self.client,
            self.name,
            item.host,
            lambda: self.client.viewer_login(item.host),
        )

    def is_trusted_author(self, ref: WorkItemRef, author: str) -> bool:
        """The allow-list first — on GitHub the-loop usually posts as the
        operator, an authorized login, and nothing is looked up (the handoff
        record is admitted the same way). Only an author who is not on it is
        compared with the token's own login, and that comparison raises rather
        than answer "no" when the login cannot be read."""
        if not author:
            return False
        if author in self.authorized:
            return True
        return author == self.own_account(ref)

    def last_editor(self, ref: WorkItemRef, comment: LeaseComment) -> Optional[str]:
        """The login that made the latest edit of ``comment``; ``""`` when
        GitHub names nobody for it (a deleted account); ``None`` when GitHub
        records no edit of the comment at all.

        The REST listing does not say, so the comment's GraphQL node is asked.
        The rule is about *who*, never about *when*: no edit recorded, and the
        author's trust decides; an edit recorded, and the editor of the latest
        one must be trusted. The edit's time is not compared with the
        comment's change time — the two come from different GitHub APIs, and a
        change time that moves without an edit of the body would otherwise
        leave the item unreadable for good. A lookup that fails raises, which
        the store reads as unreadable and a worker tries again.

        A recorded edit is remembered per comment and change time, so a check
        that finds nothing new asks nothing. "No edit recorded" is not
        remembered: it is the one answer that a later look may correct.
        """
        item = self._coordinates(ref)
        known = _memory(self.client, "editors")
        key = (item.host, item.owner, item.repo, comment.id, comment.updated)
        if key in known:
            return str(known[key])
        if not comment.node_id:
            raise LeaseProviderError(code=EDITOR_UNKNOWN)
        editor, edited_at = self._do(
            lambda: self.client.comment_last_editor(comment.node_id, host=item.host)
        )
        if not edited_at:
            return None
        if len(known) >= _EDITORS_KEPT:
            known.clear()
        known[key] = str(editor or "")
        return str(editor or "")


# -- Jira ------------------------------------------------------------------------------


class JiraLeaseProvider:
    """The lease in a Jira comment, through :class:`~the_loop.jiraapi.JiraClient`.

    Trusted authors are the client's own account and the Jira ids on the
    allow-list. Jira's comment listing cannot be asked what changed since a
    time, so every read of a Jira item is a full read.
    """

    name = "jira"
    supports_since = False

    def __init__(
        self,
        config: Optional[Mapping[str, Any]] = None,
        *,
        client: Optional[JiraClient] = None,
        timeout: float = DEFAULT_TIMEOUT,
    ):
        self.client = client or JiraClient.shared(
            JiraApiConfig.from_cli_config(dict(config or {})), timeout=timeout
        )
        self.principals = parse_authorized_users(_authorized_entries(config))

    def _key(self, ref: WorkItemRef) -> str:
        api = self.client.config
        if ref.provider != "jira":
            raise LeaseProviderError(
                code=WRONG_PROVIDER, ref=ref.ref, provider=self.name
            )
        if not api.configured:
            raise LeaseProviderError(
                code=NOT_CONFIGURED, ref=ref.ref, provider=self.name
            )
        _require_host(ref, (api.site,), _JIRA_HOST_SETTING)
        try:
            return issue_key_for(ref.ref, api)
        except JiraApiError as exc:
            raise LeaseProviderError(str(exc), transient=False) from None

    @staticmethod
    def _comment(found: Any) -> LeaseComment:
        return LeaseComment(
            id=found.id,
            author=found.author_id,
            body=found.body_md,
            created=found.created,
            updated=found.updated or found.created,
            url=found.url,
            # Jira states who updated a comment beside who wrote it; a comment
            # that does not is edited by nobody the store can trust.
            editor=str(getattr(found, "update_author_id", "") or ""),
        )

    def _do(self, call: Any) -> Any:
        try:
            return call()
        except JiraApiError as exc:
            raise LeaseProviderError(str(exc), transient=_transient(exc)) from None

    def list_comments(self, ref: WorkItemRef, *, since: str = "") -> List[LeaseComment]:
        key = self._key(ref)
        found = [self._comment(c) for c in self._do(lambda: self.client.comments(key))]
        if not since:
            return found
        return [c for c in found if _changed_at(c) >= _when(since)]

    def get_comment(self, ref: WorkItemRef, comment_id: str) -> Optional[LeaseComment]:
        key = self._key(ref)
        if not _is_number(str(comment_id)):
            return None
        found = self._do(lambda: self.client.comment(key, str(comment_id)))
        return self._comment(found) if found is not None else None

    def create_comment(self, ref: WorkItemRef, body: str) -> str:
        key = self._key(ref)
        made = self._do(lambda: self.client.add_comment(key, body))
        if not made.id:
            raise LeaseProviderError(
                code=NO_COMMENT_ID, provider=self.name, transient=False
            )
        return str(made.id)

    def edit_comment(self, ref: WorkItemRef, comment_id: str, body: str) -> None:
        key = self._key(ref)
        self._do(lambda: self.client.edit_comment(key, str(comment_id), body))

    def own_account(self, ref: WorkItemRef) -> str:
        """The client's own account id. Raises when Jira does not say."""
        self._key(ref)
        return _own_account(
            self.client,
            self.name,
            str(getattr(self.client.config, "site", "") or ""),
            self.client.myself,
        )

    def is_trusted_author(self, ref: WorkItemRef, author: str) -> bool:
        """The allow-list first; an account that is not on it is compared with
        the client's own, and that comparison raises rather than answer "no"
        when the own account cannot be read."""
        if not author:
            return False
        if is_authorized_on("jira", author, self.principals):
            return True
        return author == self.own_account(ref)


# -- choosing one ----------------------------------------------------------------------

#: The setting that names the instance's own host, for the refusal's sentence.
_GITHUB_HOST_SETTING = "integrations.github.host"
_JIRA_HOST_SETTING = "integrations.jira.site"


def _host_refusal(
    ref: WorkItemRef, hosts: Sequence[str], setting: str
) -> Optional[LeaseProviderError]:
    known = [str(host).lower() for host in hosts if host]
    if ref.host.lower() in known:
        return None
    return LeaseProviderError(
        code=UNTRUSTED_HOST,
        transient=False,
        ref=ref.ref,
        host=ref.host,
        hosts=", ".join(known),
        setting=setting,
    )


def _require_host(ref: WorkItemRef, hosts: Sequence[str], setting: str) -> None:
    refused = _host_refusal(ref, hosts, setting)
    if refused is not None:
        raise refused


def untrusted_host(
    ref: Ref, config: Optional[Mapping[str, Any]] = None
) -> Optional[LeaseProviderError]:
    """Why nothing may be sent to ``ref``'s host, or ``None`` when it is one
    this instance is configured for.

    A ref is text a caller typed, or text read from a record: its host is
    whatever that text says. A request to it carries the instance's credential,
    so the host must be one the operator configured — for GitHub, github.com or
    the instance's own host (:func:`the_loop.ghhost.trusted_hosts`); for Jira,
    the configured site. A Jira item on an instance with no Jira site is not
    judged here: the provider refuses it as not configured.

    Reads configuration only. Every caller that would build a client for the
    item asks this first, and the providers ask again on every call.
    """
    item = _item(ref)
    if item.provider == "github":
        return _host_refusal(item, trusted_hosts(config), _GITHUB_HOST_SETTING)
    if item.provider == "jira":
        site = JiraApiConfig.from_cli_config(dict(config or {})).site
        return _host_refusal(item, (site,), _JIRA_HOST_SETTING) if site else None
    return None


def provider_for(
    ref: Ref,
    config: Optional[Mapping[str, Any]] = None,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    github_client: Optional[GitHubClient] = None,
    jira_client: Optional[JiraClient] = None,
) -> LeaseProvider:
    """The provider for ``ref``'s ticket system; :class:`ValueError` for a
    malformed ref or a system that keeps no lease.

    A ref on a host this instance is not configured for raises
    :class:`LeaseProviderError` (:data:`UNTRUSTED_HOST`) before a provider or a
    client exists (:func:`untrusted_host`)."""
    item = _item(ref)
    refused = untrusted_host(item, config)
    if refused is not None:
        raise refused
    if item.provider == "github":
        return GitHubLeaseProvider(config, client=github_client, timeout=timeout)
    if item.provider == "jira":
        return JiraLeaseProvider(config, client=jira_client, timeout=timeout)
    raise ValueError(f"{item.ref}: no ownership comment on provider {item.provider!r}")


def store_for(
    ref: Ref,
    config: Optional[Mapping[str, Any]] = None,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    github_client: Optional[GitHubClient] = None,
    jira_client: Optional[JiraClient] = None,
) -> LeaseStore:
    """The lease store for ``ref``, on its own ticket system (``config`` is the
    CLI config document)."""
    return LeaseStore(
        provider_for(
            ref,
            config,
            timeout=timeout,
            github_client=github_client,
            jira_client=jira_client,
        )
    )
