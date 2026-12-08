"""What the critic review of issue-566 found, as tests.

Feature: An instance acts on a work item only while the ticket's ownership comment names it
Requirement: docs/specs/issue-566/requirements.md (R4, R6, R7)

Three behaviours:

* an act that is not an event reads the ticket itself, and an earlier read is
  reused only for the delivery it was made for;
* a write of the ownership comment is refused when the lease is no longer the
  one the writer decided on — its state as well as its owner — and ``resume``
  decides again from what the refused write read;
* a checkout-list update whose own reads fail, or show another owner, is not
  answered from the read made before it.
"""

from __future__ import annotations

import dataclasses
import types

import pytest
import test_ownership_guard_integration as scenario
from checkpoint_fakes import FakeLeaseProvider
from checkpoint_instances import commit_file, isolate_git, make_remote
from checkpoint_machines import make_machine, map_origin
from checkpoint_service import record_events, wire
from fastapi.testclient import TestClient
from test_mcp_integration import BASE_URL, McpClient

from the_loop import cli, ownership, ownership_local
from the_loop.commands import checkpoint as checkpoint_command
from the_loop.core import lease as lease_mod
from the_loop.core import ownership_guard
from the_loop.core.lease import LeaseProviderError, LeaseStore
from the_loop.core.ownership_guard import OwnershipGuard
from the_loop.ownership import STATE_SAVED, STATE_WORKING, Lease
from the_loop.sessions.registry import Session, SessionRegistry
from the_loop.workitem import WorkItemRef

REF = scenario.REF
PR_REF = scenario.PR_REF
ITEM = scenario.ITEM
BOT = scenario.BOT
BRANCH = "the-loop/issue-15"

events = scenario.events
ticket = scenario.ticket


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch, tmp_path):
    isolate_git(monkeypatch, tmp_path)


def names(calls):
    return [name for name, _ in calls]


# -- an earlier read is reused only for the delivery it was made for --------------------


def test_a_paste_that_is_not_an_event_reads_the_ticket_and_sees_a_take_over(
    tmp_path, ticket
):
    """
    Scenario: another instance takes the item over right after an event was handled
      Given instance alpha just handled an event for an item it owns
      And another instance completes a take-over a moment later
      When alpha is about to paste a graph assignment and an owner notice
      Then alpha reads the ticket for each, pastes nothing, and stands down

    Requirement: docs/specs/issue-566/requirements.md#R7.3 R7.4
    """
    alpha = scenario.make_dispatcher(tmp_path, ticket)
    scenario.register(alpha, tmp_path / "wt")
    try:
        scenario.deliver(alpha, "c-1")
        delivered = list(scenario.tmux_of(alpha).delivers)
        scenario.take_over(ticket, "beta")
        reads = ticket.reads

        assert alpha._deliver_assignment(ITEM, None, "do the next node") is False

        assert ticket.reads > reads, "the paste was allowed on an older read"
        assert scenario.tmux_of(alpha).delivers == delivered
        assert (
            ownership_local.standing(alpha.registry, REF) == ownership_local.STOOD_DOWN
        )
        assert alpha._notify_owner(ITEM, WorkItemRef.parse(PR_REF), "merged") == (
            "skipped"
        )
        assert scenario.tmux_of(alpha).delivers == delivered
    finally:
        alpha.stop(timeout=5)


def test_the_provider_reads_of_an_event_a_command_a_paste_and_a_saved_item(
    tmp_path, ticket
):
    """
    Scenario: what each kind of act asks of the ticket system
      Given instance alpha works an item and has read its ownership comment once
      When an ordinary event is delivered
      Then the ticket system was asked twice, by the worker
      When a control command arrives
      Then it was asked twice, by the intake, and its worker asks nothing more
      When a graph assignment is pasted
      Then it was asked twice, by the paste itself
      When the item is saved here and an event and a paste follow
      Then it was not asked at all

    Requirement: docs/specs/issue-566/requirements.md#R5.1 R7.3
    """
    cheap = ["get_comment", "list_comments"]
    alpha = scenario.make_dispatcher(tmp_path, ticket)
    scenario.register(alpha, tmp_path / "wt")
    try:
        scenario.deliver(alpha, "c-1")

        calls = len(ticket.calls)
        scenario.deliver(alpha, "c-2")
        assert names(ticket.calls[calls:]) == cheap

        calls = len(ticket.calls)
        command = scenario.comment_event("c-3", body="the-loop pause")
        command.payload["comment"]["user"]["login"] = "operator"
        command.payload["sender"]["login"] = "operator"
        alpha.handle(command)
        assert scenario.wait_until(lambda: bool(alpha.delivery_outcome("c-3")))
        with ownership_local.item_lock(alpha.registry, REF, timeout=5):
            pass
        assert names(ticket.calls[calls:]) == cheap
        alpha.registry.resume(REF)

        calls = len(ticket.calls)
        assert alpha._deliver_assignment(ITEM, None, "do the next node") is True
        assert names(ticket.calls[calls:]) == cheap

        with ownership_local.item_lock(alpha.registry, REF, timeout=5):
            ownership_local.mark_saved(alpha.registry, REF, owner="alpha")
            ownership_guard.pause_item_sessions(alpha.registry, REF)
        calls = len(ticket.calls)
        alpha.handle(scenario.comment_event("c-4"))
        assert alpha._deliver_assignment(ITEM, None, "do the next node") is False
        assert ticket.calls[calls:] == []
    finally:
        alpha.stop(timeout=5)


def guard_on(tmp_path, ticket, branch=None):
    """A guard for instance alpha over its own registry, holding a session."""
    registry = SessionRegistry(tmp_path / "alpha" / "local")
    registry.register(
        Session(
            work_item=ITEM,
            harness="claude",
            harness_session_id="5f0c9a8e-0d6c-4b8e-9a51-6d1c3c1e2f10",
            cwd=str(tmp_path / "wt"),
            tmux_target=f"loop-{ITEM.slug}",
        )
    )
    where = branch if branch is not None else {"name": "main"}
    guard = OwnershipGuard(
        registry,
        instance="alpha",
        stores=LeaseStore(ticket),
        branch_of=lambda _path: where["name"],
    )
    return guard, where


def test_an_admission_is_reused_only_for_the_delivery_it_was_made_for(tmp_path, ticket):
    """
    Scenario: the worker reuses the intake's read of its own delivery, and no other
      Given the intake read the ticket for delivery d-1 and was told to act
      When the worker of d-1 checks within the time bound
      Then it asks the ticket nothing
      When a check for delivery d-2, or for no delivery at all, follows at once
      Then each reads the ticket itself
      And a check for d-1 after the time bound reads it too

    Requirement: docs/specs/issue-566/requirements.md#R7.3
    """
    guard, _ = guard_on(tmp_path, ticket)
    assert guard.check(REF, full=True).act

    def reads_of(**kwargs):
        before = ticket.reads
        with guard.acting(REF, **kwargs) as decision:
            assert decision.act
        return ticket.reads - before

    assert reads_of(token="d-1", decide_only=True, settle=False) == 2
    assert reads_of(token="d-1", fresh_for=15.0) == 0
    assert reads_of(token="d-2", fresh_for=15.0) == 2
    assert reads_of(token="d-2", fresh_for=15.0) == 0
    assert reads_of(fresh_for=15.0) == 2
    assert reads_of(fresh_for=float("inf")) == 2
    assert reads_of(token="d-3", decide_only=True, settle=False) == 2
    assert reads_of(token="d-3", fresh_for=0.0) == 2

    # A take-over between two acts is seen by the second, whatever it passes.
    assert reads_of(token="d-4", decide_only=True, settle=False) == 2
    scenario.take_over(ticket, "beta")
    with guard.acting(REF, fresh_for=15.0) as decision:
        assert decision.outcome == ownership_guard.OWNED_ELSEWHERE


def test_a_nested_check_in_the_same_admission_reads_nothing(tmp_path, ticket):
    """
    Scenario: code nested inside an admission, lock held, reuses it
      Given a worker was admitted for an item and holds its lock
      When the delivery it runs checks the item again, and brings the comment up to date
      Then neither asks the ticket system anything

    Requirement: docs/specs/issue-566/requirements.md#R5.1
    """
    guard, _ = guard_on(tmp_path, ticket)
    assert guard.check(REF, full=True).act
    with guard.acting(REF) as outer:
        assert outer.act
        reads = ticket.reads
        with guard.acting(REF) as inner:
            assert inner.act
        assert guard.after_act(REF).act
        assert ticket.reads == reads


# -- a write is refused when the lease is not the one decided on ------------------------


def test_a_write_is_refused_when_the_state_is_no_longer_the_expected_one(ticket):
    """
    Scenario: the lease changed state between a writer's decision and its write
      Given the ownership comment names laptop, working
      When a write that was decided on "laptop, saved" is made
      Then nothing is edited, and the result carries the lease as it is
      And a write decided on "laptop, working" goes through
      And one decided on an older change stamp is refused

    Requirement: docs/specs/issue-566/requirements.md#R6.3 R7.1
    """
    store = LeaseStore(ticket)
    working = Lease("laptop", STATE_WORKING, "2026-12-07T18:02:11Z")
    assert store.create(REF, working).ok
    taken = Lease("desk", STATE_WORKING, "2026-12-07T18:05:00Z")

    refused = store.write(REF, taken, expect_owner="laptop", expect_state=STATE_SAVED)

    assert refused.refused and not refused.written
    assert refused.read is not None and refused.read.state == STATE_WORKING
    assert ticket.count("edit_comment") == 0
    stale = store.write(
        REF,
        taken,
        expect_owner="laptop",
        expect_state=STATE_WORKING,
        expect_changed="2026-12-07T18:00:00Z",
    )
    assert stale.refused and ticket.count("edit_comment") == 0
    assert store.write(
        REF,
        taken,
        expect_owner="laptop",
        expect_state=STATE_WORKING,
        expect_changed=working.changed,
    ).ok
    assert store.read(REF, full=True).owner == "desk"


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Two machines, ``laptop`` and ``desktop``, on one ticket and one remote."""
    remote = make_remote(tmp_path)
    map_origin(monkeypatch, remote)
    provider = FakeLeaseProvider()
    wiring = wire(monkeypatch)
    return types.SimpleNamespace(
        wiring=wiring,
        provider=provider,
        laptop=wiring.add(make_machine(tmp_path, "laptop", remote, provider)),
        desktop=wiring.add(make_machine(tmp_path, "desktop", remote, provider)),
        events=record_events(monkeypatch),
    )


def saved_on_laptop(world):
    """The laptop worked the item and saved it: the lease is ``laptop / saved``."""
    work = world.laptop.checkout(BRANCH)
    commit_file(work, "done.py", "print('done')\n", "a commit never pushed")
    world.laptop.start(REF, work)
    assert world.laptop.save(REF).ok
    assert lease(world) == ("laptop", STATE_SAVED)


def lease(world):
    read = world.laptop.store.read(REF, full=True)
    return read.owner, read.state


def set_lease(world, owner, state):
    """What ``owner``'s own verb writes: the comment, edited in place."""
    read = world.laptop.store.read(REF, full=True)
    result = world.laptop.store.write(
        REF,
        Lease(owner, state, ownership.now(), read.checkouts),
        expect_owner=read.owner,
    )
    assert result.ok


def while_starting(machine, change):
    """Run ``change`` once, when ``machine`` starts its first session: after
    ``resume`` read the lease and before it writes it."""
    real = machine.tmux.spawn
    done = []

    def spawn(*args, **kwargs):
        if not done:
            done.append(True)
            change()
        return real(*args, **kwargs)

    machine.tmux.spawn = spawn
    return done


def nothing_left_running(machine):
    assert machine.registry.find_by_work_item(REF) is None
    assert machine.tmux.killed == [machine.target(REF)]
    assert machine.tmux.states.get(machine.target(REF)) is None
    assert ownership_local.standing(machine.registry, REF) != ownership_local.OWNER


def test_resume_refuses_when_the_saving_instance_went_back_to_work_meanwhile(
    world, monkeypatch, capsys
):
    """
    Scenario: the owner resumes its own item while another instance prepares a resume
      Given the ownership comment says the item is saved by "laptop"
      And "desktop" runs `checkpoint resume` without a take-over and has read that
      When "laptop" resumes the item itself before "desktop" writes
      Then the run on "desktop" is refused: a take-over is needed
      And the ownership comment still names "laptop", working
      And nothing is left running on "desktop"

    Requirement: docs/specs/issue-566/requirements.md#R6.3 R6.13 R7.1
    """
    saved_on_laptop(world)
    desktop = world.desktop
    changed = while_starting(desktop, lambda: set_lease(world, "laptop", STATE_WORKING))
    monkeypatch.setattr(checkpoint_command, "_cli_config", lambda: desktop.config)
    capsys.readouterr()

    code = cli.main(["checkpoint", "resume", REF])

    printed = capsys.readouterr().out
    assert changed, "the lease was never changed under the run"
    assert code != 0 and "--take-over" in printed and "laptop" in printed
    assert lease(world) == ("laptop", STATE_WORKING)
    nothing_left_running(desktop)
    assert [name for name, _ in world.events if name == "checkpoint.resumed"] == []
    assert world.wiring.resumes == [(REF, False)]


def test_the_mcp_tool_never_takes_an_item_from_an_instance_that_went_back_to_work(
    world,
):
    """
    Scenario: the same, asked through the MCP tool, which has no take-over
      Given the ownership comment says the item is saved by "laptop"
      And the `checkpoint_resume` tool is called on "desktop"
      When "laptop" resumes the item itself before "desktop" writes
      Then the call is an error that says a take-over is needed
      And the ownership comment still names "laptop", working
      And nothing is left running on "desktop"

    Requirement: docs/specs/issue-566/requirements.md#R7.1 R10.3
    """
    import json

    saved_on_laptop(world)
    desktop = world.desktop
    changed = while_starting(desktop, lambda: set_lease(world, "laptop", STATE_WORKING))
    with TestClient(world.wiring.app(desktop), base_url=BASE_URL) as http:
        result = McpClient(http).request(
            "tools/call",
            {"name": "checkpoint_resume", "arguments": {"work_item": REF}},
        )["result"]

    text = "".join(part.get("text", "") for part in result.get("content") or [])
    assert changed and result.get("isError")
    [item] = json.loads(text[text.index("{") :])["items"]
    assert (item["outcome"], item["reason"]) == ("refused", "needs-take-over")
    assert lease(world) == ("laptop", STATE_WORKING)
    nothing_left_running(desktop)


def test_a_resume_refuses_when_a_third_instance_took_the_saved_item_meanwhile(world):
    """
    Scenario: another instance resumes the saved item first
      Given the ownership comment says the item is saved by "laptop"
      And "desktop" runs `checkpoint resume` without a take-over
      When instance "tower" writes itself as working before "desktop" writes
      Then the run on "desktop" is refused and names "tower"
      And the ownership comment still names "tower"

    Requirement: docs/specs/issue-566/requirements.md#R6.3 R7.1
    """
    saved_on_laptop(world)
    desktop = world.desktop
    while_starting(desktop, lambda: set_lease(world, "tower", STATE_WORKING))

    report = desktop.resume(REF)

    assert (report.outcome, report.reason) == ("refused", "needs-take-over")
    assert "tower" in report.detail and report.previous_owner == "tower"
    assert lease(world) == ("tower", STATE_WORKING)
    nothing_left_running(desktop)


def test_a_take_over_decides_again_when_the_previous_owner_saves_meanwhile(world):
    """
    Scenario: the instance being taken over from saves while the take-over prepares
      Given the ownership comment names "laptop", working
      And "desktop" runs `checkpoint resume --take-over`
      When "laptop" saves the item before "desktop" writes
      Then "desktop" decides again from the lease as it is: a saved item is resumed
      And the run is not reported as a take-over, and no unpushed work is lost

    Requirement: docs/specs/issue-566/requirements.md#R6.2 R7.1 R7.2
    """
    saved_on_laptop(world)
    set_lease(world, "laptop", STATE_WORKING)
    desktop = world.desktop
    while_starting(desktop, lambda: set_lease(world, "laptop", STATE_SAVED))

    report = desktop.resume(REF, take_over=True)

    assert report.outcome == "resumed", report.detail
    assert not report.take_over and not report.unrecoverable
    assert report.previous_owner == "laptop"
    assert lease(world) == ("desktop", STATE_WORKING)
    assert [n for n, _ in world.events if n == "checkpoint.taken_over"] == []


def test_a_take_over_still_proceeds_when_the_saved_owner_goes_back_to_work(world):
    """
    Scenario: a take-over was asked for and the decision table still allows the run
      Given the ownership comment says the item is saved by "laptop"
      And "desktop" runs `checkpoint resume --take-over`
      When "laptop" resumes the item itself before "desktop" writes
      Then "desktop" takes the item over, and says that unpushed work is lost

    Requirement: docs/specs/issue-566/requirements.md#R7.1 R7.2
    """
    saved_on_laptop(world)
    desktop = world.desktop
    while_starting(desktop, lambda: set_lease(world, "laptop", STATE_WORKING))

    report = desktop.resume(REF, take_over=True)

    assert report.outcome == "resumed", report.detail
    assert report.take_over and report.unrecoverable
    assert lease(world) == ("desktop", STATE_WORKING)
    [taken] = [f for n, f in world.events if n == "checkpoint.taken_over"]
    assert taken["previous_owner"] == "laptop"


# -- a checkout-list update that cannot be confirmed -------------------------------------


def break_reads(ticket):
    def fail():
        ticket.fail = LeaseProviderError("502 Bad Gateway")

    return fail


def test_a_checkout_update_that_cannot_be_read_back_is_unreadable(tmp_path, ticket):
    """
    Scenario: the confirming read of a checkout-list update fails
      Given instance alpha owns an item whose session made a new branch
      When a full check edits the comment's checkout list and cannot read it back
      Then the answer is "unreadable", not the answer of the read made before
      And the next check, with the ticket readable again, may act

    Requirement: docs/specs/issue-566/requirements.md#R4.9 R7.8
    """
    guard, where = guard_on(tmp_path, ticket)
    assert guard.check(REF, full=True).act
    where["name"] = "the-loop/issue-15-work"
    ticket.after["edit_comment"] = break_reads(ticket)

    decision = guard.check(REF, full=True)

    assert ticket.count("edit_comment") == 1
    assert decision.outcome == ownership_guard.UNREADABLE and not decision.act
    ticket.fail = None
    assert guard.check(REF, full=True).act


def test_a_checkout_update_whose_first_read_fails_is_unreadable(tmp_path, ticket):
    """
    Scenario: the read before a checkout-list update fails
      Given instance alpha owns an item whose session made a new branch
      When the comment is brought up to date after an act, and the update's own read fails
      Then the answer is "unreadable", and nothing was edited

    Requirement: docs/specs/issue-566/requirements.md#R4.9 R7.8
    """
    guard, where = guard_on(tmp_path, ticket)
    assert guard.check(REF, full=True).act
    where["name"] = "the-loop/issue-15-work"
    ticket.after["list_comments"] = break_reads(ticket)

    decision = guard.after_act(REF)

    assert ticket.count("edit_comment") == 0
    assert decision.outcome == ownership_guard.UNREADABLE and not decision.act


def test_a_checkout_update_that_fails_to_edit_is_unreadable(tmp_path, ticket):
    """
    Scenario: the ticket system refuses the edit of the checkout list
      Given instance alpha owns an item whose session made a new branch
      When the edit of the comment fails
      Then the answer is "unreadable": the update was neither made nor confirmed

    Requirement: docs/specs/issue-566/requirements.md#R4.9
    """
    guard, where = guard_on(tmp_path, ticket)
    assert guard.check(REF, full=True).act
    where["name"] = "the-loop/issue-15-work"
    ticket.fail_on["edit_comment"] = LeaseProviderError("403 Forbidden")

    assert guard.check(REF, full=True).outcome == ownership_guard.UNREADABLE


@pytest.mark.parametrize("hook", ["list_comments", "edit_comment"])
def test_a_checkout_update_that_finds_another_owner_stands_down(
    tmp_path, ticket, events, hook
):
    """
    Scenario: another instance takes the item while the checkout list is updated
      Given instance alpha owns an item whose session made a new branch
      When the update's first read, or its confirming read, names instance beta
      Then alpha stands down, as for any read that names another owner

    Requirement: docs/specs/issue-566/requirements.md#R7.3 R7.6
    """
    guard, where = guard_on(tmp_path, ticket)
    assert guard.check(REF, full=True).act
    where["name"] = "the-loop/issue-15-work"
    ticket.after[hook] = lambda: scenario.take_over(ticket, "beta")

    decision = guard.after_act(REF)

    assert decision.outcome == ownership_guard.OWNED_ELSEWHERE
    assert decision.owner == "beta"
    assert ownership_local.standing(guard.registry, REF) == ownership_local.STOOD_DOWN
    assert len(scenario.named(events, "checkpoint.stood_down")) == 1


def test_a_checkout_update_that_was_made_and_confirmed_admits(tmp_path, ticket):
    """
    Scenario: the checkout list is updated and read back naming this instance
      Given instance alpha owns an item whose session made a new branch
      When a full check updates the comment
      Then alpha may act, and the comment lists the new branch
      And a check that finds nothing to update may act and writes nothing

    Requirement: docs/specs/issue-566/requirements.md#R4.5
    """
    guard, where = guard_on(tmp_path, ticket)
    assert guard.check(REF, full=True).act
    where["name"] = "the-loop/issue-15-work"

    assert guard.check(REF, full=True).act
    assert [c.branch for c in scenario.lease_of(ticket).checkouts] == [where["name"]]
    writes = ticket.writes
    assert guard.check(REF, full=True).act and guard.after_act(REF).act
    assert ticket.writes == writes
    assert dataclasses.asdict(scenario.lease_of(ticket))["owner"] == "alpha"
    assert lease_mod.WRITE_REFUSED == "refused"
