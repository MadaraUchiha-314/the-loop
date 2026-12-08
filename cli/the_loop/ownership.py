"""The ownership comment's text (issue-566, design § Persisted formats).

One comment on a work item says which instance works it. This module is that
comment's format and nothing else: :func:`render` writes it, :func:`parse` reads
it. Finding the comment on a ticket, checking who wrote it and editing it in
place are :mod:`the_loop.core.lease`.

The comment, on GitHub::

    the-loop ownership (this comment is edited in place)

    Owner: laptop
    State: working
    Changed: 2026-12-07T18:02:11Z
    Checkout: work item | octo/repo | the-loop/issue-15
    Checkout: PR #17 | octo/repo | the-loop/issue-15-impl

    🤖 _the-loop, autonomous comment_
    <!-- the-loop:agent-comment -->
    <!-- the-loop:ownership -->

Two invisible markers: the agent-comment marker (:mod:`the_loop.authz`), so no
instance takes the comment for an event, and :data:`OWNERSHIP_MARKER`, which says
what the comment is for. The marker carries no payload, because Jira keeps a
marker's name and drops a payload; the facts are the visible lines, so a person
and the parser read the same text. On Jira, which has no hidden text, both
markers are the bracketed sentinels the-loop's other markers take there
(:mod:`the_loop.jiraformat`).

The grammar is strict, and a marked comment that does not fit it is
**unreadable**, never guessed at: the owner must be an instance name
(:data:`the_loop.instance.NAME_RE`), the state one of two words, the time a UTC
second, each checkout's label one of two closed forms. A repository and a branch
are kept as the text they are; whether git may be given them is decided where
they are used.

The data model is the whole of what the comment may hold (R4.6): there is no
field for a filesystem path, a host name, a harness conversation id, a tmux
target or a credential, and :func:`render` refuses a value that would add a line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from . import strings
from .authz import mark_self_authored, mark_self_authored_on_jira
from .instance import NAME_RE

__all__ = [
    "Checkout",
    "FIELDS",
    "JIRA_OWNERSHIP_MARKER",
    "LABEL_WORK_ITEM",
    "Lease",
    "MAX_CHECKOUTS",
    "OWNERSHIP_MARKER",
    "Parsed",
    "STATES",
    "STATE_SAVED",
    "STATE_WORKING",
    "is_marked",
    "now",
    "parse",
    "render",
]

#: Names the comment's purpose; the system finds the comment by it. Like the
#: agent-comment marker, its spelling must never change once shipped.
OWNERSHIP_MARKER = "<!-- the-loop:ownership -->"
#: What Jira shows for it, and what a comment read back from Jira carries when
#: the-loop's own account did not write it (:func:`the_loop.jiraformat.from_jira`).
JIRA_OWNERSHIP_MARKER = "[the-loop:ownership]"

STATE_WORKING = "working"
STATE_SAVED = "saved"
STATES = (STATE_WORKING, STATE_SAVED)

#: The field names, in the order the comment states them. They are the format,
#: read by machines on every instance, so they are not translated.
FIELDS = ("Owner", "State", "Changed", "Checkout")

#: A checkout's label for the work item's own checkout.
LABEL_WORK_ITEM = "work item"
_LABEL_PR = re.compile(r"^PR #([1-9][0-9]{0,9})$")

#: More checkout lines than this is not a comment the-loop wrote.
MAX_CHECKOUTS = 64

_SEPARATOR = " | "
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_TIME_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
#: A repository or branch as the comment can carry it: one run of printable,
#: non-space characters. Not a judgement of the name (see the module docstring).
_NAME = re.compile(r"^[^\s\x00-\x1f\x7f]+$")
_FIELD_LINE = re.compile(rf"^(?:{'|'.join(FIELDS)}):")
#: Every ASCII punctuation character: Markdown lets each be backslash-escaped.
_PUNCTUATION = re.compile(r"([!-/:-@\[-`{-~])")


@dataclass(frozen=True)
class Checkout:
    """One checkout of the item: what it is for, and where its work is in git."""

    label: str  # "work item" or "PR #<n>"
    repository: str  # <owner>/<repo>, kept as data
    branch: str  # kept as data

    @classmethod
    def work_item(cls, repository: str, branch: str) -> "Checkout":
        return cls(LABEL_WORK_ITEM, repository, branch)

    @classmethod
    def pull_request(cls, number: int, repository: str, branch: str) -> "Checkout":
        return cls(f"PR #{int(number)}", repository, branch)

    @property
    def pr_number(self) -> Optional[int]:
        """The pull request this checkout serves; ``None`` for the work item's own."""
        match = _LABEL_PR.match(self.label)
        return int(match.group(1)) if match else None


@dataclass(frozen=True)
class Lease:
    """What the ownership comment states — all of it (R4.2, R4.6)."""

    owner: str  # an instance name
    state: str  # STATE_WORKING | STATE_SAVED
    changed: str  # UTC, to the second: 2026-12-07T18:02:11Z
    checkouts: Tuple[Checkout, ...] = ()


@dataclass(frozen=True)
class Parsed:
    """What :func:`parse` made of a comment body.

    ``marked`` false: not an ownership comment. ``marked`` with a ``lease``: one
    that reads. ``marked`` without: **unreadable**, and ``reason`` says why in
    words that never repeat the comment's own text.
    """

    marked: bool
    lease: Optional[Lease] = None
    reason: str = ""

    @property
    def unreadable(self) -> bool:
        return self.marked and self.lease is None


def now() -> str:
    """The present, as the comment's ``Changed`` line states a time."""
    return datetime.now(timezone.utc).strftime(_TIME_FORMAT)


# -- reading ------------------------------------------------------------------------


def _lines(body: Optional[str]) -> List[str]:
    text = (body or "").replace("\r\n", "\n").replace("\r", "\n")
    return [line.rstrip() for line in text.split("\n")]


def _markers(provider: str) -> Tuple[str, ...]:
    # A Jira body reads with the hidden marker when the-loop's own account wrote
    # it and with the visible sentinel otherwise. On GitHub the sentinel is text
    # anyone may type in passing, so it marks nothing there.
    if provider == "jira":
        return (OWNERSHIP_MARKER, JIRA_OWNERSHIP_MARKER)
    return (OWNERSHIP_MARKER,)


def is_marked(body: Optional[str], provider: str = "github") -> bool:
    """Whether ``body`` carries the ownership marker on a line of its own.

    A quoted marker (``> <!-- … -->``) or one inside a sentence marks nothing: a
    reply that quotes the comment is not a second ownership comment.
    """
    markers = _markers(provider)
    return any(line in markers for line in _lines(body))


def _time_ok(value: str) -> bool:
    if not _TIME_RE.match(value):
        return False
    try:
        datetime.strptime(value, _TIME_FORMAT)
    except ValueError:
        return False
    return True


def _label_ok(label: str) -> bool:
    return label == LABEL_WORK_ITEM or bool(_LABEL_PR.match(label))


def _checkout(value: str) -> Optional[Checkout]:
    parts = value.split(_SEPARATOR)
    if len(parts) != 3:
        return None
    label, repository, branch = parts
    if not (_label_ok(label) and _NAME.match(repository) and _NAME.match(branch)):
        return None
    return Checkout(label, repository, branch)


def _value(line: str, field: str) -> Optional[str]:
    prefix = f"{field}: "
    return line[len(prefix) :] if line.startswith(prefix) else None


def _missing(field: str) -> Parsed:
    return Parsed(
        marked=True, reason=strings.t("ownership.unreadable.missing", field=field)
    )


def _bad_value(field: str) -> Parsed:
    return Parsed(
        marked=True, reason=strings.t("ownership.unreadable.value", field=field)
    )


def parse(body: Optional[str], provider: str = "github") -> Parsed:
    """``body`` as an ownership comment read from ``provider``.

    The fields are one block of lines: ``Owner``, ``State``, ``Changed``, then
    any number of ``Checkout`` lines, ended by an empty line. The heading above
    the block and the attribution below it are for people and are not read. A
    field line anywhere outside the block makes the comment unreadable, so no
    second statement of the owner can sit further down.
    """
    if not is_marked(body, provider):
        return Parsed(marked=False)
    lines = _lines(body)
    start = next(
        (i for i, line in enumerate(lines) if _value(line, FIELDS[0]) is not None),
        None,
    )
    if start is None:
        return _missing(FIELDS[0])
    end = next((i for i in range(start, len(lines)) if not lines[i]), len(lines))
    if any(_FIELD_LINE.match(line) for line in lines[:start] + lines[end:]):
        return Parsed(marked=True, reason=strings.t("ownership.unreadable.repeated"))
    block = lines[start:end]

    values: List[str] = []
    for position, field in enumerate(FIELDS[:3]):
        value = _value(block[position], field) if position < len(block) else None
        if value is None:
            return _missing(field)
        values.append(value)
    owner, state, changed = values
    if not NAME_RE.fullmatch(owner):
        return _bad_value(FIELDS[0])
    if state not in STATES:
        return _bad_value(FIELDS[1])
    if not _time_ok(changed):
        return _bad_value(FIELDS[2])

    if len(block) - 3 > MAX_CHECKOUTS:
        return _bad_value(FIELDS[3])
    checkouts: List[Checkout] = []
    for line in block[3:]:
        value = _value(line, FIELDS[3])
        if value is None:
            return Parsed(marked=True, reason=strings.t("ownership.unreadable.line"))
        checkout = _checkout(value)
        if checkout is None:
            return _bad_value(FIELDS[3])
        checkouts.append(checkout)
    return Parsed(marked=True, lease=Lease(owner, state, changed, tuple(checkouts)))


# -- writing ------------------------------------------------------------------------


def _check(lease: Lease) -> None:
    """Refuse a lease whose comment would not parse back to it."""
    if not isinstance(lease.owner, str) or not NAME_RE.fullmatch(lease.owner):
        raise ValueError(f"not an instance name: {lease.owner!r}")
    if lease.state not in STATES:
        raise ValueError(f"not an ownership state: {lease.state!r}")
    if not isinstance(lease.changed, str) or not _time_ok(lease.changed):
        raise ValueError(f"not a UTC time to the second: {lease.changed!r}")
    if len(lease.checkouts) > MAX_CHECKOUTS:
        raise ValueError(f"more than {MAX_CHECKOUTS} checkouts")
    for checkout in lease.checkouts:
        line = _SEPARATOR.join((checkout.label, checkout.repository, checkout.branch))
        if _checkout(line) != checkout:
            raise ValueError(
                f"not a checkout the ownership comment can state: {line!r}"
            )


def _escaped(text: str) -> str:
    return _PUNCTUATION.sub(r"\\\1", text)


def render(lease: Lease, provider: str = "github") -> str:
    """The ownership comment for ``lease``, as the body to post on ``provider``.

    GitHub returns a body as it was sent, so the GitHub form is the plain text.
    A Jira body is Markdown that :mod:`the_loop.jiraformat` converts on the way
    out and back, so a checkout's values are escaped there: a branch named
    ``feat/_wip_`` must not come back as emphasis. Raises :class:`ValueError` for
    a lease the grammar would not read back.
    """
    _check(lease)
    jira = provider == "jira"
    lines = [
        strings.t("ownership.comment.heading"),
        "",
        f"{FIELDS[0]}: {lease.owner}",
        f"{FIELDS[1]}: {lease.state}",
        f"{FIELDS[2]}: {lease.changed}",
    ]
    for checkout in lease.checkouts:
        parts = (checkout.label, checkout.repository, checkout.branch)
        if jira:
            parts = tuple(_escaped(part) for part in parts)
        lines.append(f"{FIELDS[3]}: {_SEPARATOR.join(parts)}")
    fields = "\n".join(lines)
    if jira:
        # Its own paragraph, followed only by the attribution: where jiraformat
        # restores a sentinel to the hidden marker for the-loop's own comment.
        return mark_self_authored_on_jira(f"{fields}\n\n{OWNERSHIP_MARKER}")
    return f"{mark_self_authored(fields).rstrip()}\n{OWNERSHIP_MARKER}\n"
