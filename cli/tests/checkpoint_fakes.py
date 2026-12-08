"""An in-memory ticket for the ownership lease (issue-566).

:class:`FakeLeaseProvider` is a :class:`the_loop.core.lease.LeaseProvider`: the
comments of any number of work items, each with an id, an author, a body and the
two times a provider keeps. A test posts as any author (:meth:`~FakeLeaseProvider.post`),
edits behind the store's back (:meth:`~FakeLeaseProvider.edit`), makes a call fail,
and counts what the store read.

Two instances share one ticket by sharing one provider object, or, across
processes, by each building a provider on the same JSON file (``path=``): every
operation then loads the file, changes it under a lock and writes it back. That
is the mode the manual move in ``testing-plan.md`` (T11) uses.

With ``name="jira"`` a body goes through :mod:`the_loop.jiraformat` and back on
its way in, so what the store reads is what Jira would hand it: the-loop's own
comments with their markers restored, anyone else's with the visible sentinels.
"""

from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union

from the_loop.core.lease import LeaseComment
from the_loop.jiraformat import from_jira, to_jira

__all__ = ["FakeLeaseProvider", "READS", "WRITES"]

#: The protocol methods that read the ticket, and those that change it.
READS = ("list_comments", "get_comment")
WRITES = ("create_comment", "edit_comment")

_EPOCH = datetime(2026, 12, 7, 18, 0, 0, tzinfo=timezone.utc)


def _key(ref: Any) -> str:
    return str(getattr(ref, "ref", ref))


class FakeLeaseProvider:
    """One ticket system, in memory or in a JSON file.

    ``viewer`` is the-loop's own account and ``authorized`` the allow-list: an
    author is trusted when it is either. ``fail`` raises from every protocol
    call and ``fail_on`` from the named ones. ``after`` maps a protocol method to
    a callable run once, right after that method's next call: how a test lets a
    second instance write between this instance's edit and its read-back.
    """

    def __init__(
        self,
        *,
        name: str = "github",
        viewer: str = "the-loop-bot",
        authorized: Sequence[str] = ("operator",),
        path: Optional[Union[str, Path]] = None,
        supports_since: Optional[bool] = None,
    ):
        self.name = name
        self.viewer = viewer
        self.authorized = set(authorized)
        self.supports_since = (
            name == "github" if supports_since is None else supports_since
        )
        self.path = Path(path) if path is not None else None
        self.fail: Optional[BaseException] = None
        self.fail_on: Dict[str, BaseException] = {}
        self.after: Dict[str, Callable[[], None]] = {}
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self._memory: Dict[str, Any] = self._empty()

    # -- storage ------------------------------------------------------------------

    @staticmethod
    def _empty() -> Dict[str, Any]:
        return {"tick": 0, "next_id": 1000, "threads": {}}

    @contextmanager
    def _state(self, write: bool = False) -> Iterator[Dict[str, Any]]:
        """The stored document; in file mode, read and written back under a lock
        so two processes on one file never interleave."""
        if self.path is None:
            yield self._memory
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(f"{self.path}.lock", "w", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                state = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = self._empty()
            yield state
            if write:
                tmp = self.path.with_name(self.path.name + ".tmp")
                tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
                os.replace(tmp, self.path)

    @staticmethod
    def _stamp(state: Dict[str, Any], at: str) -> str:
        """The next time on this ticket system's clock: one second per change."""
        if at:
            return at
        state["tick"] += 1
        when = _EPOCH + timedelta(seconds=state["tick"])
        return when.strftime("%Y-%m-%dT%H:%M:%SZ")

    @staticmethod
    def _comment(row: Dict[str, Any]) -> LeaseComment:
        return LeaseComment(
            id=row["id"],
            author=row["author"],
            body=row["body"],
            created=row["created"],
            updated=row["updated"],
            url=f"https://tickets.example/comment/{row['id']}",
            editor=row.get("editor") or row["author"],
        )

    def _stored(self, body: str, author: str) -> str:
        if self.name != "jira":
            return body
        return from_jira(to_jira(body, "3"), markers=author == self.viewer)

    def _enter(self, method: str, **kwargs: Any) -> None:
        self.calls.append((method, kwargs))
        if self.fail is not None:
            raise self.fail
        if method in self.fail_on:
            raise self.fail_on[method]

    def _leave(self, method: str) -> None:
        hook = self.after.pop(method, None)
        if hook is not None:
            hook()

    # -- the protocol -------------------------------------------------------------

    def list_comments(self, ref: Any, *, since: str = "") -> List[LeaseComment]:
        self._enter("list_comments", ref=_key(ref), since=since)
        with self._state() as state:
            rows = list(state["threads"].get(_key(ref), []))
        self._leave("list_comments")
        return [self._comment(r) for r in rows if not since or r["updated"] >= since]

    def get_comment(self, ref: Any, comment_id: str) -> Optional[LeaseComment]:
        self._enter("get_comment", ref=_key(ref), comment_id=str(comment_id))
        with self._state() as state:
            rows = list(state["threads"].get(_key(ref), []))
        self._leave("get_comment")
        found = [r for r in rows if r["id"] == str(comment_id)]
        return self._comment(found[0]) if found else None

    def create_comment(self, ref: Any, body: str) -> str:
        self._enter("create_comment", ref=_key(ref))
        made = self.post(ref, body, self.viewer)
        self._leave("create_comment")
        return made.id

    def edit_comment(self, ref: Any, comment_id: str, body: str) -> None:
        self._enter("edit_comment", ref=_key(ref), comment_id=str(comment_id))
        self.edit(ref, comment_id, body, editor=self.viewer)
        self._leave("edit_comment")

    def is_trusted_author(self, ref: Any, author: str) -> bool:
        return bool(author) and (author == self.viewer or author in self.authorized)

    # -- what a test does to the ticket ---------------------------------------------

    def post(self, ref: Any, body: str, author: str, *, at: str = "") -> LeaseComment:
        """A comment by ``author`` — anyone, authorized or not. Not counted."""
        with self._state(write=True) as state:
            state["next_id"] += 1
            when = self._stamp(state, at)
            row = {
                "id": str(state["next_id"]),
                "author": author,
                "body": self._stored(body, author),
                "created": when,
                "updated": when,
            }
            state["threads"].setdefault(_key(ref), []).append(row)
        return self._comment(row)

    def edit(
        self, ref: Any, comment_id: str, body: str, *, editor: str = "", at: str = ""
    ) -> None:
        """Replace a comment's body. The author stays who first wrote it, as on a
        real tracker; ``editor`` (the author, when not given) is who the ticket
        system then names as the last to change it, and decides how a Jira body
        reads back."""
        with self._state(write=True) as state:
            for row in state["threads"].get(_key(ref), []):
                if row["id"] == str(comment_id):
                    row["body"] = self._stored(body, editor or row["author"])
                    row["updated"] = self._stamp(state, at)
                    row["editor"] = editor or row["author"]
                    return
        raise LookupError(f"no comment {comment_id} on {_key(ref)}")

    def delete(self, ref: Any, comment_id: str) -> None:
        with self._state(write=True) as state:
            rows = state["threads"].get(_key(ref), [])
            rows[:] = [r for r in rows if r["id"] != str(comment_id)]

    def comments(self, ref: Any) -> List[LeaseComment]:
        """Every comment on ``ref``, oldest first. Not counted."""
        with self._state() as state:
            return [self._comment(r) for r in state["threads"].get(_key(ref), [])]

    # -- what a test asks about the calls -------------------------------------------

    def count(self, *methods: str) -> int:
        """How many protocol calls were made — to ``methods``, or in all."""
        return sum(1 for name, _ in self.calls if not methods or name in methods)

    @property
    def reads(self) -> int:
        return self.count(*READS)

    @property
    def writes(self) -> int:
        return self.count(*WRITES)
