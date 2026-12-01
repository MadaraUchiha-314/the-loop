"""Who said they took a code quiz — the ``quizTaken`` section (issue-557).

A reviewer records that they took a work item's code quiz by replying
``the-loop quiz-taken`` on a pull request that delivers it. The reply gates
nothing; it is shown in a table in that pull request's description. This module
is the record behind that table: per delivering pull request, the quiz round the
replies belong to, where that quiz can be opened, who attested as the author,
the logins that replied, and the id of the-loop's fallback comment when the
description could not be edited. It is everything the banner writer needs that
GitHub cannot tell it, so a refresh never has to find the work item's checkout.

**Why the portable record, not the work item's checked-in state.** The reply is
accepted from any account that can comment — on a public repository, anyone —
and a record in ``work-item-state.json`` would be committed by the next session
that saved it: an unauthorized account causing a commit. The portable record is
the daemon's own file, beside the collaborator roster, and is never checked in.

**What is stored is identity, never text.** A login is written only when it fits
GitHub's login grammar (:data:`the_loop.collaborators.LOGIN_RE`), which has no
character that means anything in markdown, HTML, a path or a shell. Nothing from
a comment's body can reach this file, because nothing here accepts a body.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from .collaborators import LOGIN_RE
from .quizmarks import artifact_url
from .sessions import WorkItemRef
from .state import LegacyLayout
from .workitem import QUIZ_TAKEN, WorkItemStore

logger = logging.getLogger("the-loop.quiztaken")

__all__ = ["QuizTaken", "QuizTakenStore", "valid_login"]

#: One read-modify-write at a time in this process. The store beneath locks each
#: write, not the read before it, and two replies landing together must not lose
#: one — a lost login is not recovered by a later refresh, unlike a lost banner.
_LOCK = threading.Lock()


def valid_login(raw: object) -> str:
    """``raw`` when it is a GitHub login, else ``""``.

    Case is kept — it is what the table shows — and compared case-insensitively,
    as GitHub does. A bot account's ``name[bot]`` is not a login and is refused:
    a bot does not take a quiz.
    """
    text = str(raw or "").strip().lstrip("@")
    return text if LOGIN_RE.match(text) else ""


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _as_ref(work_item: Union[str, WorkItemRef]) -> WorkItemRef:
    return (
        work_item
        if isinstance(work_item, WorkItemRef)
        else WorkItemRef.parse(work_item)
    )


@dataclass(frozen=True)
class QuizTaken:
    """One pull request's record: the round, who replied in it, the fallback comment."""

    round: int = 0
    takers: Tuple[Tuple[str, str], ...] = field(default_factory=tuple)  # (login, at)
    comment: str = ""
    #: The committed page, as the quiz record's ``Location`` gave it — the open
    #: commands are rebuilt from it (and checked again) every time they are shown.
    location: str = ""
    #: The quiz's own artifact URL, or ``""``.
    artifact: str = ""
    #: The authorized user whose tick passed the ``code-quiz`` gate, or ``""``.
    author: str = ""

    @property
    def logins(self) -> List[str]:
        return [login for login, _ in self.takers]

    def has(self, login: str) -> bool:
        return login.lower() in {name.lower() for name in self.logins}


def _read(entry: Any) -> QuizTaken:
    """One stored entry, defensively: the file is the daemon's, but a hand-edited
    or half-written one must degrade to "nobody replied", never raise."""
    if not isinstance(entry, dict):
        return QuizTaken()
    takers: List[Tuple[str, str]] = []
    seen = set()
    for row in entry.get("takers") or []:
        login = valid_login(row.get("login")) if isinstance(row, dict) else ""
        if login and login.lower() not in seen:
            seen.add(login.lower())
            takers.append((login, str(row.get("at") or "")))
    raw_round = entry.get("round")
    comment = str(entry.get("comment") or "")
    location = entry.get("location")
    return QuizTaken(
        round=raw_round if isinstance(raw_round, int) and raw_round > 0 else 0,
        takers=tuple(takers),
        comment=comment if comment.isdigit() else "",
        location=location if isinstance(location, str) else "",
        artifact=artifact_url(entry.get("artifact")),
        author=valid_login(entry.get("author")),
    )


class QuizTakenStore:
    """The ``quizTaken`` section of each work item's portable record.

    Built like :class:`the_loop.collaborators.CollaboratorStore`, over the same
    directory. Keyed by the delivering pull request's ref, because a work item
    may be delivered by several and each has its own table.
    """

    def __init__(self, root: Union[str, Path], legacy: Optional[LegacyLayout] = None):
        self.store = WorkItemStore(root, legacy=legacy)

    def _all(self, item: WorkItemRef) -> Dict[str, Any]:
        section = self.store.section(item, QUIZ_TAKEN) or {}
        pulls = section.get("pullRequests") if isinstance(section, dict) else None
        return dict(pulls) if isinstance(pulls, dict) else {}

    @staticmethod
    def _key(pull_request: object) -> str:
        """One spelling per pull request, whoever names it: the canonical ref
        when it parses, so the gate's hook and the dispatcher share an entry."""
        text = str(getattr(pull_request, "ref", pull_request))
        try:
            return WorkItemRef.parse(text).ref
        except ValueError:
            return text

    def get(self, work_item: Union[str, WorkItemRef], pull_request: str) -> QuizTaken:
        return _read(self._all(_as_ref(work_item)).get(self._key(pull_request)))

    def _put(self, item: WorkItemRef, pull_request: str, record: QuizTaken) -> None:
        pulls = self._all(item)
        pulls[self._key(pull_request)] = {
            "round": record.round,
            "takers": [{"login": login, "at": at} for login, at in record.takers],
            **({"comment": record.comment} if record.comment else {}),
            **({"location": record.location} if record.location else {}),
            **({"artifact": record.artifact} if record.artifact else {}),
            **({"author": record.author} if record.author else {}),
        }
        self.store.write_section(item, QUIZ_TAKEN, {"pullRequests": pulls})

    def start_round(
        self,
        work_item: Union[str, WorkItemRef],
        pull_request: str,
        round_: int,
        location: str = "",
        artifact: str = "",
    ) -> bool:
        """Say which quiz round a pull request's replies now belong to, and where
        that quiz can be opened.

        A different round empties the list and forgets the attester (R8.10):
        nobody has taken a quiz that was just rewritten. The same round keeps
        both, so posting a quiz comment again never forgets a reply. The fallback
        comment's id is kept — it is the same comment, edited. True when the
        list was reset.
        """
        if not isinstance(round_, int) or isinstance(round_, bool) or round_ <= 0:
            raise ValueError(f"a quiz round is a positive integer, not {round_!r}")
        item = _as_ref(work_item)
        location, artifact = str(location or ""), artifact_url(artifact)
        with _LOCK:
            current = self.get(item, pull_request)
            if current.round == round_:
                if (current.location, current.artifact) != (location, artifact):
                    self._put(
                        item,
                        pull_request,
                        replace(current, location=location, artifact=artifact),
                    )
                return False
            self._put(
                item,
                pull_request,
                QuizTaken(
                    round=round_,
                    comment=current.comment,
                    location=location,
                    artifact=artifact,
                ),
            )
        return True

    def set_author(
        self, work_item: Union[str, WorkItemRef], pull_request: str, login: str
    ) -> bool:
        """Record whose tick passed the gate — the table's author row. False
        when nothing changed. Refused for a non-login and before any round."""
        name = valid_login(login)
        if not name:
            raise ValueError(f"not a GitHub login: {login!r}")
        item = _as_ref(work_item)
        with _LOCK:
            current = self.get(item, pull_request)
            if not current.round:
                raise ValueError(f"no code quiz was posted on {pull_request}")
            if current.author.lower() == name.lower():
                return False
            self._put(item, pull_request, replace(current, author=name))
        return True

    def add(
        self, work_item: Union[str, WorkItemRef], pull_request: str, login: str
    ) -> bool:
        """Record that ``login`` replied. False when they already had (R7.6).

        Raises :class:`ValueError` for anything that is not a login, and when no
        round was started — a reply can only be about a quiz that was posted.
        """
        name = valid_login(login)
        if not name:
            raise ValueError(f"not a GitHub login: {login!r}")
        item = _as_ref(work_item)
        with _LOCK:
            current = self.get(item, pull_request)
            if not current.round:
                raise ValueError(f"no code quiz was posted on {pull_request}")
            if current.has(name):
                return False
            takers = current.takers + ((name, _utcnow()),)
            self._put(item, pull_request, replace(current, takers=takers))
        logger.info(
            "recorded %s as having taken the code quiz on %s", name, pull_request
        )
        return True

    def set_comment(
        self, work_item: Union[str, WorkItemRef], pull_request: str, comment_id: str
    ) -> None:
        """Remember the-loop's fallback comment on a pull request, to edit it later."""
        text = str(comment_id or "")
        if not text.isdigit():
            raise ValueError(f"not a comment id: {comment_id!r}")
        item = _as_ref(work_item)
        with _LOCK:
            current = self.get(item, pull_request)
            if current.comment != text:
                self._put(item, pull_request, replace(current, comment=text))

    def clear(self, work_item: Union[str, WorkItemRef]) -> bool:
        """Forget a work item's replies (it ended). False if there were none."""
        if self.store.section(work_item, QUIZ_TAKEN) is None:
            return False
        self.store.write_section(work_item, QUIZ_TAKEN, None)
        return True
