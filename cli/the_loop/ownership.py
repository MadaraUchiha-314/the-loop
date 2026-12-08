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

**What is an ownership comment.** A comment whose WHOLE body is the form
:func:`render` writes: the heading, an empty line, ``Owner``, ``State`` and
``Changed`` in that order, any number of ``Checkout`` lines, an empty line, and
the-loop's attribution with the two markers. Nothing before, nothing between,
nothing after but white space; line endings may be ``\r\n``. The values are
strict too: the owner must be an instance name
(:data:`the_loop.instance.NAME_RE`), the state one of two words, the time a UTC
second in ASCII digits, each checkout's label one of two closed forms. A
repository and a branch are kept as the text they are; whether git may be given
them is decided where they are used.

A body that carries the marker and is not that form — the comment quoted in a
code fence, prose added under the fields, a field stated twice — is **not an
ownership comment**: :func:`parse` answers ``marked`` with no lease, and the
lease store ignores it. Otherwise an authorized person who quotes the comment in
a reply, or a session that pastes its source, would post a newer "ownership
comment" and change the owner, or make ownership unreadable for every instance,
without meaning to. Nothing is ever guessed from a body that is not the form.

**A damaged ownership comment** is told from a mention of one by the body
itself (:func:`has_skeleton`), so every reader tells it the same way: the
heading on the first line and the closing markers on the last lines, where
:func:`render` puts them, with something between them that is not the form — a
note added under the fields, a field changed by hand. The lease store
(:mod:`the_loop.core.lease`) reads such a comment as **unreadable**, because it
is the real comment damaged. A body that carries the marker anywhere else — in
a code fence, in a block quote, in a longer message — has no skeleton and is
ignored.

Work is bounded: a body longer than :data:`MAX_BODY` characters is never split
or matched, only searched for the marker.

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
from .authz import (
    JIRA_SELF_ATTRIBUTION,
    SELF_COMMENT_ATTRIBUTION,
    SELF_COMMENT_MARKER,
    mark_self_authored,
    mark_self_authored_on_jira,
)
from .instance import NAME_RE

__all__ = [
    "Checkout",
    "FIELDS",
    "JIRA_OWNERSHIP_MARKER",
    "LABEL_WORK_ITEM",
    "Lease",
    "MAX_BODY",
    "MAX_CHECKOUTS",
    "OWNERSHIP_MARKER",
    "Parsed",
    "STATES",
    "STATE_SAVED",
    "STATE_WORKING",
    "has_skeleton",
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
_LABEL_PR = re.compile(r"^PR #([1-9][0-9]{0,9})$", re.ASCII)

#: More checkout lines than this is not a comment the-loop wrote.
MAX_CHECKOUTS = 64

#: A longer body is not an ownership comment and is not parsed. The longest one
#: :func:`render` can write is far shorter, and both ticket systems cap a
#: comment near this size.
MAX_BODY = 64 * 1024

_SEPARATOR = " | "
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
# ASCII digits only: ``\d`` also matches the digits of other scripts, which
# ``strptime`` would then read as a time.
_TIME_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$", re.ASCII
)
#: A repository or branch as the comment can carry it: one run of printable,
#: non-space characters. Not a judgement of the name (see the module docstring).
_NAME = re.compile(r"^[^\s\x00-\x1f\x7f]+$")
_FIELD_LINE = re.compile(rf"^(?:{'|'.join(FIELDS)}):", re.ASCII)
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

    ``lease`` set: the body is an ownership comment, whole, and this is what it
    states. ``marked`` without a lease: the body carries the marker on a line
    of its own and is not the form — a quotation, a damaged comment — and
    ``reason`` says how, in words that never repeat the comment's own text.
    ``marked`` false: the marker is not there at all.
    """

    marked: bool
    lease: Optional[Lease] = None
    reason: str = ""

    @property
    def unreadable(self) -> bool:
        """Marked, and not the form. Whether that makes *ownership* unreadable
        is the lease store's rule (the module docstring)."""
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

    A quoted marker (``> <!-- … -->``) or one inside a sentence marks nothing.
    A marked body is an ownership comment only when :func:`parse` reads a lease
    from it.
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


def _not_the_form() -> Parsed:
    return Parsed(marked=True, reason=strings.t("ownership.unreadable.form"))


def _endings(provider: str) -> Tuple[Tuple[str, ...], ...]:
    """The lines that may close the comment, after the last field.

    On GitHub one: the attribution and the two hidden markers, as
    :func:`render` writes them. A Jira body is read back through
    :mod:`the_loop.jiraformat`, with the ownership marker hidden again when
    the-loop's own account wrote the comment and left as the sentinel otherwise.
    """
    if provider == "jira":
        return tuple(
            ("", marker, "", JIRA_SELF_ATTRIBUTION) for marker in _markers(provider)
        )
    return (("", SELF_COMMENT_ATTRIBUTION, SELF_COMMENT_MARKER, OWNERSHIP_MARKER),)


def has_skeleton(body: Optional[str], provider: str = "github") -> bool:
    """Whether ``body`` has the ownership comment's skeleton: the heading on
    its first line, as :func:`render` writes it, and the ownership marker on a
    line of its own anywhere below. What else the body holds is not looked at.

    This is the lease store's test for "the real comment, damaged": a body
    that has the skeleton and that :func:`parse` reads no lease from. It must
    hold wherever a person typed into the comment — between the fields, or
    after the markers — because a damaged comment that one reader ignored
    would read as "no owner" to it. A body that only quotes the comment —
    after a sentence, in a code fence, in a block quote — fails the test,
    because its first line is then not the heading. A body longer than
    :data:`MAX_BODY` has no skeleton.
    """
    text = body or ""
    if len(text) > MAX_BODY:
        return False
    lines = _lines(text)
    if len(lines) < 2 or lines[0] != strings.t("ownership.comment.heading"):
        return False
    markers = _markers(provider)
    return any(line.strip() in markers for line in lines[1:])


def parse(body: Optional[str], provider: str = "github") -> Parsed:
    """``body`` as an ownership comment read from ``provider``.

    A lease only when the whole body is the rendered form (the module
    docstring): the heading on the first line, an empty line, ``Owner``,
    ``State``, ``Changed``, the ``Checkout`` lines, then exactly one of
    :func:`_endings`. Trailing white space is allowed, on a line and at the
    end; nothing else is. One pass over the lines of a body no longer than
    :data:`MAX_BODY`.
    """
    text = body or ""
    if len(text) > MAX_BODY:
        marked = any(marker in text for marker in _markers(provider))
        return Parsed(
            marked=marked,
            reason=strings.t("ownership.unreadable.form") if marked else "",
        )
    lines = _lines(text)
    markers = _markers(provider)
    if not any(line in markers for line in lines):
        return Parsed(marked=False)
    while lines and not lines[-1]:
        lines.pop()
    if len(lines) < 2 or lines[0] != strings.t("ownership.comment.heading") or lines[1]:
        return _not_the_form()

    values: List[str] = []
    for position, field in enumerate(FIELDS[:3], start=2):
        value = _value(lines[position], field) if position < len(lines) else None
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

    checkouts: List[Checkout] = []
    end = 5
    while end < len(lines) and _value(lines[end], FIELDS[3]) is not None:
        if len(checkouts) >= MAX_CHECKOUTS:
            return _bad_value(FIELDS[3])
        checkout = _checkout(_value(lines[end], FIELDS[3]) or "")
        if checkout is None:
            return _bad_value(FIELDS[3])
        checkouts.append(checkout)
        end += 1
    rest = tuple(lines[end:])
    if rest not in _endings(provider):
        if any(_FIELD_LINE.match(line) for line in rest):
            return Parsed(
                marked=True, reason=strings.t("ownership.unreadable.repeated")
            )
        if rest and rest[0]:
            return Parsed(marked=True, reason=strings.t("ownership.unreadable.line"))
        return _not_the_form()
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
