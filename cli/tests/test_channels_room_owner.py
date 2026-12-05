"""Whose room an event belongs in (issue-562).

The lookup every channel with rooms asks: the ref itself when it declared a
room, else the work item the-loop's own records bind it to when that one did,
else the ref itself. Real session records and real portable records on a tmp
path.

Requirement: docs/specs/issue-562/bugfix.md R1.1, R2.1-R2.3
"""

from __future__ import annotations

import pytest

from the_loop.channels import roomowner
from the_loop.channels.roomowner import proven_owner, room_owner
from the_loop.channels.state import ChannelStores
from the_loop.sessions import Session, SessionRegistry, WorkItemRef
from the_loop.workchannels import CollaborationChannelStore
from the_loop.workitem import PULL_REQUESTS, WorkItemStore

W = "github:octo/hub#764"
V = "github:octo/hub#900"
PR = "github:octo/service#281"
ROOM = "C0ROOM764"


def proven(record, pr):
    """A proof that confirms every candidate: the state lists the delivery."""
    return True


def unproven(record, pr):
    """A proof that confirms none: the registry binding is all there is."""
    return False


@pytest.fixture
def stores(tmp_path):
    return ChannelStores(
        channel="slack",
        portable_dir=str(tmp_path / "portable"),
        registry_dir=str(tmp_path / "local"),
    )


def declare(stores, work_item=W, target=ROOM):
    CollaborationChannelStore(stores.portable_dir).add(
        work_item, f"slack@{target}", actor="octocat", source="cli"
    )


def session_link(stores, pull_request=PR, work_item=W):
    registry = SessionRegistry(stores.registry_dir)
    owner = WorkItemRef.parse(work_item)
    if registry.find_by_work_item(owner) is None:
        registry.register(Session(owner, "claude", "sess", "/tmp"))
    registry.link_pull_request(owner, WorkItemRef.parse(pull_request))


def test_a_ref_with_its_own_declaration_is_its_own_room_owner(stores):
    declare(stores)
    assert stores.room_owner(W, proven) == W


def test_a_pull_request_proven_to_deliver_a_work_item_takes_its_room(stores):
    declare(stores)
    session_link(stores)
    assert stores.room_owner(PR, proven) == W


def test_the_registry_binding_alone_is_a_claim_and_moves_nothing(stores):
    """Abuse case S1: a routed event writes the registry binding for any pull
    request whose branch names a work item. Without the proof it is a claim."""
    declare(stores)
    session_link(stores)
    assert stores.room_owner(PR, unproven) == PR
    assert stores.room_owner(PR, None) == PR
    assert stores.room_owner(PR) == PR


def test_only_an_exact_true_is_a_proof(stores):
    declare(stores)
    session_link(stores)
    assert stores.room_owner(PR, lambda record, pr: "yes") == PR
    assert stores.room_owner(PR, lambda record, pr: None) == PR


def test_the_pull_request_ledger_is_not_a_proof(stores):
    """The poller fills the ledger from the same unproven registry answer."""
    declare(stores)
    WorkItemStore(stores.portable_dir).write_section(
        W, PULL_REQUESTS, {PR: {"seenComments": []}}
    )
    assert stores.room_owner(PR, proven) == PR


def test_a_pull_request_bound_to_a_work_item_without_a_room_is_its_own(stores):
    declare(stores, work_item=V, target="C0OTHER")  # a room exists, not W's
    session_link(stores)
    assert stores.room_owner(PR, proven) == PR


def test_a_pull_request_that_only_claims_a_work_item_is_its_own(stores):
    """Abuse case S1: no record of the-loop's names it at all."""
    declare(stores)
    SessionRegistry(stores.registry_dir).register(
        Session(WorkItemRef.parse(W), "claude", "sess", "/tmp")
    )
    assert stores.room_owner(PR, proven) == PR


def test_a_pull_request_takes_only_the_room_of_the_work_item_it_is_bound_to(stores):
    """Abuse case S2 (other_work_item): bound to V, never W's room."""
    declare(stores)
    declare(stores, work_item=V, target="C0ROOM900")
    session_link(stores, work_item=V)
    assert stores.room_owner(PR, proven) == V


def test_a_plain_issue_and_an_empty_ref_are_their_own(stores):
    declare(stores)
    assert stores.room_owner(V, proven) == V
    assert stores.room_owner("", proven) == ""


def test_an_unparsable_ref_is_its_own(stores):
    declare(stores)
    assert stores.room_owner("not a ref", proven) == "not a ref"


def test_unreadable_session_records_answer_the_ref_itself(stores, monkeypatch):
    declare(stores)
    session_link(stores)

    def unreadable(self, ref):
        raise OSError("disk")

    monkeypatch.setattr(SessionRegistry, "record_owning", unreadable)
    assert stores.room_owner(PR, proven) == PR


def test_a_proof_that_raises_answers_the_ref_itself(stores):
    declare(stores)
    session_link(stores)

    def unreadable(record, pr):
        raise OSError("the checkout is gone")

    assert stores.room_owner(PR, unreadable) == PR


def test_with_no_declaration_the_records_are_not_read(stores, monkeypatch):
    """An instance without rooms pays nothing (testing-plan T7)."""
    session_link(stores)
    calls = []
    monkeypatch.setattr(
        roomowner, "proven_owner", lambda *args, **kwargs: calls.append(args) or ""
    )
    assert stores.room_owner(PR, proven) == PR
    assert calls == []


def test_room_owner_composes_the_three_answers():
    declared = {W: ROOM}.get
    assert room_owner(W, declared=lambda r: declared(r, ""), bound=lambda r: "") == W
    assert room_owner(PR, declared=lambda r: declared(r, ""), bound=lambda r: W) == W
    assert room_owner(PR, declared=lambda r: declared(r, ""), bound=lambda r: V) == PR
    assert room_owner(PR, declared=lambda r: declared(r, ""), bound=lambda r: "") == PR


def test_proven_owner_never_names_the_ref_itself(stores):
    session_link(stores)
    assert proven_owner(W, stores.registry_dir, proven) == ""
    assert proven_owner(PR, stores.registry_dir, proven) == W
    assert proven_owner(PR, stores.registry_dir, None) == ""


def test_no_config_builds_no_proof():
    assert roomowner.delivery_proof(None) is None


# -- which pull request a room message is about (R5) ----------------------------


def test_room_subject_answers_only_for_a_pull_request_still_bound_to_the_room(
    stores,
):
    from the_loop.channels.inbound import room_subject
    from the_loop.channels.state import ChannelState

    declare(stores)
    session_link(stores)
    state = ChannelState(stores=stores)
    state.note_subject(ROOM, "1700.000002", PR)

    assert room_subject(state, stores, ROOM, "1700.000002", W, proven) == PR
    # another message, another room, no room, no stores: the room's work item
    assert room_subject(state, stores, ROOM, "1700.000003", W, proven) == ""
    assert room_subject(state, stores, "C0OTHER", "1700.000002", W, proven) == ""
    assert room_subject(state, stores, ROOM, "1700.000002", "", proven) == ""
    assert room_subject(state, None, ROOM, "1700.000002", W, proven) == ""
    # the room changed hands: the entry names a pull request bound elsewhere
    assert room_subject(state, stores, ROOM, "1700.000002", V, proven) == ""
    # the delivery is no longer proven, or there is no proof to ask
    assert room_subject(state, stores, ROOM, "1700.000002", W, unproven) == ""
    assert room_subject(state, stores, ROOM, "1700.000002", W) == ""


def test_room_subject_fails_closed_when_the_binding_cannot_be_checked(
    stores, monkeypatch
):
    from the_loop.channels.inbound import room_subject
    from the_loop.channels.state import ChannelState, ChannelStores

    declare(stores)
    session_link(stores)
    state = ChannelState(stores=stores)
    state.note_subject(ROOM, "1700.000002", PR)

    def unreadable(self, work_item, proof=None):
        raise OSError("disk")

    monkeypatch.setattr(ChannelStores, "room_owner", unreadable)
    assert room_subject(state, stores, ROOM, "1700.000002", W, proven) == ""


def test_the_subject_map_is_capped_and_drops_the_oldest():
    from the_loop.channels.state import SUBJECT_CAP, ChannelState

    state = ChannelState()
    for n in range(SUBJECT_CAP + 5):
        state.note_subject(ROOM, f"1700.{n:06d}", PR)
    assert len(state.subjects) == SUBJECT_CAP
    assert state.subject_for(ROOM, "1700.000000") == ""
    assert state.subject_for(ROOM, f"1700.{SUBJECT_CAP + 4:06d}") == PR


def test_unbind_forgets_the_conversation_and_its_thread():
    from the_loop.channels.state import ChannelState

    state = ChannelState()
    state.bind("1700.000001", PR, "D123")
    state.unbind(PR)
    assert state.conversation_for(PR) is None
    assert state.work_item_for("1700.000001") is None
    state.unbind(PR)  # a second call is a no-op
