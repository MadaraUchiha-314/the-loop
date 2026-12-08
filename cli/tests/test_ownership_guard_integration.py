"""Integration tests: the ownership guard, at every path that acts on an item (issue-566).

Feature: An instance acts on a work item only while the ticket's ownership comment names it
Requirement: docs/specs/issue-566/requirements.md (R4, R5, R7)

Each scenario drives the real ``Dispatcher`` — intake, worker, spawn and respawn
paths — with the tmux double of the dispatcher tests and one in-memory ticket
(``FakeLeaseProvider``) that stores comments with authors and change times.
"Another instance took over" is an edit of the ownership comment by the-loop's
own account that names another instance: what ``checkpoint resume --take-over``
on the other machine writes.
"""

import json
import subprocess
import time
from pathlib import Path

import pytest

import conftest
from checkpoint_fakes import FakeLeaseProvider
from conftest import FakeTmux
from the_loop import eventlog, ownership, ownership_local
from the_loop.control import ControlConfig
from the_loop.core import ownership_guard, watchdog
from the_loop.core import sessions as core_sessions
from the_loop.core.lease import LeaseStore
from the_loop.core.ownership_guard import OwnershipGuard
from the_loop.harness.claude_code import ClaudeCodeAdapter
from the_loop.instance import InstanceConfig
from the_loop.ownership import Checkout, Lease
from the_loop.sessions import Session, SessionRegistry, WorkItemRef
from the_loop.trust import TrustConfig
from the_loop.webhook.dispatcher import Dispatcher, RoutingConfig
from the_loop.webhook.router import RoutedEvent
from the_loop.workspace import Workspace
from watchdog_world import ASKS, NODES, WATCHDOG, World

REF = "github:octo/repo#15"
PR_REF = "github:octo/repo#16"
OTHER = "github:octo/repo#99"
ITEM = WorkItemRef.parse(REF)
BOT = "the-loop-bot"


def wait_until(predicate, timeout=5.0, interval=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class AvailableClaudeAdapter(ClaudeCodeAdapter):
    """Real adapter, faked availability: the binary is never executed."""

    def is_available(self):
        return True


class RecordingReactor:
    """Every reaction the dispatcher asks for, as (delivery id, state)."""

    def __init__(self):
        self.reactions = []

    def react(self, routed, state):
        self.reactions.append((routed.delivery_id, state))
        return True


class GitWorkspace(Workspace):
    """``prepare`` answers with one real git checkout the test made."""

    def __init__(self, root, checkout):
        super().__init__(root, strategy="clone")
        self.checkout = checkout

    def prepare(self, target, slug, *, branch=None, require_branch=False, timeout=None):
        return Path(self.checkout)


@pytest.fixture
def events(monkeypatch):
    """Every event emitted, as (type, fields), in order."""
    seen = []
    real = eventlog.emit

    def record(event_type, *args, **fields):
        seen.append((event_type, fields))
        return real(event_type, *args, **fields)

    monkeypatch.setattr(eventlog, "emit", record)
    return seen


@pytest.fixture
def ticket():
    """The one ticket system every instance of a test reads and writes."""
    return FakeLeaseProvider(viewer=BOT, authorized=("operator",))


def make_dispatcher(
    tmp_path,
    ticket,
    name="alpha",
    tmux=None,
    workspace=None,
    spawn="never",
    stores=None,
):
    """One instance's daemon: its own state root, the shared ticket."""
    dispatcher = Dispatcher(
        registry=SessionRegistry(tmp_path / name / "local"),
        adapters={"claude": AvailableClaudeAdapter()},
        config=RoutingConfig(
            control=ControlConfig(require_start_command=False),
            portable_dir=str(tmp_path / name / "portable"),
            harness_trust=TrustConfig(enabled=False),
            instance=InstanceConfig(name=name),
            spawn_on_unmatched=spawn,
        ),
        tmux_runner=tmux or FakeTmux(),
        workspace=workspace,
        reactor=RecordingReactor(),  # type: ignore[arg-type]
        lease_stores=stores if stores is not None else LeaseStore(ticket),
    )
    return dispatcher


def tmux_of(dispatcher) -> FakeTmux:
    """The dispatcher's tmux double, typed as the double."""
    assert isinstance(dispatcher.tmux, FakeTmux)
    return dispatcher.tmux


def reactions_of(dispatcher) -> list:
    reactor = dispatcher.reactor
    assert isinstance(reactor, RecordingReactor)
    return reactor.reactions


def session_of(registry, ref) -> Session:
    session = registry.find_by_work_item(ref)
    assert session is not None, f"no live session for {ref}"
    return session


def register(dispatcher, cwd, ref=REF):
    item = WorkItemRef.parse(ref)
    return dispatcher.registry.register(
        Session(
            work_item=item,
            harness="claude",
            harness_session_id="5f0c9a8e-0d6c-4b8e-9a51-6d1c3c1e2f10",
            cwd=str(cwd),
            tmux_target=f"loop-{item.slug}",
        )
    )


def comment_event(delivery, ref=REF, body="please look again"):
    number = WorkItemRef.parse(ref).number
    return RoutedEvent(
        event="issue_comment",
        action="created",
        delivery_id=delivery,
        work_items=[WorkItemRef.parse(ref)],
        payload={
            "action": "created",
            "repository": {"full_name": "octo/repo"},
            "issue": {"number": number},
            "comment": {"id": 1, "body": body, "user": {"login": "octo"}},
            "sender": {"login": "octo"},
        },
    )


def deliver(dispatcher, delivery, ref=REF):
    """Hand one comment to the daemon and wait until its session has it."""
    before = len(tmux_of(dispatcher).delivers)
    dispatcher.handle(comment_event(delivery, ref))
    assert wait_until(lambda: len(tmux_of(dispatcher).delivers) > before)
    # The worker's tail — the registry write, the comment's upkeep — is done
    # when the item's lock is free again.
    assert wait_until(lambda: delivery in _recent(dispatcher, ref))
    with ownership_local.item_lock(dispatcher.registry, ref, timeout=5):
        pass


def refuse(dispatcher, delivery, reason, ref=REF):
    """Hand one comment to the daemon and wait until its worker has refused it.

    The intake reads no ticket for an ordinary event: the worker that takes
    the event off its queue checks ownership, before the acknowledging
    reaction, and settles it with ``reason``.
    """
    dispatcher.handle(comment_event(delivery, ref))
    assert wait_until(lambda: dispatcher.delivery_outcome(delivery) == reason)
    with ownership_local.item_lock(dispatcher.registry, ref, timeout=5):
        pass


def _recent(dispatcher, ref=REF):
    session = dispatcher.registry.find_by_work_item(ref)
    return session.recent_deliveries if session else []


def lease_body(owner, state=ownership.STATE_WORKING, checkouts=()):
    return ownership.render(
        Lease(owner, state, "2026-12-07T18:02:11Z", tuple(checkouts)), "github"
    )


def take_over(ticket, owner="beta", ref=REF):
    """What the other machine's take-over writes: the comment, edited in place."""
    (comment,) = ownership_comments(ticket, ref)
    ticket.edit(ref, comment.id, lease_body(owner), editor=BOT)


def ownership_comments(ticket, ref=REF):
    return [c for c in ticket.comments(ref) if ownership.is_marked(c.body)]


def lease_of(ticket, ref=REF) -> Lease:
    (comment,) = ownership_comments(ticket, ref)
    lease = ownership.parse(comment.body, "github").lease
    assert lease is not None, "the ownership comment does not parse"
    return lease


def dropped(events, reason):
    return [
        f
        for name, f in events
        if name == "dispatch.dropped" and f.get("reason") == reason
    ]


def named(events, name):
    return [f for n, f in events if n == name]


def git(cwd, *args):
    subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, timeout=30
    )


def git_checkout(path, branch="main"):
    """A real repository with one commit, on ``branch``."""
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", branch)
    git(path, "config", "user.name", "Test Operator")
    git(path, "config", "user.email", "operator@example.invalid")
    git(path, "config", "commit.gpgsign", "false")
    (path / "README.md").write_text("seed\n", encoding="utf-8")
    git(path, "add", "--", "README.md")
    git(path, "commit", "-q", "-m", "seed")
    return path


@pytest.fixture(autouse=True)
def _isolated_git(monkeypatch, tmp_path):
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-global-config"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(tmp_path / "no-system-config"))


# -- task 4: the guard ------------------------------------------------------------------


def test_the_old_machine_stays_up_and_stands_down_at_its_next_event(
    tmp_path, ticket, events
):
    """
    Feature: The crash case — the old machine stands down
    Scenario: the old machine stays up and stands down at its next event
      Given instance alpha works an item and its ownership comment names alpha
      And another instance took the item over while alpha's daemon kept running
      When the next event for the item reaches alpha
      Then alpha does not deliver it, and posts no reaction and no reply
      And alpha writes nothing to the ticket
      And alpha records that it stood down for the other instance and pauses the item's sessions
      And `checkpoint.stood_down` names the work item, alpha and the owner
      And every later event, assignment, notice and nudge for the item is refused without a provider read
      And the item's session record and checkout stay where they are

    Requirement: docs/specs/issue-566/requirements.md#R7.3 R7.4 R7.5 R7.6 R7.7
    """
    alpha = make_dispatcher(tmp_path, ticket)
    register(alpha, tmp_path / "wt")
    try:
        deliver(alpha, "c-1")
        assert lease_of(ticket).owner == "alpha"
        delivered = list(tmux_of(alpha).delivers)
        reactions = list(reactions_of(alpha))

        take_over(ticket, "beta")
        writes = ticket.writes
        refuse(alpha, "c-2", "not-owner")

        assert tmux_of(alpha).delivers == delivered
        assert reactions_of(alpha) == reactions
        assert ticket.writes == writes
        assert lease_of(ticket).owner == "beta"
        # The event reached the item's worker, which refused it before the
        # acknowledging reaction; the two after it never leave the intake.
        assert [q["delivery_id"] for q in named(events, "dispatch.queued")] == [
            "c-1",
            "c-2",
        ]
        (drop,) = dropped(events, "not-owner")
        assert drop["work_item"] == REF and drop["delivery_id"] == "c-2"
        assert alpha.delivery_outcome("c-2") == "not-owner"
        record = ownership_local.load(alpha.registry, REF)
        assert record.standing == ownership_local.STOOD_DOWN
        assert record.owner == "beta"
        session = alpha.registry.find_by_work_item(REF)
        assert session is not None and session.is_paused
        assert session.cwd == str(tmp_path / "wt")
        (stood,) = named(events, "checkpoint.stood_down")
        assert (stood["work_item"], stood["instance"], stood["owner"]) == (
            REF,
            "alpha",
            "beta",
        )

        # From here on the local record answers: nothing is asked of the ticket.
        reads = ticket.reads
        alpha.handle(comment_event("c-3"))
        alpha.handle(comment_event("c-4", body="the-loop resume"))
        assert alpha._deliver_assignment(ITEM, None, "do the next node") is False
        assert alpha._notify_owner(ITEM, WorkItemRef.parse(PR_REF), "merged") == (
            "skipped"
        )
        assert ticket.reads == reads
        assert ticket.writes == writes
        assert tmux_of(alpha).delivers == delivered
        assert tmux_of(alpha).spawns == []
        assert reactions_of(alpha) == reactions
        assert len(dropped(events, "not-owner")) == 3
        assert len(named(events, "checkpoint.stood_down")) == 1
        assert session_of(alpha.registry, REF).is_paused
    finally:
        alpha.stop(timeout=5)


def test_ownership_cannot_be_read_so_nothing_is_delivered(tmp_path, ticket, events):
    """
    Feature: The guard fails closed
    Scenario: ownership cannot be read, so nothing is delivered
      Given instance alpha works an item
      And the ticket system does not answer
      When an event for the item reaches alpha
      Then alpha does not deliver it and posts no reaction
      And the event is recorded as dropped with the reason `ownership-unreadable`
      And alpha's standing and its session are unchanged
      When the ticket system answers again
      Then the next event is checked again and delivered

    Requirement: docs/specs/issue-566/requirements.md#R7.8
    """
    alpha = make_dispatcher(tmp_path, ticket)
    register(alpha, tmp_path / "wt")
    try:
        deliver(alpha, "c-1")
        delivered = list(tmux_of(alpha).delivers)
        reactions = list(reactions_of(alpha))

        ticket.fail = RuntimeError("503 from the ticket system")
        refuse(alpha, "c-2", "ownership-unreadable")
        assert alpha._deliver_assignment(ITEM, None, "do the next node") is False

        assert tmux_of(alpha).delivers == delivered
        assert reactions_of(alpha) == reactions
        (drop,) = dropped(events, "ownership-unreadable")
        assert drop["delivery_id"] == "c-2"
        assert alpha.delivery_outcome("c-2") == "ownership-unreadable"
        assert ownership_local.standing(alpha.registry, REF) == ownership_local.OWNER
        assert not session_of(alpha.registry, REF).is_paused
        assert named(events, "checkpoint.stood_down") == []

        ticket.fail = None
        deliver(alpha, "c-3")
        assert [ref for ref, _ in tmux_of(alpha).delivers] == [REF, REF]
    finally:
        alpha.stop(timeout=5)


def test_a_second_ownership_comment_by_an_authorized_user_is_seen_at_the_next_event(
    tmp_path, ticket, events
):
    """
    Feature: The newest valid ownership comment is the lease
    Scenario: a second ownership comment by an authorized user is seen at the next event
      Given instance alpha works an item and has read its ownership comment
      When someone who is not authorized posts a comment that looks like an ownership comment
      Then alpha's next event is delivered as before
      When an authorized user posts a second ownership comment that names another instance
      Then alpha's next event sees it with the two requests of a normal check
      And alpha stands down and does not deliver the event

    Requirement: docs/specs/issue-566/requirements.md#R4.7
    """
    alpha = make_dispatcher(tmp_path, ticket)
    register(alpha, tmp_path / "wt")
    try:
        deliver(alpha, "c-1")

        ticket.post(REF, lease_body("mallory-box"), "mallory")
        deliver(alpha, "c-2")
        assert ownership_local.standing(alpha.registry, REF) == ownership_local.OWNER

        ticket.post(REF, lease_body("beta"), "operator")
        delivered = list(tmux_of(alpha).delivers)
        calls = len(ticket.calls)
        refuse(alpha, "c-3", "not-owner")

        assert tmux_of(alpha).delivers == delivered
        assert [name for name, _ in ticket.calls[calls:]] == [
            "get_comment",
            "list_comments",
        ]
        assert ticket.calls[-1][1]["since"]
        record = ownership_local.load(alpha.registry, REF)
        assert (record.standing, record.owner) == (ownership_local.STOOD_DOWN, "beta")
        assert len(dropped(events, "not-owner")) == 1
        # Alpha's own comment is untouched: a stood-down instance never writes.
        assert sorted(
            lease.owner
            for lease in (
                ownership.parse(c.body, "github").lease
                for c in ownership_comments(ticket)
            )
            if lease is not None
        ) == ["alpha", "beta", "mallory-box"]
    finally:
        alpha.stop(timeout=5)


# -- task 5: every path that acts ---------------------------------------------------------


def test_a_saved_item_drops_events_and_survives_a_daemon_restart(
    tmp_path, ticket, events
):
    """
    Feature: After save, the machine takes no event for the item
    Scenario: a saved item drops events and survives a daemon restart
      Given instance alpha saved an item
      When a comment, a `resume` keyword and a graph assignment for the item reach alpha
      Then none is delivered, none gets a reaction, and no session is started or respawned
      And each event is recorded as dropped with the reason `item-saved`
      And no request is made to the ticket system
      When alpha's daemon restarts
      Then the item is still saved, and its events are still dropped
      When the item is resumed on alpha
      Then the next event is delivered, and none of the dropped ones is replayed

    Requirement: docs/specs/issue-566/requirements.md#R5.1 R5.2 R5.3 R5.5 R5.6 R5.7
    """
    tmux = FakeTmux()
    alpha = make_dispatcher(tmp_path, ticket, tmux=tmux)
    register(alpha, tmp_path / "wt")
    store = LeaseStore(ticket)
    try:
        deliver(alpha, "c-1")
        # What `checkpoint save` leaves behind: the standing, the paused
        # sessions, and the comment in the state `saved`.
        with ownership_local.item_lock(alpha.registry, REF, timeout=5):
            ownership_local.mark_saved(alpha.registry, REF, owner="alpha")
            assert ownership_guard.pause_item_sessions(alpha.registry, REF)
        assert store.write(
            REF,
            Lease("alpha", ownership.STATE_SAVED, ownership.now()),
            expect_owner="alpha",
        ).ok
        delivered = list(tmux.delivers)
        reactions = list(reactions_of(alpha))
        calls = len(ticket.calls)
        # A dead tmux session is what would make a delivery respawn one.
        tmux.session_missing = True

        alpha.handle(comment_event("c-2"))
        alpha.handle(comment_event("c-3", body="the-loop resume"))
        assert alpha._deliver_assignment(ITEM, None, "do the next node") is False

        assert tmux.delivers == delivered and tmux.spawns == []
        assert reactions_of(alpha) == reactions
        assert len(ticket.calls) == calls
        assert [d["delivery_id"] for d in dropped(events, "item-saved")] == [
            "c-2",
            "c-3",
        ]
        assert alpha.delivery_outcome("c-2") == "item-saved"
        assert session_of(alpha.registry, REF).is_paused
    finally:
        alpha.stop(timeout=5)

    # The daemon restarts: a new process state, the same files.
    ownership_guard._MEMOS.clear()
    again = make_dispatcher(tmp_path, ticket, tmux=tmux)
    try:
        results = again.ownership.check_all()
        assert results[REF].outcome == ownership_guard.SAVED_HERE
        # The start-up check reads the ticket once, to learn whether another
        # instance resumed the item. An event after it reads nothing.
        assert len(ticket.calls) == calls + 1
        calls = len(ticket.calls)
        again.handle(comment_event("c-4"))
        assert len(ticket.calls) == calls
        assert ownership_local.standing(again.registry, REF) == ownership_local.SAVED
        assert tmux.delivers == delivered and tmux.spawns == []
        assert reactions_of(again) == []
        assert len(dropped(events, "item-saved")) == 3

        # What `checkpoint resume` on this instance leaves behind.
        tmux.session_missing = False
        assert store.write(
            REF,
            Lease("alpha", ownership.STATE_WORKING, ownership.now()),
            expect_owner="alpha",
        ).ok
        with ownership_local.item_lock(again.registry, REF, timeout=5):
            ownership_local.mark_owner(again.registry, REF, owner="alpha")
            assert ownership_guard.resume_item_sessions(again.registry, REF)
        deliver(again, "c-5")
        assert len(tmux.delivers) == len(delivered) + 1
        assert _recent(again) == ["c-1", "c-5"]
    finally:
        again.stop(timeout=5)


def test_a_saved_item_another_instance_resumed_reads_as_stood_down_after_a_restart(
    tmp_path, ticket, events
):
    """
    Feature: After save, the machine takes no event for the item
    Scenario: a saved item that another instance resumed reads as stood down after a restart
      Given instance alpha saved an item
      And instance beta resumed it, so the ownership comment names beta
      When an event for the item reaches alpha before its daemon restarts
      Then it is dropped as `item-saved` and the ticket is not read
      When alpha's daemon restarts
      Then alpha stands down from the item, which now reads as owned by beta
      And alpha has written nothing to the ticket

    Requirement: docs/specs/issue-566/requirements.md#R5.1 R7.4 R7.5 R7.6
    """
    tmux = FakeTmux()
    alpha = make_dispatcher(tmp_path, ticket, tmux=tmux)
    register(alpha, tmp_path / "wt")
    try:
        deliver(alpha, "c-1")
        with ownership_local.item_lock(alpha.registry, REF, timeout=5):
            ownership_local.mark_saved(alpha.registry, REF, owner="alpha")
            assert ownership_guard.pause_item_sessions(alpha.registry, REF)
        take_over(ticket, owner="beta")
        delivered = list(tmux.delivers)
        calls = len(ticket.calls)

        alpha.handle(comment_event("c-2"))

        assert len(ticket.calls) == calls
        assert alpha.delivery_outcome("c-2") == "item-saved"
        assert ownership_local.standing(alpha.registry, REF) == ownership_local.SAVED
    finally:
        alpha.stop(timeout=5)

    ownership_guard._MEMOS.clear()
    again = make_dispatcher(tmp_path, ticket, tmux=tmux)
    try:
        writes = ticket.writes
        results = again.ownership.check_all()

        assert results[REF].outcome == ownership_guard.OWNED_ELSEWHERE
        record = ownership_local.load(again.registry, REF)
        assert record.standing == ownership_local.STOOD_DOWN
        assert record.owner == "beta"
        assert ticket.writes == writes
        assert lease_of(ticket).owner == "beta"
        assert [e["owner"] for e in named(events, "checkpoint.stood_down")] == ["beta"]
        again.handle(comment_event("c-3"))
        assert tmux.delivers == delivered and tmux.spawns == []
        assert again.delivery_outcome("c-3") == "not-owner"
    finally:
        again.stop(timeout=5)


def test_the_first_session_start_creates_the_ownership_comment_and_later_changes_edit_it_in_place(
    tmp_path, ticket, lease_tickets
):
    """
    Feature: One ownership comment, edited in place
    Scenario: the first session start creates the ownership comment and later changes edit it in place
      Given a work item no instance has started
      When instance alpha starts the first session for it
      Then one ownership comment names alpha in the state `working` with the item's repository and branch
      When the session creates a branch in its checkout and the next event is handled
      Then the same comment lists the new branch, and no second comment exists
      When a pull request with its own checkout is linked to the item
      Then the same comment lists that pull request's repository and branch
      And an event that changes nothing writes nothing

    Requirement: docs/specs/issue-566/requirements.md#R4.1 R4.4 R4.5
    """
    checkout = git_checkout(tmp_path / "wt")
    alpha = make_dispatcher(
        tmp_path,
        ticket,
        workspace=GitWorkspace(tmp_path / "ws", checkout),
        spawn="always",
    )
    try:
        assert ownership_comments(ticket) == []
        alpha.handle(comment_event("c-1"))
        assert wait_until(lambda: ownership_comments(ticket) != [])
        with ownership_local.item_lock(alpha.registry, REF, timeout=5):
            pass
        assert [ref for ref, *_ in tmux_of(alpha).spawns] == [REF]
        (first,) = ownership_comments(ticket)
        assert first.author == BOT
        lease = lease_of(ticket)
        assert (lease.owner, lease.state) == ("alpha", ownership.STATE_WORKING)
        assert lease.checkouts == (Checkout.work_item("octo/repo", "main"),)
        assert ownership_local.standing(alpha.registry, REF) == ownership_local.OWNER
        assert ticket.count("create_comment") == 1

        git(checkout, "checkout", "-q", "-b", "the-loop/issue-15-work")
        deliver(alpha, "c-2")
        (second,) = ownership_comments(ticket)
        assert second.id == first.id
        assert lease_of(ticket).checkouts == (
            Checkout.work_item("octo/repo", "the-loop/issue-15-work"),
        )

        # An event that changes nothing: the two reads of a check, no write.
        writes = ticket.writes
        deliver(alpha, "c-3")
        assert ticket.writes == writes

        # A pull request gets a session of its own, in a checkout of its own,
        # and is then linked by that session (`the-loop sessions link-pr`).
        pr_checkout = git_checkout(tmp_path / "wt-pr", branch="the-loop/issue-15-impl")
        record = session_of(alpha.registry, REF)
        endpoint = Session(
            work_item=WorkItemRef.parse(PR_REF),
            harness="claude",
            harness_session_id="",
            cwd=str(pr_checkout),
            tmux_target="loop-github-octo-repo-16",
        )
        record.pull_requests.append(endpoint)
        alpha.registry.save_endpoint(REF, endpoint)
        lease_tickets["github"] = ticket
        config = {
            "routing": {"registryDir": str(alpha.registry.root)},
            "state": {"root": str(tmp_path / "alpha")},
            "instance": {"name": "alpha"},
        }
        core_sessions.link_pull_request(REF, "16", config=config)

        (third,) = ownership_comments(ticket)
        assert third.id == first.id
        assert lease_of(ticket).checkouts == (
            Checkout.work_item("octo/repo", "the-loop/issue-15-work"),
            Checkout.pull_request(16, "octo/repo", "the-loop/issue-15-impl"),
        )
        assert ticket.count("create_comment") == 1
    finally:
        alpha.stop(timeout=5)


def test_an_event_costs_at_most_two_provider_reads_and_a_saved_item_none(
    tmp_path, ticket
):
    """
    Feature: The check before each event is cheap
    Scenario: a normal event reads the known comment and what changed since
      Given instance alpha works an item and has read its ownership comment once
      When an event for the item is delivered
      Then the ticket system was asked twice: for the known comment, and for the comments changed since the last check
      And never for the whole thread
      When the item is saved on alpha and an event arrives
      Then the ticket system is not asked at all

    Requirement: docs/specs/issue-566/testing-plan.md (T7), requirements.md#R5.1
    """
    alpha = make_dispatcher(tmp_path, ticket)
    register(alpha, tmp_path / "wt")
    try:
        deliver(alpha, "c-1")
        for delivery in ("c-2", "c-3", "c-4"):
            reads, calls = ticket.reads, len(ticket.calls)
            deliver(alpha, delivery)
            made = ticket.calls[calls:]
            assert ticket.reads - reads <= 2
            assert [name for name, _ in made] == ["get_comment", "list_comments"]
            assert made[1][1]["since"], "the listing must be by change time"

        with ownership_local.item_lock(alpha.registry, REF, timeout=5):
            ownership_local.mark_saved(alpha.registry, REF, owner="alpha")
            ownership_guard.pause_item_sessions(alpha.registry, REF)
        reads = ticket.reads
        alpha.handle(comment_event("c-5"))
        assert ticket.reads == reads
    finally:
        alpha.stop(timeout=5)


def test_an_item_another_instance_owns_is_not_started_here(tmp_path, ticket, events):
    """
    Feature: A session start confirms ownership first
    Scenario: a start for an item another instance works starts nothing here
      Given an item whose ownership comment names instance beta
      And instance alpha holds nothing of the item
      When an event that would start a session reaches alpha
      Then alpha starts no session, makes no checkout and posts no reaction
      And the event is recorded as dropped with the reason `not-owner`
      And alpha keeps no record of the item

    Requirement: docs/specs/issue-566/requirements.md#R7.3 R7.4
    """
    ticket.post(REF, lease_body("beta"), BOT)
    alpha = make_dispatcher(tmp_path, ticket, spawn="always")
    try:
        alpha.handle(comment_event("c-1"))
        assert wait_until(lambda: dropped(events, "not-owner") != [])
        with ownership_local.item_lock(alpha.registry, REF, timeout=5):
            pass
        assert tmux_of(alpha).spawns == []
        assert reactions_of(alpha) == []
        assert alpha.registry.find_by_work_item(REF) is None
        assert not ownership_local.load(alpha.registry, REF).known
        assert named(events, "checkpoint.stood_down") == []
        assert ticket.writes == 0
    finally:
        alpha.stop(timeout=5)


def test_the_watcher_types_nothing_into_an_item_another_instance_took(
    tmp_path, monkeypatch, ticket
):
    """
    Feature: A paste that is not an event passes the guard
    Scenario: the watcher's nudge is not typed into an item another instance took
      Given an idle session that the watcher owes a nudge
      And another instance took the item over
      When the watcher's cycle runs
      Then nothing is pasted, and the instance stands down
      Given the same idle session on an item this instance still owns
      Then the nudge is pasted

    Requirement: docs/specs/issue-566/requirements.md#R7.3 R7.4
    """
    world = World(tmp_path, monkeypatch)
    world.register(REF, "loop-github-octo-repo-15")
    world.register(OTHER, "loop-github-octo-repo-99")
    for ref in (REF, OTHER):
        world.started(-1, ref=ref)
        world.ended(0, ref=ref)
    guard = OwnershipGuard(world.registry, instance="alpha", stores=LeaseStore(ticket))
    assert guard.check(REF).act and guard.check(OTHER).act
    take_over(ticket, "beta", REF)
    try:
        watchdog.run_cycle(
            now=world.at(10).now(),
            registry=world.registry,
            log_path=world.log,
            watchdog=WATCHDOG,
            asks=ASKS,
            deliver=world.tmux.deliver,
            publish=world.publish,
            resolve=lambda endpoint, node: dict(NODES.get(node) or {}),
            admit=guard.acting,
        )
        assert [ref for ref, _ in world.tmux.delivers] == [OTHER]
        assert (
            ownership_local.standing(world.registry, REF) == ownership_local.STOOD_DOWN
        )
        assert session_of(world.registry, REF).is_paused
    finally:
        eventlog.reset()


# -- task 6: the check at daemon start -----------------------------------------------------


def test_take_over_then_the_old_machine_starts_its_daemon_and_stands_down(
    tmp_path, ticket, events
):
    """
    Feature: The crash case — the old machine stands down
    Scenario: take-over, then the old machine starts its daemon and stands down
      Given instance alpha worked two items and stopped without a save
      And another instance took one of them over
      And the ownership of a third item cannot be read
      When alpha's daemon starts
      Then before any event is accepted it reads each item's comments in full
      And it stands down for the item that was taken, and pauses its sessions
      And it keeps working the item it still owns
      And the unreadable item stops nothing: it is not acted on until a later check succeeds
      When an event for the taken item arrives
      Then it is dropped, no session is respawned, and the ticket is neither read nor written

    Requirement: docs/specs/issue-566/requirements.md#R7.1 R7.3 R7.4 R7.5 R7.6 R7.7 (and the review comment on Requirement 7)
    """
    broken = "github:octo/repo#404"
    first = make_dispatcher(tmp_path, ticket)
    for ref in (REF, OTHER, broken):
        register(first, tmp_path / "wt", ref)
    try:
        deliver(first, "c-1", REF)
        deliver(first, "c-2", OTHER)
        deliver(first, "c-3", broken)
    finally:
        first.stop(timeout=5)
    take_over(ticket, "beta", REF)

    # The old machine wakes up: nothing of the old process is left but its files.
    ownership_guard._MEMOS.clear()
    events.clear()

    def stores(ref):
        if ref.ref == broken:
            raise RuntimeError("the ticket system is down for this one")
        return LeaseStore(ticket)

    tmux = FakeTmux()
    tmux.session_missing = True  # the machine rebooted: every tmux session is gone
    alpha = make_dispatcher(tmp_path, ticket, tmux=tmux, stores=stores)
    try:
        calls = len(ticket.calls)
        results = alpha.ownership.check_all()

        assert results[REF].outcome == ownership_guard.OWNED_ELSEWHERE
        assert results[OTHER].outcome == ownership_guard.ACT
        assert results[broken].outcome == ownership_guard.UNREADABLE
        made = ticket.calls[calls:]
        assert [(name, args["ref"], args.get("since", "")) for name, args in made] == [
            ("list_comments", REF, ""),
            ("list_comments", OTHER, ""),
        ]
        record = ownership_local.load(alpha.registry, REF)
        assert (record.standing, record.owner) == (ownership_local.STOOD_DOWN, "beta")
        assert session_of(alpha.registry, REF).is_paused
        assert not session_of(alpha.registry, OTHER).is_paused
        (stood,) = named(events, "checkpoint.stood_down")
        assert (stood["work_item"], stood["instance"], stood["owner"]) == (
            REF,
            "alpha",
            "beta",
        )
        assert tmux.spawns == [] and tmux.delivers == []

        calls, writes = len(ticket.calls), ticket.writes
        alpha.handle(comment_event("c-4", REF))
        refuse(alpha, "c-5", "ownership-unreadable", broken)
        assert len(dropped(events, "not-owner")) == 1
        assert len(dropped(events, "ownership-unreadable")) == 1
        assert len(ticket.calls) == calls and ticket.writes == writes
        assert tmux.spawns == [] and reactions_of(alpha) == []
        assert lease_of(ticket, REF).owner == "beta"
    finally:
        alpha.stop(timeout=5)


def test_the_service_checks_every_held_item_before_it_serves(tmp_path, lease_tickets):
    """
    Feature: The check at daemon start
    Scenario: the service's start check reads the instance's own registry and never raises
      Given a configuration that names an instance and its state root
      And a session record for an item another instance took, and one for an item whose ticket cannot be read
      When the service runs its check at start
      Then the taken item is stood down
      And the check returns without raising

    Requirement: docs/specs/issue-566/requirements.md#R7.3
    """
    ticket = FakeLeaseProvider(viewer=BOT)
    lease_tickets["github"] = ticket
    registry = SessionRegistry(tmp_path / "state" / "local")
    for ref in (REF, "jira:example.atlassian.net/PROJ-7"):
        item = WorkItemRef.parse(ref)
        registry.register(
            Session(
                work_item=item,
                harness="claude",
                harness_session_id="s",
                cwd=str(tmp_path / "wt"),
                tmux_target=f"loop-{item.slug}",
            )
        )
    ticket.post(REF, lease_body("beta"), BOT)
    lease_tickets["jira"] = FakeLeaseProvider(name="jira")
    lease_tickets["jira"].fail = RuntimeError("Jira is down")
    config = {"state": {"root": str(tmp_path / "state")}, "instance": {"name": "alpha"}}

    results = conftest.REAL_CHECK_AT_START(config)

    assert results[REF].outcome == ownership_guard.OWNED_ELSEWHERE
    assert session_of(registry, REF).is_paused
    (jira,) = [d for ref, d in results.items() if ref != REF]
    assert jira.outcome == ownership_guard.UNREADABLE


# -- T10: migration ----------------------------------------------------------------------


def test_migration_no_comment_an_item_with_a_session_gets_one_at_its_first_check(
    tmp_path, ticket, events
):
    """
    Feature: An item started before this change keeps working
    Scenario: an item with a session and no ownership comment gets one at its first check
      Given a work item with a live session on instance alpha, started before this change
      And no ownership comment on its ticket
      When the first event for it is checked
      Then the ownership comment is created, naming alpha in the state `working`
      And the event is delivered as before
      And an unnamed instance is named `default` in the comment

    Requirement: docs/specs/issue-566/requirements.md#R4.1 (testing-plan T10)
    """
    alpha = make_dispatcher(tmp_path, ticket)
    register(alpha, tmp_path / "wt")
    unnamed = make_dispatcher(tmp_path, ticket, name="")
    register(unnamed, tmp_path / "wt2", OTHER)
    try:
        assert ticket.comments(REF) == []
        deliver(alpha, "c-1")
        lease = lease_of(ticket)
        assert (lease.owner, lease.state) == ("alpha", ownership.STATE_WORKING)
        assert ownership_local.standing(alpha.registry, REF) == ownership_local.OWNER
        assert dropped(events, "not-owner") == []

        deliver(unnamed, "c-2", OTHER)
        assert lease_of(ticket, OTHER).owner == "default"
    finally:
        alpha.stop(timeout=5)
        unnamed.stop(timeout=5)


def test_migration_old_state_a_file_without_the_ownership_section_is_checked_not_refused(
    tmp_path, ticket, events
):
    """
    Feature: An item started before this change keeps working
    Scenario: a local state file without the ownership section reads as unknown and is checked
      Given a session record written before this change, with no ownership section
      And the ticket's ownership comment names this instance
      When an event for the item arrives
      Then the instance reads the ticket instead of refusing, and delivers the event
      And it records its standing as owner
      Given the same kind of record for an item whose comment names another instance
      Then the check stands the instance down for that item

    Requirement: docs/specs/issue-566/requirements.md#R4.1 R7.3 (testing-plan T10)
    """
    alpha = make_dispatcher(tmp_path, ticket)
    register(alpha, tmp_path / "wt")
    register(alpha, tmp_path / "wt2", OTHER)
    ticket.post(REF, lease_body("alpha"), BOT)
    ticket.post(OTHER, lease_body("beta"), BOT)
    for ref in (REF, OTHER):
        path = Path(alpha.registry.root) / f"{WorkItemRef.parse(ref).slug}.json"
        assert "ownership" not in json.loads(path.read_text())
        assert ownership_local.standing(alpha.registry, ref) == ownership_local.UNKNOWN
    try:
        deliver(alpha, "c-1")
        assert ownership_local.standing(alpha.registry, REF) == ownership_local.OWNER
        assert ticket.writes == 0

        refuse(alpha, "c-2", "not-owner", OTHER)
        record = ownership_local.load(alpha.registry, OTHER)
        assert (record.standing, record.owner) == (ownership_local.STOOD_DOWN, "beta")
        assert [ref for ref, _ in tmux_of(alpha).delivers] == [REF]
    finally:
        alpha.stop(timeout=5)
