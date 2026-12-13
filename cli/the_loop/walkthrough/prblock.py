"""The walkthrough block in a pull request description.

A work item with a walkthrough does not post a guided tour of its diff: the
page is the tour. What a reviewer needs in the description is the way in — the
artifact link when one exists, where the committed page is, how to open it — and
the two lines of the briefing that decide how to review: the card and the
review-effort score. This module renders that block and says where it goes.

**One block, between markers, at the top.** It follows the quiz banner's
precedent (:mod:`the_loop.quizbanner`): the block is replaced only between
exactly one well-formed marker pair, a description with no marker gets it at the
very top, and any other shape is not the-loop's to resolve. Existing text is
never changed.

**What can reach the description.** A link that is a plain ``https`` address
and nothing else; a repository path the CLI built; and the card and the effort
reason, which an agent wrote from code other people wrote. Those two are
flattened to one line, cut, and cannot mention a person or close the block.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional, Tuple

from .. import strings

__all__ = [
    "END",
    "MAX_BLOCK",
    "START",
    "clean_url",
    "only_block_changed",
    "place",
    "render",
    "well_formed",
]

START = "<!-- the-loop:code-walkthrough -->"
END = "<!-- /the-loop:code-walkthrough -->"

#: The longest block the writer accepts. A real one is well under a kilobyte.
MAX_BLOCK = 4000
_MAX_URL = 300
_MAX_CARD = 600
_MAX_REASON = 300
#: Host and path only: no user, no port, no query, no fragment. A link with a
#: query could carry a credential into a public description.
_URL_RE = re.compile(
    r"^https://[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?:/[A-Za-z0-9._~/-]*)?$"
)


def clean_url(url: object) -> str:
    """``url`` when it is a plain https address, else ``ValueError``."""
    text = str(url or "").strip()
    if not text or len(text) > _MAX_URL or not _URL_RE.match(text):
        raise ValueError(strings.t("walkthrough.block.bad-url"))
    return text


def _line(text: object, limit: int) -> str:
    """Free text as one safe line of a description."""
    flat = str(text or "")
    # Until nothing is left to remove: one pass over `<!<!----` leaves `<!--`.
    while True:
        cut = flat
        for piece in (START, END, "<!--", "-->"):
            cut = cut.replace(piece, "")
        if cut == flat:
            break
        flat = cut
    flat = " ".join(line.strip() for line in flat.splitlines() if line.strip())
    # GitHub notifies whoever a description mentions.
    flat = re.sub(r"@(?=[A-Za-z0-9])", "@​", flat)
    if len(flat) > limit:
        flat = flat[: limit - 1] + "…"
    return flat


def render(
    *,
    number: int,
    page: str,
    url: str = "",
    card: str = "",
    effort: Optional[Mapping[str, Any]] = None,
) -> str:
    """The whole block, markers included."""
    lines = [
        strings.t("walkthrough.block.title.link", url=clean_url(url))
        if url
        else strings.t("walkthrough.block.title")
    ]
    shown = _line(card, _MAX_CARD)
    if shown:
        lines += ["", shown]
    score = (effort or {}).get("score")
    if isinstance(score, int) and not isinstance(score, bool) and 1 <= score <= 5:
        reason = _line((effort or {}).get("reason"), _MAX_REASON)
        lines += [
            "",
            strings.t("walkthrough.block.effort", score=score, reason=reason).rstrip(),
        ]
    lines += ["", strings.t("walkthrough.block.page", page=page, number=int(number))]
    quoted = "\n".join(f"> {line}" if line else ">" for line in lines)
    return f"{START}\n{quoted}\n{END}"


def well_formed(block: object) -> bool:
    """Is ``block`` exactly one marker pair with nothing outside it?"""
    return (
        isinstance(block, str)
        and len(block) <= MAX_BLOCK
        and block.startswith(START)
        and block.endswith(END)
        and block.count(START) == 1
        and block.count(END) == 1
    )


def place(body: str, block: str) -> Optional[str]:
    """``body`` with ``block`` as its walkthrough block, or ``None`` when the
    description's markers are not one well-formed pair."""
    starts, ends = body.count(START), body.count(END)
    # The description's own line endings, so a second write compares equal.
    newline = "\r\n" if "\r\n" in body else "\n"
    shaped = block.replace("\r\n", "\n").replace("\n", newline)
    if starts == 0 and ends == 0:
        return shaped + (newline * 2 + body if body else newline)
    if starts != 1 or ends != 1:
        return None
    start, end = body.index(START), body.index(END)
    if end < start:
        return None
    return body[:start] + shaped + body[end + len(END) :]


def _split(body: str) -> Optional[Tuple[str, str]]:
    starts, ends = body.count(START), body.count(END)
    block = ""
    if starts or ends:
        if starts != 1 or ends != 1 or body.index(END) < body.index(START):
            return None
        start, end = body.index(START), body.index(END) + len(END)
        block, body = body[start:end], body[:start] + body[end:]
    return block.replace("\r\n", "\n"), " ".join(body.split())


def only_block_changed(before: object, after: object) -> bool:
    """Did a description edit change the walkthrough block and nothing else?

    the-loop writes the block under the operator's credentials, so GitHub
    reports the write as a pull request edited by an authorized user. Such an
    edit holds nothing for a session. False for every other edit.
    """
    if not isinstance(before, str) or not isinstance(after, str):
        return False
    old, new = _split(before), _split(after)
    if old is None or new is None:
        return False
    return old[0] != new[0] and old[1] == new[1]
