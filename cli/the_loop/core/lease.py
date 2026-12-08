"""The ownership lease: one comment on the ticket, found, created and edited
in place (issue-566, design § The ownership check and its lifecycle).

:mod:`the_loop.ownership` is the comment's text. This module is the comment on a
ticket:

* :class:`LeaseProvider` — the five things the store asks of a ticket system,
  with :class:`GitHubLeaseProvider` and :class:`JiraLeaseProvider`. A test or a
  second instance in a test injects its own (``tests/checkpoint_fakes.py``).
* :class:`LeaseStore` — :meth:`~LeaseStore.read`, :meth:`~LeaseStore.create` and
  :meth:`~LeaseStore.write`, the same on every provider.

**Which comment counts (R4.7, abuse case 1).** A comment that carries the
ownership marker *and* whose author, by the provider's own metadata, is
the-loop's account or an authorized user. The text of a comment is never
evidence of who wrote it: anyone can paste a marker and an attribution line. Of
the comments that count, the most recently updated one is the lease and the rest
are reported as duplicates. If that newest one does not parse, ownership is
unreadable; no older comment is guessed from.

**Failing closed (R4.9, R7.8).** No method here raises for a provider failure.
A read answers ``found``, ``absent`` or ``unreadable``, and "could not look" is
always the last, never ``absent``: a caller that cannot read ownership must not
act. A write answers ``ok`` only when the comment was read back naming the
instance that wrote it.

**A write is read, write, read again.** Neither provider edits a comment on a
condition, so :meth:`LeaseStore.write` reads the lease, refuses when the owner is
no longer the one the caller decided on, edits the comment in place, and reads
again. Not finding its own name there, it reports ``lost``. This narrows the
window between two writers and does not close it (design § Open questions).

Every provider call is bounded: a provider is built on a client that has a
request timeout (``timeout=``, 30 seconds by default).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple, Union

from .. import ownership, strings
from ..authz import is_authorized_on, resolve_authorized_users
from ..ghapi import GitHubApiConfig, GitHubApiError, GitHubClient
from ..identity import parse_authorized_users
from ..jiraapi import JiraApiConfig, JiraApiError, JiraClient, issue_key_for
from ..ownership import Checkout, Lease
from ..sessions.registry import WorkItemRef

logger = logging.getLogger("the-loop.lease")

__all__ = [
    "ABSENT",
    "FOUND",
    "GitHubLeaseProvider",
    "JiraLeaseProvider",
    "LeaseComment",
    "LeaseCopy",
    "LeaseProvider",
    "LeaseProviderError",
    "LeaseRead",
    "LeaseStore",
    "UNREADABLE",
    "WRITE_ABSENT",
    "WRITE_ERROR",
    "WRITE_LOST",
    "WRITE_OK",
    "WRITE_REFUSED",
    "WriteResult",
    "provider_for",
    "store_for",
]

DEFAULT_TIMEOUT = 30.0

Ref = Union[str, WorkItemRef]


class LeaseProviderError(Exception):
    """A ticket system could not be read or written."""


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
        account or an authorized user."""
        ...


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
    newest valid comment does not parse; ``reason`` says which). A caller treats
    unreadable as "do not act".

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
    * :data:`WRITE_REFUSED` — nothing written: the owner is not the expected one
      (``write``), or a comment already exists (``create``).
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


def _newest_first(comment: LeaseComment) -> Tuple[datetime, int, str]:
    serial = int(comment.id) if comment.id.isdigit() else 0
    return (_changed_at(comment), serial, comment.id)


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


class LeaseStore:
    """The ownership lease of any work item on one ticket system."""

    def __init__(self, provider: LeaseProvider):
        self.provider = provider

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

        A malformed ``ref`` is the caller's mistake and raises :class:`ValueError`.
        """
        item = _item(ref)
        try:
            cheap = (
                not full
                and bool(known_comment_id)
                and bool(since)
                and self.provider.supports_since
            )
            if cheap:
                found = self._changed(item, str(known_comment_id), str(since))
                if found is not None:
                    return found
            comments = self.provider.list_comments(item)
            return self._decide(item, comments, full=True, cursor=_cursor(comments))
        except Exception as exc:  # noqa: BLE001 — every failure is "unreadable"
            logger.debug("could not read the lease of %s: %s", item.ref, exc)
            return LeaseRead(
                UNREADABLE,
                reason=strings.t(
                    "core.lease.read-failed", ref=item.ref, error=_error(exc)
                ),
            )

    def _changed(
        self, item: WorkItemRef, known_id: str, since: str
    ) -> Optional[LeaseRead]:
        """The cheap read, or ``None`` when only a full read will do."""
        known = self.provider.get_comment(item, known_id)
        if known is None or not self._counts(item, known):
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
        )

    def _counts(self, item: WorkItemRef, comment: LeaseComment) -> bool:
        """Marked, and by an author the provider's metadata lets us trust. An
        author-less comment (a deleted account) counts for nothing."""
        return (
            ownership.is_marked(comment.body, self.provider.name)
            and bool(comment.author)
            and self.provider.is_trusted_author(item, comment.author)
        )

    def _decide(
        self,
        item: WorkItemRef,
        comments: Sequence[LeaseComment],
        *,
        full: bool,
        cursor: str,
    ) -> LeaseRead:
        valid = sorted(
            (c for c in comments if self._counts(item, c)),
            key=_newest_first,
            reverse=True,
        )
        if not valid:
            return LeaseRead(ABSENT, full=full, cursor=cursor)
        newest, older = valid[0], valid[1:]
        parsed = ownership.parse(newest.body, self.provider.name)
        duplicates = tuple(
            LeaseCopy(
                comment_id=c.id,
                author=c.author,
                updated=c.updated or c.created,
                url=c.url,
                lease=ownership.parse(c.body, self.provider.name).lease,
            )
            for c in older
        )
        return LeaseRead(
            FOUND if parsed.lease is not None else UNREADABLE,
            lease=parsed.lease,
            comment_id=newest.id,
            comment_url=newest.url,
            author=newest.author,
            updated=newest.updated or newest.created,
            duplicates=duplicates,
            reason=parsed.reason,
            full=full,
            cursor=cursor,
        )

    # -- writing -----------------------------------------------------------------

    def create(self, ref: Ref, lease: Lease) -> WriteResult:
        """Post the ownership comment of an item that has none.

        Reads first: when a valid ownership comment exists, nothing is posted and
        the result is :data:`WRITE_REFUSED` with that comment in ``read`` — the
        caller then decides whether to :meth:`write`. After posting, reads again
        and reports :data:`WRITE_LOST` when the lease names another instance
        (two instances created at the same moment, and the other's is newer).
        """
        item = _item(ref)
        before = self.read(item, full=True)
        if before.unreadable:
            return WriteResult(WRITE_ERROR, before, reason=before.reason)
        if not before.absent:
            return WriteResult(
                WRITE_REFUSED,
                before,
                reason=strings.t("core.lease.exists", ref=item.ref, owner=before.owner),
                comment_id=before.comment_id,
            )
        try:
            body = ownership.render(lease, self.provider.name)
            comment_id = str(self.provider.create_comment(item, body))
        except Exception as exc:  # noqa: BLE001 — reported, never raised
            return self._write_failed(item, before, exc)
        return self._confirm(item, lease, comment_id)

    def write(self, ref: Ref, lease: Lease, *, expect_owner: str) -> WriteResult:
        """Edit the ownership comment in place to state ``lease``.

        ``expect_owner`` is the owner the caller's decision was made on: its own
        name for a change of state or checkouts, the previous owner's for a
        resume or a take-over. Read, refuse when the owner is another, edit, read
        again (see the module docstring). Never posts a comment: with none to
        edit the result is :data:`WRITE_ABSENT`, and :meth:`create` is the call.
        """
        item = _item(ref)
        before = self.read(item, full=True)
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
        self._viewers: Dict[str, str] = {}

    @staticmethod
    def _coordinates(ref: WorkItemRef) -> WorkItemRef:
        if ref.provider != "github":
            raise LeaseProviderError(f"{ref.ref} is not a GitHub work item")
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
        )

    def _do(self, call: Any) -> Any:
        try:
            return call()
        except GitHubApiError as exc:
            raise LeaseProviderError(str(exc)) from None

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
        if not str(comment_id).isdigit():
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
            raise LeaseProviderError("GitHub answered without the new comment's id")
        return comment_id

    def edit_comment(self, ref: WorkItemRef, comment_id: str, body: str) -> None:
        item = self._coordinates(ref)
        self._do(
            lambda: self.client.edit_comment(
                item.owner, item.repo, comment_id, body, host=item.host
            )
        )

    def is_trusted_author(self, ref: WorkItemRef, author: str) -> bool:
        if not author:
            return False
        if author in self.authorized:
            return True
        # The token's own login, per host and only once it is known: an
        # unreadable login leaves the allow-list as the only test.
        viewer = self._viewers.get(ref.host)
        if not viewer:
            viewer = self.client.viewer_login(ref.host)
            if viewer:
                self._viewers[ref.host] = viewer
        return bool(viewer) and author == viewer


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
            raise LeaseProviderError(f"{ref.ref} is not a Jira work item")
        if not api.configured:
            raise LeaseProviderError(
                f"{ref.ref} is a Jira work item, and integrations.jira is not "
                "configured on this instance"
            )
        try:
            return issue_key_for(ref.ref, api)
        except JiraApiError as exc:
            raise LeaseProviderError(str(exc)) from None

    @staticmethod
    def _comment(found: Any) -> LeaseComment:
        return LeaseComment(
            id=found.id,
            author=found.author_id,
            body=found.body_md,
            created=found.created,
            updated=found.updated or found.created,
            url=found.url,
        )

    def _do(self, call: Any) -> Any:
        try:
            return call()
        except JiraApiError as exc:
            raise LeaseProviderError(str(exc)) from None

    def list_comments(self, ref: WorkItemRef, *, since: str = "") -> List[LeaseComment]:
        key = self._key(ref)
        found = [self._comment(c) for c in self._do(lambda: self.client.comments(key))]
        if not since:
            return found
        return [c for c in found if _changed_at(c) >= _when(since)]

    def get_comment(self, ref: WorkItemRef, comment_id: str) -> Optional[LeaseComment]:
        key = self._key(ref)
        if not str(comment_id).isdigit():
            return None
        found = self._do(lambda: self.client.comment(key, str(comment_id)))
        return self._comment(found) if found is not None else None

    def create_comment(self, ref: WorkItemRef, body: str) -> str:
        key = self._key(ref)
        made = self._do(lambda: self.client.add_comment(key, body))
        if not made.id:
            raise LeaseProviderError("Jira answered without the new comment's id")
        return str(made.id)

    def edit_comment(self, ref: WorkItemRef, comment_id: str, body: str) -> None:
        key = self._key(ref)
        self._do(lambda: self.client.edit_comment(key, str(comment_id), body))

    def is_trusted_author(self, ref: WorkItemRef, author: str) -> bool:
        if not author:
            return False
        if is_authorized_on("jira", author, self.principals):
            return True
        try:
            me = self.client.myself()
        except JiraApiError as exc:
            # Unreadable: the allow-list stays the only test (fail closed).
            logger.debug("could not read the Jira account's own id: %s", exc)
            return False
        return bool(me) and author == me


# -- choosing one ----------------------------------------------------------------------


def provider_for(
    ref: Ref,
    config: Optional[Mapping[str, Any]] = None,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    github_client: Optional[GitHubClient] = None,
    jira_client: Optional[JiraClient] = None,
) -> LeaseProvider:
    """The provider for ``ref``'s ticket system; :class:`ValueError` for a
    malformed ref or a system that keeps no lease."""
    item = _item(ref)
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
