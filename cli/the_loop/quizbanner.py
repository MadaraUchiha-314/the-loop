"""The code quiz banner in a pull request description (issue-557).

A work item's code quiz is for its author **and every reviewer**, so it is
announced where a reviewer looks first: near the top of each delivering pull
request's description, in a marked block that also holds a table of who has
taken it. This module is the one writer of that block.

**Rebuilt, never patched.** Every trigger — the quiz comment being posted, the
author's tick passing the gate, a reviewer's ``the-loop quiz-taken``, a review
being requested, un-requested or submitted — says only "refresh this pull
request". :func:`refresh` then reads the sources (the pull request from GitHub,
the taken record from the daemon's portable store), renders the whole block and
writes it only if it differs from what is there. So the same event twice, or two
events in either order, leave the same table; and a block a person deleted, or a
writer overwrote, is put back by the next refresh.

**What can reach the description.** Logins that fit GitHub's login grammar; the
quiz's own links, re-validated when rendered; and fixed strings from the
catalog. Nothing from any comment's text is an input to this module.

**When the description is not ours to edit.** A block is replaced only between
exactly one well-formed marker pair. A lone marker, or more than one pair, means
the-loop cannot know which text is its own, and a wrong guess deletes somebody's
words — so the description is left alone and the table lives in one comment
the-loop created and edits by the id it stored. The same fallback serves a
description GitHub refuses to let it write.

Spec: docs/specs/issue-557/design.md § The banner writer.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence, Tuple

from . import eventlog, strings
from .authz import is_self_authored, mark_self_authored
from .quizmarks import artifact_url, view_commands
from .quiztaken import QuizTaken, QuizTakenStore, valid_login

logger = logging.getLogger("the-loop.quizbanner")

__all__ = [
    "BANNER_END",
    "BANNER_START",
    "COMMENT_MARKER",
    "DEFAULT_KEYWORD",
    "MAX_EXTRA_ROWS",
    "BannerResult",
    "Row",
    "only_banner_changed",
    "place",
    "refresh",
    "render",
    "rows",
]

#: The block's two markers. Invisible in rendered markdown; the block between
#: them is the-loop's and is rewritten whole.
BANNER_START = "<!-- the-loop:quiz-banner -->"
BANNER_END = "<!-- /the-loop:quiz-banner -->"

#: Carried by the fallback comment, beside the loop-prevention marker.
COMMENT_MARKER = "<!-- the-loop:quiz-banner-comment -->"

#: What a reviewer replies, when the operator configured no other keyword.
DEFAULT_KEYWORD = "the-loop quiz-taken"

#: How many rows the table gives to people who were never asked to review and
#: never reviewed. Anyone who can comment can reply, so this is what bounds the
#: description's size; the rest are counted in one line.
MAX_EXTRA_ROWS = 20

_SHORT_VERSION = re.compile(r"^##[ \t]+The short version[ \t]*\r?$")
_HEADING = re.compile(r"^#{1,2}[ \t]+\S")
_FENCE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})")


def _section_end(body: str) -> Optional[int]:
    """Where *The short version* section ends: the offset of the next ``#`` or
    ``##`` heading after it, ``len(body)`` when it is the last section, or
    ``None`` when the description has no such heading.

    Lines inside a fenced code block are not headings — a ``# comment`` in a
    shell snippet must not split the author's code block around the banner.
    """
    offset, fence, inside = 0, "", False
    for line in body.splitlines(keepends=True):
        text = line.rstrip("\r\n")
        opened = _FENCE.match(text)
        if fence:
            # A fence closes on a line of its own character, at least as long,
            # with nothing after it — "``` not a close" stays inside the block.
            closes = (
                opened is not None
                and opened.group(1)[0] == fence[0]
                and len(opened.group(1)) >= len(fence)
                and not text[opened.end() :].strip()
            )
            if closes:
                fence = ""
        elif opened:
            fence = opened.group(1)
        elif inside and _HEADING.match(text):
            return offset
        elif not inside and _SHORT_VERSION.match(text):
            inside = True
        offset += len(line)
    return len(body) if inside else None


@dataclass(frozen=True)
class Row:
    login: str
    role: str  # "author" | "reviewer"
    taken: bool


@dataclass(frozen=True)
class BannerResult:
    """What one refresh did. ``where`` is ``description``, ``comment``,
    ``unchanged`` or ``none`` (nothing to announce, or nothing could be read)."""

    where: str
    rows: int = 0
    reason: str = ""


# ----------------------------------------------------------------------- rows


def _logins(raw: Any) -> List[str]:
    """The valid logins of ``raw``, once each, first spelling kept."""
    out: List[str] = []
    seen = set()
    for entry in raw if isinstance(raw, (list, tuple)) else []:
        login = valid_login(entry)
        if login and login.lower() not in seen:
            seen.add(login.lower())
            out.append(login)
    return out


def rows(
    record: QuizTaken, author: str, requested: Sequence[str], reviewed: Sequence[str]
) -> Tuple[List[Row], int]:
    """The table's rows and how many repliers did not fit (R8.3–R8.7).

    - The author: whoever's tick passed the gate, else the pull request's own
      author, not yet taken.
    - Every person whose review is requested or who has submitted one, taken
      when they replied. Sorted by login.
    - Everyone else who replied, sorted, at most :data:`MAX_EXTRA_ROWS`.

    One row per person: someone who would be both author and reviewer is the
    author. A login that is not a login appears nowhere.
    """
    out: List[Row] = []
    used = set()
    lead = valid_login(record.author) or valid_login(author)
    if lead:
        out.append(Row(lead, "author", bool(valid_login(record.author))))
        used.add(lead.lower())
    took = {login.lower() for login in record.logins}
    asked = [
        login
        for login in _logins(list(requested) + list(reviewed))
        if login.lower() not in used
    ]
    for login in sorted(asked, key=str.lower):
        out.append(Row(login, "reviewer", login.lower() in took))
        used.add(login.lower())
    extra = sorted(
        (login for login in _logins(record.logins) if login.lower() not in used),
        key=str.lower,
    )
    for login in extra[:MAX_EXTRA_ROWS]:
        out.append(Row(login, "reviewer", True))
    return out, max(0, len(extra) - MAX_EXTRA_ROWS)


# --------------------------------------------------------------------- render


def _t(key: str, **params: Any) -> str:
    """One banner string, formatted. Read through ``section`` so the catalog's
    usage check sees the prefix as looked up (issue-540); the keys are this
    module's literals, never input."""
    return strings.section("graph.quiz.banner")[key].format(**params)


def _keyword(raw: Optional[str]) -> str:
    """The reviewer's keyword as it will be printed, or ``""`` when disabled.

    It is the operator's configuration, not a comment's text — but it lands in
    inline code inside a block quote, so anything beyond words is refused."""
    text = DEFAULT_KEYWORD if raw is None else str(raw).strip()
    return text if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _./:@-]{0,63}", text) else ""


def render(
    record: QuizTaken,
    table: Sequence[Row],
    more: int,
    pull_request: str,
    keyword: Optional[str] = None,
) -> str:
    """The banner's text, without its markers: a block quote with the table."""
    artifact = artifact_url(record.artifact)
    commands = view_commands(record.location, pull_request) if record.location else []
    local = f"`{commands[0]}`" if commands else ""
    lines = [_t("lead")]
    if artifact and local:
        lines.append(_t("open-both", artifact=artifact, command=local))
    elif artifact:
        lines.append(_t("open-artifact", artifact=artifact))
    elif local:
        lines.append(_t("open-local", command=local))
    word = _keyword(keyword)
    lines.append(_t("how", keyword=word) if word else _t("how-author-only"))
    lines.append("")
    lines.append(f"| {_t('col.who')} | {_t('col.role')} | {_t('col.quiz')} |")
    lines.append("|---|---|---|")
    for row in table:
        status = _t("taken") if row.taken else _t("not-yet")
        lines.append(f"| @{row.login} | {_t('role.' + row.role)} | {status} |")
    if more:
        lines += ["", _t("more", count=more)]
    return "\n".join(f"> {line}" if line else ">" for line in lines)


def _block(text: str) -> str:
    return f"{BANNER_START}\n{text}\n{BANNER_END}"


# ---------------------------------------------------------------------- place


def place(body: str, block: str) -> Optional[str]:
    """``body`` with ``block`` as its banner, or ``None`` when it must not be
    written (R8.8, R8.9, R9.1).

    - Exactly one start marker followed by exactly one end marker: everything
      from the first to the second is replaced, and not one other character.
    - No marker at all: the block is inserted at the end of *The short
      version* section — before the next ``#`` or ``##`` heading — or, when the
      description has no such section, at the very top. Existing text is never
      changed, blank lines included: characters are only added.
    - Anything else — a marker without its pair, two pairs, an end before its
      start — is not ours to resolve: ``None``.
    """
    starts, ends = body.count(BANNER_START), body.count(BANNER_END)
    # The block takes the description's own line endings, on insert and on
    # replace alike — a description edited in a browser is CRLF, and a block
    # that changed its endings between two writes would never compare equal.
    newline = "\r\n" if "\r\n" in body else "\n"
    shaped = block.replace("\r\n", "\n").replace("\n", newline)
    if starts == 0 and ends == 0:
        end = _section_end(body)
        if end is None:
            return shaped + (newline * 2 + body if body else newline)
        # Only ever add: whatever blank lines the author left stay where they
        # are, and just enough are added for the block to stand on its own.
        head, rest = body[:end], body[end:]
        trailing = len(head) - len(head.rstrip("\r\n"))
        have = head[len(head) - trailing :].count("\n")
        lead = newline * max(0, 2 - have) if head else ""
        return head + lead + shaped + (newline * 2 if rest else newline) + rest
    if starts != 1 or ends != 1:
        return None
    start, end = body.index(BANNER_START), body.index(BANNER_END)
    if end < start:
        return None
    return body[:start] + shaped + body[end + len(BANNER_END) :]


def _split_banner(body: str) -> Optional[Tuple[str, str]]:
    """``(the banner block, everything else with whitespace collapsed)``, or
    ``None`` when the markers are malformed. The block is ``""`` without one."""
    starts, ends = body.count(BANNER_START), body.count(BANNER_END)
    block = ""
    if starts or ends:
        if (
            starts != 1
            or ends != 1
            or body.index(BANNER_END) < body.index(BANNER_START)
        ):
            return None
        start, end = body.index(BANNER_START), body.index(BANNER_END) + len(BANNER_END)
        block, body = body[start:end], body[:start] + body[end:]
    return block.replace("\r\n", "\n"), " ".join(body.split())


def only_banner_changed(before: object, after: object) -> bool:
    """Did a description edit change the quiz banner and nothing else?

    the-loop writes the banner under the operator's credentials, so GitHub
    reports each write as a pull request edited by an authorized user — which an
    ingress would deliver to the work item's session as an event to act on. An
    edit in which the banner block differs and the rest does not is the-loop's
    own table changing (or a person editing inside the-loop's block): there is
    nothing in it for a session.

    False for every other edit: the block is the same on both sides, so
    whatever changed is a person's (a re-indented code block included); the
    rest differs by more than the blank lines a block's insertion adds; or
    either side has markers the-loop would not itself write between.
    """
    if not isinstance(before, str) or not isinstance(after, str):
        return False
    old, new = _split_banner(before), _split_banner(after)
    if old is None or new is None:
        return False
    return old[0] != new[0] and old[1] == new[1]


# -------------------------------------------------------------------- refresh


def _failed(work_item: str, pull_request: str, reason: str) -> None:
    eventlog.emit(
        "graph.quiz_banner_failed",
        level="warning",
        work_item=work_item,
        pull_request=pull_request,
        reason=reason,
    )


def _comment_body(text: str) -> str:
    return mark_self_authored(f"{text}\n\n{COMMENT_MARKER}")


def _write_comment(
    integration: Any,
    store: QuizTakenStore,
    work_item: str,
    pull_request: str,
    record: QuizTaken,
    text: str,
) -> str:
    """Keep the table in the-loop's one fallback comment. Returns ``comment``,
    ``unchanged`` or ``""`` (it could not be written).

    The comment is found by the id the-loop stored when it created it — never by
    searching for a marker, which anyone can type — and it is edited only while
    it is still the-loop's own; one that was deleted or replaced is recreated.
    """
    body = _comment_body(text)
    if record.comment:
        try:
            current = integration.call(
                "get-comment", ref=pull_request, id=record.comment
            )
            ours = is_self_authored(
                str(current.get("body") or "")
            ) and COMMENT_MARKER in str(current.get("body") or "")
            if ours:
                if str(current.get("body") or "") == body:
                    return "unchanged"
                integration.call(
                    "edit-comment", ref=pull_request, id=record.comment, body=body
                )
                return "comment"
        except Exception as exc:  # noqa: BLE001
            if getattr(exc, "status", None) != 404:
                # GitHub could not answer. The comment may well still be there,
                # so posting another would leave two; try again on the next refresh.
                logger.warning(
                    "could not read the quiz table comment on %s: %s", pull_request, exc
                )
                return ""
            logger.info("the quiz table comment on %s is gone", pull_request)
    try:
        made = integration.call("create-comment", ref=pull_request, body=body)
        store.set_comment(work_item, pull_request, str(made.get("id") or ""))
        return "comment"
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not post the quiz table on %s: %s", pull_request, exc)
        return ""


def refresh(
    integration: Any,
    store: QuizTakenStore,
    work_item: str,
    pull_request: str,
    keyword: Optional[str] = None,
) -> BannerResult:
    """Bring one pull request's banner up to date. Never raises.

    Nothing happens — and nothing is written — unless a code quiz was posted on
    this pull request (the taken record has a round) and the pull request is
    open. A source that cannot be read leaves the banner as it is (fail closed:
    a table that cannot be built is never emptied).
    """
    work_item, pull_request = str(work_item), str(pull_request)
    try:
        record = store.get(work_item, pull_request)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not read the quiz record of %s: %s", pull_request, exc)
        _failed(work_item, pull_request, "record-unreadable")
        return BannerResult("none", reason="record-unreadable")
    if not record.round:
        return BannerResult("none", reason="no-quiz")
    try:
        people = integration.call("pull-people", ref=pull_request)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not read %s for its quiz banner: %s", pull_request, exc)
        _failed(work_item, pull_request, "pull-request-unreadable")
        return BannerResult("none", reason="pull-request-unreadable")
    if str(people.get("state") or "open") != "open":
        return BannerResult("none", reason="not-open")

    table, more = rows(
        record,
        str(people.get("author") or ""),
        people.get("requested") or [],
        people.get("reviewed") or [],
    )
    text = render(record, table, more, pull_request, keyword)
    body = str(people.get("body") or "")
    placed = place(body, _block(text))
    reason = "malformed-markers" if placed is None else ""
    where = ""
    if placed is not None:
        if placed == body:
            where = "unchanged"
        else:
            try:
                # Read again immediately before writing (NFR: no lost edits):
                # GitHub has no conditional update for a description, so this
                # narrows the window in which a person's edit could be lost.
                latest = str(
                    integration.call("pull-people", ref=pull_request).get("body") or ""
                )
                placed = place(latest, _block(text))
                if placed is None:
                    reason = "malformed-markers"
                elif placed == latest:
                    where = "unchanged"
                else:
                    integration.call("set-pull-body", ref=pull_request, body=placed)
                    where = "description"
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "could not write the quiz banner on %s: %s", pull_request, exc
                )
                reason = "write-refused"
    if reason:
        _failed(work_item, pull_request, reason)
    if reason or record.comment:
        # The fallback (R9.1) — and, once a fallback comment exists, it is kept
        # current alongside the description so the two never disagree.
        wrote = _write_comment(
            integration, store, work_item, pull_request, record, text
        )
        if reason:
            where = wrote or "none"
            if not wrote:
                _failed(work_item, pull_request, "comment-refused")
        elif wrote == "comment" and where == "unchanged":
            where = "comment"
    if where in ("description", "comment"):
        eventlog.emit(
            "graph.quiz_banner",
            work_item=work_item,
            pull_request=pull_request,
            where=where,
            rows=len(table),
        )
    return BannerResult(where or "none", rows=len(table), reason=reason)
