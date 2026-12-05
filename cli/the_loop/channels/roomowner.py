"""Whose room an event belongs in.

A collaboration channel is declared on a work item, never on the pull requests
that deliver it, while several publishers put a pull request's own ref on the
event. So a channel that picks a room asks one question before it looks for a
declaration: *which ref's room is this?* The ref itself when it declared one;
else the work item it is bound to, when that one did; else the ref itself, which
is what every channel answered before.

"Bound" means a record the-loop wrote says the pull request delivers the work
item — this machine's session records, then the pull-request ledgers of the
portable records, in the dispatcher's order, as for a collaborator grant. A branch name, a
body and a closing reference are not read here.

Every failure answers the ref itself: an event whose owner cannot be found goes
where it went before, never to a room.
"""

from __future__ import annotations

import logging
from typing import Callable

logger = logging.getLogger("the-loop.channels")

__all__ = ["bound_owner", "room_owner"]


def bound_owner(work_item: str, portable_dir: str, registry_dir: str) -> str:
    """The work item the-loop's records say ``work_item`` delivers, or ``""``.

    ``""`` for a work item in its own right, for a ref that does not parse and
    for records that cannot be read. Unreadable session records answer ``""``
    without asking the ledger: the session binding is the newer record, and a
    ledger that still names an earlier owner must not stand in for it.
    """
    from ..sessions import SessionRegistry, WorkItemRef
    from ..workitem import WorkItemStore

    try:
        ref = WorkItemRef.parse(work_item)
    except ValueError:
        return ""
    try:
        record = SessionRegistry(registry_dir).record_owning(ref)
    except (OSError, ValueError) as exc:
        logger.debug("could not read the session records for %s: %s", work_item, exc)
        return ""
    if record is not None and record.work_item.ref != ref.ref:
        return record.work_item.ref
    try:
        owner = WorkItemStore(portable_dir).owner_of(ref)
    except (OSError, ValueError) as exc:
        logger.debug("could not read the portable records for %s: %s", work_item, exc)
        return ""
    return owner if owner and owner != ref.ref else ""


def room_owner(
    work_item: str,
    *,
    declared: Callable[[str], str],
    bound: Callable[[str], str],
) -> str:
    """The ref whose declared room ``work_item``'s events belong in.

    ``declared`` answers a ref's own room (``""`` for none) and ``bound`` the
    work item a ref delivers (``""`` for none); the caller supplies both, so a
    channel type keeps its own notion of a declaration.
    """
    if not work_item or declared(work_item):
        return work_item
    owner = bound(work_item)
    if owner and declared(owner):
        return owner
    return work_item
