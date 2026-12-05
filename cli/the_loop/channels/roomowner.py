"""Whose room an event belongs in.

A collaboration channel is declared on a work item, never on the pull requests
that deliver it, while several publishers put a pull request's own ref on the
event. So a channel that picks a room asks one question before it looks for a
declaration: *which ref's room is this?* The ref itself when it declared one;
else the work item proven to deliver it, when that one did; else the ref itself,
which is what every channel answered before.

The proof is the one a collaborator grant is extended on, and it takes two
records. The session registry names the candidate: the live work item whose
session hears this pull request's events. It is an index and nothing more — a
routed CI event writes a binding there for any pull request whose branch or body
claims a work item — so the registry alone proves nothing. The work item's
checked-in state confirms it: a pull request is listed there as a delivery only
by `the-loop sessions link-pr` (which `the-loop pr create` runs). The pull-request
ledger of the portable records is not read: the poller fills it from the same
unproven registry answer.

Every failure answers the ref itself: an event whose owner cannot be proven goes
where it went before, never to a room.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Mapping, Optional

logger = logging.getLogger("the-loop.channels")

__all__ = ["Proof", "delivery_proof", "proven_owner", "room_owner"]

#: ``(session record, pull request ref) -> bool`` — whether the record's work
#: item is confirmed to deliver the pull request. Only ``True`` counts.
Proof = Callable[[Any, Any], bool]


def delivery_proof(cli_config: Optional[Mapping[str, Any]]) -> Optional[Proof]:
    """The proof built from the CLI config, or ``None`` when there is no config
    to build it from — in which case nothing is ever proven.

    The graph coupling is the one the inbound pipeline already builds to read a
    work item's gate, so the two cannot disagree about a checkout.
    """
    if cli_config is None:
        return None
    try:
        from .inbound import _graph_reader

        _, _, link = _graph_reader(cli_config)
    except Exception as exc:  # noqa: BLE001 — no coupling, no proof
        logger.debug("could not build the delivery proof: %s", exc)
        return None
    return lambda record, pr: link.delivers(record.work_item, pr, record.cwd)


def proven_owner(work_item: str, registry_dir: str, proof: Optional[Proof]) -> str:
    """The work item proven to deliver ``work_item``, or ``""``.

    ``""`` for a work item in its own right, for a ref that does not parse, for
    a pull request with no live candidate, for a candidate the proof does not
    confirm, and whenever a record cannot be read.
    """
    if proof is None:
        return ""
    from ..sessions import SessionRegistry, WorkItemRef

    try:
        ref = WorkItemRef.parse(work_item)
    except ValueError:
        return ""
    try:
        record = SessionRegistry(registry_dir).record_owning(ref)
    except Exception as exc:  # noqa: BLE001 — a check that cannot be made proves nothing
        logger.debug("could not read the session records for %s: %s", work_item, exc)
        return ""
    if record is None or record.work_item.ref == ref.ref:
        return ""
    try:
        proven = proof(record, ref) is True
    except Exception as exc:  # noqa: BLE001 — a check that cannot be made proves nothing
        logger.debug(
            "could not prove that %s delivers %s: %s",
            record.work_item.ref,
            work_item,
            exc,
        )
        return ""
    return record.work_item.ref if proven else ""


def room_owner(
    work_item: str,
    *,
    declared: Callable[[str], str],
    bound: Callable[[str], str],
) -> str:
    """The ref whose declared room ``work_item``'s events belong in.

    ``declared`` answers a ref's own room (``""`` for none) and ``bound`` the
    work item proven to deliver a ref (``""`` for none); the caller supplies
    both, so a channel type keeps its own notion of a declaration.
    """
    if not work_item or declared(work_item):
        return work_item
    owner = bound(work_item)
    if owner and declared(owner):
        return owner
    return work_item
