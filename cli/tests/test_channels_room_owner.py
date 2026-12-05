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
from the_loop.channels.roomowner import bound_owner, room_owner
from the_loop.channels.state import ChannelStores
from the_loop.sessions import Session, SessionRegistry, WorkItemRef
from the_loop.workchannels import CollaborationChannelStore
from the_loop.workitem import PULL_REQUESTS, WorkItemStore

W = "github:octo/hub#764"
V = "github:octo/hub#900"
PR = "github:octo/service#281"
ROOM = "C0ROOM764"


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


def ledger_link(stores, pull_request=PR, work_item=W):
    """The pull-request ledger of the owner's portable record, and no session."""
    WorkItemStore(stores.portable_dir).write_section(
        work_item, PULL_REQUESTS, {pull_request: {"seenComments": []}}
    )


def test_a_ref_with_its_own_declaration_is_its_own_room_owner(stores):
    declare(stores)
    assert stores.room_owner(W) == W


def test_a_pull_request_bound_by_the_session_records_takes_its_work_items_room(
    stores,
):
    declare(stores)
    session_link(stores)
    assert stores.room_owner(PR) == W


def test_a_pull_request_bound_by_the_ledger_only_takes_its_work_items_room(stores):
    declare(stores)
    ledger_link(stores)
    assert stores.room_owner(PR) == W


def test_a_pull_request_bound_to_a_work_item_without_a_room_is_its_own(stores):
    declare(stores, work_item=V, target="C0OTHER")  # a room exists, not W's
    session_link(stores)
    assert stores.room_owner(PR) == PR


def test_a_pull_request_that_only_claims_a_work_item_is_its_own(stores):
    """Abuse case S1: no record of the-loop's binds it, whatever its branch says."""
    declare(stores)
    SessionRegistry(stores.registry_dir).register(
        Session(WorkItemRef.parse(W), "claude", "sess", "/tmp")
    )
    assert stores.room_owner(PR) == PR


def test_a_pull_request_takes_only_the_room_of_the_work_item_it_is_bound_to(stores):
    """Abuse case S2 (other_work_item): bound to V, never W's room."""
    declare(stores)
    declare(stores, work_item=V, target="C0ROOM900")
    session_link(stores, work_item=V)
    assert stores.room_owner(PR) == V


def test_a_plain_issue_and_an_empty_ref_are_their_own(stores):
    declare(stores)
    assert stores.room_owner(V) == V
    assert stores.room_owner("") == ""


def test_an_unparsable_ref_is_its_own(stores):
    declare(stores)
    assert stores.room_owner("not a ref") == "not a ref"


def test_unreadable_session_records_answer_the_ref_itself_whatever_the_ledger_says(
    stores, monkeypatch
):
    """The session binding is the newer record: when it cannot be read, a
    ledger that may name an earlier owner does not stand in for it."""
    declare(stores)
    session_link(stores)
    ledger_link(stores)

    def unreadable(self, ref):
        raise OSError("disk")

    monkeypatch.setattr(SessionRegistry, "record_owning", unreadable)
    assert stores.room_owner(PR) == PR


def test_unreadable_portable_records_answer_the_ref_itself(stores, monkeypatch):
    declare(stores)

    def unreadable(self, ref):
        raise OSError("disk")

    monkeypatch.setattr(WorkItemStore, "owner_of", unreadable)
    assert stores.room_owner(PR) == PR


def test_with_no_declaration_the_bound_records_are_not_read(stores, monkeypatch):
    """An instance without rooms pays nothing (testing-plan T7)."""
    session_link(stores)
    calls = []
    monkeypatch.setattr(
        roomowner, "bound_owner", lambda *args, **kwargs: calls.append(args) or ""
    )
    assert stores.room_owner(PR) == PR
    assert calls == []


def test_room_owner_composes_the_three_answers():
    declared = {W: ROOM}.get
    assert room_owner(W, declared=lambda r: declared(r, ""), bound=lambda r: "") == W
    assert room_owner(PR, declared=lambda r: declared(r, ""), bound=lambda r: W) == W
    assert room_owner(PR, declared=lambda r: declared(r, ""), bound=lambda r: V) == PR
    assert room_owner(PR, declared=lambda r: declared(r, ""), bound=lambda r: "") == PR


def test_bound_owner_never_names_the_ref_itself(stores):
    session_link(stores)
    assert bound_owner(W, stores.portable_dir, stores.registry_dir) == ""
    assert bound_owner(PR, stores.portable_dir, stores.registry_dir) == W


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

    assert room_subject(state, stores, ROOM, "1700.000002", W) == PR
    # another message, another room, no room, no stores: the room's work item
    assert room_subject(state, stores, ROOM, "1700.000003", W) == ""
    assert room_subject(state, stores, "C0OTHER", "1700.000002", W) == ""
    assert room_subject(state, stores, ROOM, "1700.000002", "") == ""
    assert room_subject(state, None, ROOM, "1700.000002", W) == ""
    # the room changed hands: the entry names a pull request bound elsewhere
    assert room_subject(state, stores, ROOM, "1700.000002", V) == ""


def test_room_subject_fails_closed_when_the_binding_cannot_be_checked(
    stores, monkeypatch
):
    from the_loop.channels.inbound import room_subject
    from the_loop.channels.state import ChannelState, ChannelStores

    declare(stores)
    session_link(stores)
    state = ChannelState(stores=stores)
    state.note_subject(ROOM, "1700.000002", PR)

    def unreadable(self, work_item):
        raise OSError("disk")

    monkeypatch.setattr(ChannelStores, "room_owner", unreadable)
    assert room_subject(state, stores, ROOM, "1700.000002", W) == ""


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
