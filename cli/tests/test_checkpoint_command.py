"""Unit tests: the ``checkpoint`` verbs' decisions (issue-566).

Requirement: docs/specs/issue-566/requirements.md — R6.1–R6.4, R7.1, R7.2, R4.9, R8.3.

``decide_resume`` is the one decision table ``resume`` acts on and ``show``
reports. It is pure: a lease read in, a decision out.
"""

import pytest

from the_loop.core import checkpoint
from the_loop.core.lease import ABSENT, FOUND, UNREADABLE, LeaseRead
from the_loop.ownership import STATE_SAVED, STATE_WORKING, Checkout, Lease

ME = "laptop"
OTHER = "desktop"
CHANGED = "2026-12-07T18:02:11Z"


def found(owner: str, state: str) -> LeaseRead:
    lease = Lease(owner, state, CHANGED, (Checkout.work_item("octo/repo", "b"),))
    return LeaseRead(FOUND, lease=lease, comment_id="1001")


# -- the table: every owner and state, with and without --take-over ----------------


@pytest.mark.parametrize("take_over", [False, True])
@pytest.mark.parametrize("state", [STATE_WORKING, STATE_SAVED])
def test_the_owner_itself_proceeds_and_takes_nothing_over(state, take_over):
    decision = checkpoint.decide_resume(
        found(ME, state), this_instance=ME, take_over=take_over
    )

    assert decision.action == checkpoint.PROCEED
    assert decision.proceeds
    assert decision.already_owner
    assert decision.lease_state == state
    # --take-over on an item this instance owns takes nothing from anyone.
    assert not decision.take_over
    assert not decision.previous_owner_working
    assert decision.previous_owner == ""
    assert not decision.creates_comment


@pytest.mark.parametrize("take_over", [False, True])
def test_no_comment_proceeds_and_a_comment_will_be_created(take_over):
    decision = checkpoint.decide_resume(
        LeaseRead(ABSENT), this_instance=ME, take_over=take_over
    )

    assert decision.action == checkpoint.PROCEED
    assert decision.creates_comment
    assert not decision.take_over
    assert not decision.already_owner
    assert decision.previous_owner == ""
    assert decision.lease_state == ""


@pytest.mark.parametrize("take_over", [False, True])
def test_another_instance_that_saved_hands_the_item_over(take_over):
    decision = checkpoint.decide_resume(
        found(OTHER, STATE_SAVED), this_instance=ME, take_over=take_over
    )

    assert decision.action == checkpoint.PROCEED
    assert decision.previous_owner == OTHER
    # The other instance saved: nothing is taken, and nothing is left behind.
    assert not decision.take_over
    assert not decision.previous_owner_working
    assert not decision.creates_comment
    assert not decision.already_owner


def test_another_instance_that_is_working_needs_a_take_over():
    decision = checkpoint.decide_resume(
        found(OTHER, STATE_WORKING), this_instance=ME, take_over=False
    )

    assert decision.action == checkpoint.NEEDS_TAKE_OVER
    assert not decision.proceeds
    assert decision.previous_owner == OTHER
    assert decision.previous_owner_working
    assert not decision.take_over


def test_a_take_over_of_a_working_instance_proceeds_and_says_what_is_lost():
    decision = checkpoint.decide_resume(
        found(OTHER, STATE_WORKING), this_instance=ME, take_over=True
    )

    assert decision.action == checkpoint.PROCEED
    assert decision.take_over
    # R7.2: the caller reports that work never pushed there cannot be recovered.
    assert decision.previous_owner_working
    assert decision.previous_owner == OTHER


@pytest.mark.parametrize("take_over", [False, True])
def test_an_unreadable_lease_fails_whatever_was_asked(take_over):
    read = LeaseRead(UNREADABLE, reason="the provider did not answer")

    decision = checkpoint.decide_resume(read, this_instance=ME, take_over=take_over)

    assert decision.action == checkpoint.UNREADABLE
    assert not decision.proceeds
    assert not decision.take_over
    assert decision.detail == "the provider did not answer"


@pytest.mark.parametrize("name", ["", "Not A Name", "-x"])
@pytest.mark.parametrize(
    "read",
    [LeaseRead(ABSENT), found(OTHER, STATE_SAVED), found(OTHER, STATE_WORKING)],
    ids=["absent", "saved-elsewhere", "working-elsewhere"],
)
def test_an_instance_without_a_name_is_refused(read, name):
    """The comment names its owner, so an unnamed instance can never be one."""
    decision = checkpoint.decide_resume(read, this_instance=name, take_over=True)

    assert decision.action == checkpoint.REFUSE
    assert not decision.proceeds
    assert not decision.take_over


def test_the_decision_is_one_flat_document():
    decision = checkpoint.decide_resume(
        found(OTHER, STATE_WORKING), this_instance=ME, take_over=True
    )

    assert decision.to_dict() == {
        "decision": "proceed",
        "takeOver": True,
        "alreadyOwner": False,
        "createsComment": False,
        "previousOwner": OTHER,
        "previousOwnerWorking": True,
        "detail": "",
    }


def test_the_machine_values_are_the_documented_ones():
    assert (
        checkpoint.PROCEED,
        checkpoint.REFUSE,
        checkpoint.NEEDS_TAKE_OVER,
        checkpoint.UNREADABLE,
    ) == ("proceed", "refuse", "needs-take-over", "unreadable")


# -- this instance's name -----------------------------------------------------------


def test_this_instance_is_the_name_in_the_instance_block():
    assert checkpoint.this_instance({"instance": {"name": "laptop"}}) == "laptop"


@pytest.mark.parametrize("config", [None, {}, {"instance": {"name": "Not A Name"}}])
def test_a_setup_with_no_usable_name_is_unnamed(config):
    assert checkpoint.this_instance(config) == ""
