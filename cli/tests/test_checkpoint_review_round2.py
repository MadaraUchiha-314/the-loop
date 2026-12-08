"""Checkpoint save / resume: what the second code review of issue-566 found.

Each group is one finding, and each test fails on the code as it was reviewed.

* R1 — a damaged ownership comment is unreadable for EVERY reader, and the
  ``checkpoint`` verbs name the comment they recorded;
* R2 — a busy item lock is not an ownership answer: a worker waits for it;
* R3 — an intake check that cannot finish in time is finished off the ingress
  thread, and the event is not lost;
* R4 — a paste nested under an unlocked intake admission takes the lock itself;
* R5 — on GitHub the last editor decides, not a comparison of two clocks;
* R6 — the default branch is asked for, never guessed;
* two nits on ``sessions restart``.

Spec: docs/specs/issue-566/requirements.md R2, R4, R5, R6, R7 and its security
considerations; design.md § The ownership check and its lifecycle.
"""

from __future__ import annotations

import logging
import re
import threading
import time

import pytest
import test_ownership_guard_integration as scenario
import test_ownership_review_fixes as round1
from checkpoint_fakes import FakeLeaseProvider
from checkpoint_instances import commit_file, git, isolate_git, make_remote
from checkpoint_machines import make_machine, map_origin
from ghfakes import FakeGitHubClient

from the_loop import checkpoint_git, ownership, ownership_local
from the_loop.core import checkpoint, ownership_guard
from the_loop.core import lease as lease_mod
from the_loop.core import sessions as core_sessions
from the_loop.core.lease import GitHubLeaseProvider, LeaseStore
from the_loop.ghapi import GitHubApiError
from the_loop.jiraformat import from_jira, to_jira
from the_loop.ownership import Checkout, Lease
from the_loop.sessions import WorkItemRef
from the_loop.webhook import dispatcher as dispatcher_mod

REF = "github:octo/repo#15"
OTHER = "github:octo/repo#99"
ITEM = WorkItemRef.parse(REF)
BOT = "the-loop-bot"
BRANCH = "the-loop/issue-15"
T0 = "2026-12-07T18:02:11Z"
LEASE = Lease("laptop", "working", T0, (Checkout.work_item("octo/repo", BRANCH),))
CONFIG = {"routing": {"authorizedUsers": ["operator"]}}

events = scenario.events
config = round1.config
registry = round1.registry
runner = round1.runner
taken = round1.taken
hold_lock = round1.hold_lock
command_event = round1.command_event


@pytest.fixture
def ticket():
    return FakeLeaseProvider(viewer=BOT, authorized=("operator",))


def body(owner="laptop", state="working", provider="github"):
    return ownership.render(Lease(owner, state, T0, LEASE.checkouts), provider)


def with_note(text):
    """The ownership comment with a note typed under its fields."""
    noted = re.sub(r"(?m)^(Changed: \S+)$", r"\1\n\nplease keep this one", text)
    assert noted != text
    return noted


def quotes(text):
    """The ways an authorized user mentions the comment without it being one."""
    return {
        "a code fence": f"it says:\n```\n{text}```\n",
        "a block quote": "\n".join(f"> {line}" for line in text.split("\n")),
        "a longer message": f"I think desk should have it:\n\n{text}",
    }


# -- R1: a damaged ownership comment is unreadable for every reader --------------------


def test_r1_the_skeleton_is_the_heading_first_and_the_marker_below_it():
    for provider in ("github", "jira"):
        text = body(provider=provider)
        if provider == "jira":
            text = from_jira(to_jira(text, "3"), markers=True)
        assert ownership.parse(text, provider).lease is not None
        assert ownership.has_skeleton(text, provider)
        damaged = with_note(text)
        assert ownership.parse(damaged, provider).lease is None
        assert ownership.has_skeleton(damaged, provider), provider
        assert ownership.has_skeleton(text.replace("\n", "\r\n") + "\r\n\r\n", provider)
        for how, quoted in quotes(text).items():
            assert not ownership.has_skeleton(quoted, provider), (provider, how)
    assert not ownership.has_skeleton("", "github")
    assert not ownership.has_skeleton(None, "github")
    huge = with_note(body()).replace("please", "x" * ownership.MAX_BODY)
    assert not ownership.has_skeleton(huge)


def test_r1_a_note_under_the_fields_is_unreadable_from_a_fresh_store(ticket):
    """The reviewer's missing test: the real comment, damaged, read by a store
    that has never seen the item and is told no comment id."""
    made = LeaseStore(ticket).create(REF, LEASE)
    ticket.edit(REF, made.comment_id, with_note(body()), editor="operator")

    fresh = LeaseStore(ticket)
    read = fresh.read(REF, full=True)
    assert read.unreadable and read.code == lease_mod.MALFORMED
    assert not read.transient and read.comment_id == made.comment_id
    # The cheap read of a process that only knows a cursor answers the same.
    assert LeaseStore(ticket).read(REF, full=False, since=T0).unreadable
    decision = checkpoint.decide_resume(read, this_instance="desk", take_over=False)
    assert decision.action == checkpoint.UNREADABLE
    assert fresh.create(REF, LEASE).status == lease_mod.WRITE_ERROR
    assert fresh.write(REF, LEASE, expect_owner="laptop").status == (
        lease_mod.WRITE_ERROR
    )
    assert ticket.count("create_comment") == 1 and ticket.count("edit_comment") == 0

    # Repaired by a trusted account, it counts again for everyone.
    ticket.edit(REF, made.comment_id, body(), editor="operator")
    assert LeaseStore(ticket).read(REF, full=True).owner == "laptop"


def test_r1_a_note_after_the_markers_is_unreadable_from_a_fresh_store(ticket):
    """A note typed at the very end, below the markers, damages the comment as
    much as one typed between the fields: no reader may take it for "no owner"."""
    made = LeaseStore(ticket).create(REF, LEASE)
    ticket.edit(
        REF, made.comment_id, body() + "\nplease keep this one\n", editor="operator"
    )

    read = LeaseStore(ticket).read(REF, full=True)

    assert read.unreadable and read.comment_id == made.comment_id
    decision = checkpoint.decide_resume(read, this_instance="desk", take_over=False)
    assert decision.action == checkpoint.UNREADABLE


def test_r1_a_damaged_comment_by_a_stranger_is_still_nothing(ticket):
    ticket.post(REF, with_note(body("mallory-box")), "mallory")
    assert LeaseStore(ticket).read(REF, full=True).absent


def test_r1_a_newer_quote_by_an_authorized_user_is_ignored_on_purpose(ticket):
    """A marked comment that is NOT in the skeleton form is a mention, for
    every reader, also when it is the newest: the real comment still wins."""
    owner = LeaseStore(ticket)
    made = owner.create(REF, LEASE)
    for quoted in quotes(body("desk")).values():
        ticket.post(REF, quoted, "operator")
    for store in (owner, LeaseStore(ticket)):
        read = store.read(REF, full=True)
        assert read.found and read.owner == "laptop"
        assert read.comment_id == made.comment_id and read.duplicates == ()


@pytest.fixture
def move(tmp_path, monkeypatch):
    """Two machines on one ticket and one bare remote."""
    isolate_git(monkeypatch, tmp_path)
    remote = make_remote(tmp_path)
    map_origin(monkeypatch, remote)
    provider = FakeLeaseProvider()

    class Move:
        ticket = provider
        origin = remote

        @staticmethod
        def machine(name, **kwargs):
            return make_machine(tmp_path, name, remote, provider, **kwargs)

    return Move


def working_item(laptop):
    """The item worked by ``laptop``: a session, the comment, the local record."""
    work = laptop.checkout(BRANCH)
    laptop.start(REF, work)
    guard = ownership_guard.guard_for(
        laptop.config, registry=laptop.registry, stores=laptop.store
    )
    assert guard.check(REF, full=True).act
    record = ownership_local.load(laptop.registry, REF)
    assert record.standing == ownership_local.OWNER and record.comment_id
    return guard, record.comment_id


def test_r1_another_instance_does_not_start_an_item_whose_comment_is_damaged(move):
    """
    Feature: An instance acts on a work item only while the ownership comment names it
    Scenario: a note added to the ownership comment stops every instance
      Given laptop works an item and its ownership comment names laptop
      And an authorized user adds a note under the comment's fields
      When `checkpoint resume` runs on desk, which has never read the item
      Then desk refuses because ownership is unreadable, and posts no comment
      And laptop reads the same, and does not stand down

    Requirement: docs/specs/issue-566/requirements.md#R4.7 R4.9 R7.8
    """
    laptop, desk = move.machine("laptop"), move.machine("desk")
    guard, comment_id = working_item(laptop)
    move.ticket.edit(REF, comment_id, with_note(body()), editor="operator")
    writes = move.ticket.writes

    report = desk.resume(REF)
    assert not report.ok and report.outcome == checkpoint.OUTCOME_REFUSED
    assert report.reason == checkpoint.UNREADABLE
    assert desk.registry.find_by_work_item(REF) is None
    show = checkpoint.show(
        REF, config=desk.config, store=LeaseStore(move.ticket), registry=desk.registry
    )
    assert show.lease.unreadable and show.resume.action == checkpoint.UNREADABLE

    decision = guard.check(REF, full=True)
    assert decision.outcome == ownership_guard.UNREADABLE and not decision.busy
    assert ownership_local.standing(laptop.registry, REF) == ownership_local.OWNER
    assert move.ticket.writes == writes
    assert len(scenario.ownership_comments(move.ticket)) == 1


def count_stores(monkeypatch, provider):
    """Every lease store a ``checkpoint`` verb builds for itself, as a list."""
    built: list = []

    def store_for(ref, config=None, **kwargs):
        built.append(LeaseStore(provider))
        return built[-1]

    monkeypatch.setattr(checkpoint.lease_module, "store_for", store_for)
    return built


def test_r1_the_checkpoint_verbs_name_the_comment_they_recorded(move, monkeypatch):
    """A verb builds a store per run, so the store knows no comment: the id is
    the one this machine recorded. The comment is damaged here by a note typed
    below its markers, which every reader takes for unreadable."""
    laptop = move.machine("laptop")
    _, comment_id = working_item(laptop)
    damaged = body() + "\nnote to self\n"
    assert ownership.has_skeleton(damaged)
    move.ticket.edit(REF, comment_id, damaged, editor="operator")
    assert LeaseStore(move.ticket).read(REF, full=True).unreadable
    built = count_stores(monkeypatch, move.ticket)
    writes = move.ticket.writes

    shown = checkpoint.show(REF, config=laptop.config, registry=laptop.registry)
    assert shown.lease.unreadable and shown.lease.code == lease_mod.MALFORMED
    saved = checkpoint.save(
        REF,
        config=laptop.config,
        registry=laptop.registry,
        runner=laptop.tmux,
        turn_running=lambda _ref: False,
    )
    assert saved.outcome == checkpoint.OUTCOME_REFUSED
    assert saved.reason == checkpoint.UNREADABLE
    resumed = checkpoint.resume(
        REF,
        config=laptop.config,
        registry=laptop.registry,
        dispatcher=laptop.dispatcher,
        github=laptop.github,
    )
    assert resumed.outcome == checkpoint.OUTCOME_REFUSED
    assert resumed.reason == checkpoint.UNREADABLE
    assert move.ticket.writes == writes
    assert len(built) == 3  # one store per run, for show, save and resume


def test_r1_a_verb_builds_one_store_for_its_whole_run(move, monkeypatch):
    laptop = move.machine("laptop")
    _, comment_id = working_item(laptop)
    built = count_stores(monkeypatch, move.ticket)
    known = []
    real = LeaseStore.read

    def read(self, ref, *, full, known_comment_id=None, since=None):
        known.append(known_comment_id)
        return real(
            self, ref, full=full, known_comment_id=known_comment_id, since=since
        )

    monkeypatch.setattr(LeaseStore, "read", read)

    saved = checkpoint.save(
        REF,
        config=laptop.config,
        registry=laptop.registry,
        runner=laptop.tmux,
        turn_running=lambda _ref: False,
    )
    assert saved.ok, saved.detail
    assert len(built) == 1
    # Every read the verb itself asked for named the recorded comment. (The
    # store's own read-back after a write relies on what it just read.)
    assert known.count(comment_id) >= 2 and set(known) <= {comment_id, None}
    assert known[0] == known[1] == comment_id

    del built[:], known[:]
    resumed = checkpoint.resume(
        REF,
        config=laptop.config,
        registry=laptop.registry,
        dispatcher=laptop.dispatcher,
        github=laptop.github,
    )
    assert resumed.ok, resumed.detail
    assert len(built) == 1
    assert known and known[0] == comment_id


# -- R2: a busy lock is not an ownership answer ------------------------------------------


def test_r2_a_busy_lock_has_its_own_reason(tmp_path, ticket):
    guard, _ = round1.owning_guard(tmp_path, ticket, lock_timeout=0.05)
    done = hold_lock(guard.registry)
    try:
        with guard.acting(REF) as decision:
            assert decision.busy and not decision.act
            assert decision.reason == ownership_guard.REASON_BUSY == "item-busy"
            assert decision.reason != ownership_guard.REASON_UNREADABLE
    finally:
        done()
    assert ownership_guard.REASON_BUSY in dispatcher_mod.SETTLED_OWNERSHIP


def test_r2_the_bound_is_the_longest_a_checkpoint_verb_may_hold_the_lock():
    """`checkpoint`'s own limit for one operation, plus its wait for a turn."""
    assert dispatcher_mod.OWNERSHIP_LOCK_SECONDS == (
        checkpoint.SERVICE_SECONDS + checkpoint.DEFAULT_WAIT_SECONDS
    )
    assert dispatcher_mod.OWNERSHIP_LOCK_SECONDS > ownership_guard.DEFAULT_LOCK_TIMEOUT
    assert 0 < dispatcher_mod.OWNERSHIP_LOCK_SLICE_SECONDS < 30


def test_r2_a_worker_waits_for_the_lock_and_then_delivers(
    tmp_path, ticket, events, monkeypatch, caplog
):
    """
    Feature: The check before each event
    Scenario: an event that arrives while the item's lock is held is not lost
      Given instance alpha works an item
      And another operation on the item holds its lock for a while
      When a person's comment for the item reaches alpha
      Then the item's worker waits for the lock, and says so once
      And the comment is delivered when the lock is free

    Requirement: docs/specs/issue-566/requirements.md#R7.3
    """
    monkeypatch.setattr(dispatcher_mod, "OWNERSHIP_LOCK_SLICE_SECONDS", 0.05)
    alpha = scenario.make_dispatcher(tmp_path, ticket)
    scenario.register(alpha, tmp_path / "wt")
    try:
        scenario.deliver(alpha, "c-1")
        # What every other caller of the guard waits: far less than the hold.
        alpha.ownership.lock_timeout = 0.05
        done = hold_lock(alpha.registry)
        try:
            with caplog.at_level(logging.INFO, logger="the-loop.gh-webhook"):
                alpha.handle(scenario.comment_event("c-2"))
                time.sleep(0.5)
            assert not alpha.delivery_outcome("c-2")
            assert len(scenario.tmux_of(alpha).delivers) == 1
        finally:
            done()
        assert scenario.wait_until(lambda: len(scenario.tmux_of(alpha).delivers) == 2)
        assert scenario.dropped(events, "ownership-unreadable") == []
        assert scenario.dropped(events, "item-busy") == []
        waiting = [r for r in caplog.records if "waiting for" in r.getMessage()]
        assert len(waiting) == 1 and REF in waiting[0].getMessage()
    finally:
        alpha.stop(timeout=5)


def test_r2_an_event_is_given_up_only_when_the_bound_passes(
    tmp_path, ticket, events, monkeypatch, caplog
):
    monkeypatch.setattr(dispatcher_mod, "OWNERSHIP_LOCK_SLICE_SECONDS", 0.05)
    monkeypatch.setattr(dispatcher_mod, "OWNERSHIP_LOCK_SECONDS", 0.3)
    alpha = scenario.make_dispatcher(tmp_path, ticket)
    scenario.register(alpha, tmp_path / "wt")
    try:
        scenario.deliver(alpha, "c-1")
        reactions = list(scenario.reactions_of(alpha))
        reads = ticket.reads
        done = hold_lock(alpha.registry)
        try:
            with caplog.at_level(logging.WARNING, logger="the-loop.gh-webhook"):
                alpha.handle(scenario.comment_event("c-2"))
                assert scenario.wait_until(lambda: bool(alpha.delivery_outcome("c-2")))
        finally:
            done()
        assert alpha.delivery_outcome("c-2") == "item-busy"
        (drop,) = scenario.dropped(events, "item-busy")
        assert drop["work_item"] == REF and drop["delivery_id"] == "c-2"
        assert scenario.dropped(events, "ownership-unreadable") == []
        warned = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert any(REF in r.getMessage() and "lock" in r.getMessage() for r in warned)
        # Nothing was pasted, written or reacted to without the lock.
        assert len(scenario.tmux_of(alpha).delivers) == 1
        assert scenario.reactions_of(alpha) == reactions
        assert ticket.reads == reads and ticket.writes == 1
    finally:
        alpha.stop(timeout=5)


def test_r2_a_worker_waiting_for_the_lock_is_reported_by_stop(
    tmp_path, ticket, monkeypatch
):
    monkeypatch.setattr(dispatcher_mod, "OWNERSHIP_LOCK_SLICE_SECONDS", 0.05)
    alpha = scenario.make_dispatcher(tmp_path, ticket)
    scenario.register(alpha, tmp_path / "wt")
    scenario.deliver(alpha, "c-1")
    done = hold_lock(alpha.registry)
    try:
        alpha.handle(scenario.comment_event("c-2"))
        alpha.handle(scenario.comment_event("c-3"))
        time.sleep(0.2)
        abandoned = alpha.stop(timeout=0.2)
        assert sorted(abandoned) == ["c-2", "c-3"]
    finally:
        done()
    time.sleep(0.3)
    # Reported as abandoned, so never delivered afterwards.
    assert len(scenario.tmux_of(alpha).delivers) == 1
    assert not alpha.delivery_outcome("c-2")


# -- R3: an intake check that cannot finish in time ---------------------------------------


@pytest.fixture
def slow(tmp_path, monkeypatch):
    """Instance alpha, working two items on a ticket system that can be slow.
    Its control commands come from ``operator``."""
    ticket = round1.Slow(viewer=BOT)
    alpha = scenario.make_dispatcher(tmp_path, ticket)
    alpha.config.authorized_users = ["operator"]
    alpha.ownership._sleep = lambda _seconds: None
    scenario.register(alpha, tmp_path / "wt")
    scenario.register(alpha, tmp_path / "wt2", OTHER)
    scenario.deliver(alpha, "c-1")
    scenario.deliver(alpha, "c-2", OTHER)
    monkeypatch.setattr(dispatcher_mod, "OWNERSHIP_INTAKE_SECONDS", 0.1)
    yield alpha, ticket
    ticket.delay = 0.0
    ticket.fail = None
    alpha.stop(timeout=5)


def paused(alpha, ref=REF):
    return scenario.session_of(alpha.registry, ref).is_paused


def test_r3_a_command_whose_check_is_slow_is_executed_off_the_ingress_thread(
    slow, events
):
    """
    Feature: The guard fails closed, and loses no event doing so
    Scenario: a control command on an item whose ticket is slow to read
      Given instance alpha works an item whose ticket takes long to read
      When a control command for the item reaches alpha
      Then `handle` returns at the intake's deadline
      And the admission is repeated on another thread, with the normal timeout
      And the command is executed once that read confirms alpha owns the item

    Requirement: docs/specs/issue-566/requirements.md#R7.3 R7.8
    """
    alpha, ticket = slow
    ticket.delay = 0.4
    started = time.monotonic()
    alpha.handle(command_event("c-3", "the-loop pause"))
    took = time.monotonic() - started
    assert took < 0.35, "the intake waited past its deadline"
    assert not paused(alpha) and not alpha.delivery_outcome("c-3")

    assert scenario.wait_until(lambda: paused(alpha))
    assert scenario.wait_until(lambda: bool(alpha.delivery_outcome("c-3")))
    assert alpha.delivery_outcome("c-3") != "ownership-unreadable"
    (command,) = scenario.named(events, "control.command")
    assert command["command"] == "pause"
    assert scenario.dropped(events, "ownership-unreadable") == []
    assert not paused(alpha, OTHER)
    (deferred,) = scenario.named(events, "dispatch.intake_deferred")
    assert deferred["work_item"] == REF and deferred["delivery_id"] == "c-3"


def test_r3_one_items_events_keep_their_order_behind_a_deferred_one(slow, events):
    alpha, ticket = slow
    ticket.delay = 0.4
    delivers = len(scenario.tmux_of(alpha).delivers)
    alpha.handle(command_event("c-3", "the-loop pause"))
    # An ordinary comment, which the intake would queue at once — and whose
    # worker would then deliver it into a session the command is to pause.
    alpha.handle(scenario.comment_event("c-4"))
    assert not alpha.delivery_outcome("c-4") and not paused(alpha)

    def queued():
        return [f["delivery_id"] for f in scenario.named(events, "dispatch.queued")]

    assert queued() == []
    # Another item's event is not held behind this one.
    alpha.handle(scenario.comment_event("c-5", OTHER))
    assert queued() == ["c-5"]
    assert scenario.wait_until(
        lambda: len(scenario.tmux_of(alpha).delivers) == delivers + 1
    )

    assert scenario.wait_until(lambda: bool(alpha.delivery_outcome("c-4")))
    assert alpha.delivery_outcome("c-4") == "session-paused"
    assert paused(alpha)
    assert len(scenario.tmux_of(alpha).delivers) == delivers + 1
    order = [
        fields.get("delivery_id")
        for name, fields in events
        if fields.get("delivery_id") in ("c-3", "c-4")
        and name in ("control.command", "dispatch.dropped", "dispatch.queued")
    ]
    assert order[0] == "c-3" and "c-4" in order[1:]


def test_r3_a_failed_read_is_retried_before_the_event_is_settled(slow, events):
    alpha, ticket = slow
    failing = round1.Flaky(viewer=BOT)
    failing._memory = ticket._memory
    alpha.ownership._stores = lambda _ref: LeaseStore(failing)
    failing.failures = 1
    alpha.handle(command_event("c-3", "the-loop pause"))
    assert scenario.wait_until(lambda: paused(alpha))
    assert scenario.dropped(events, "ownership-unreadable") == []

    # A ticket system that stays down: unreadable after the retries, settled.
    failing.failures = 10**6
    alpha.handle(command_event("c-4", "the-loop pause", OTHER))
    assert scenario.wait_until(
        lambda: alpha.delivery_outcome("c-4") == "ownership-unreadable"
    )
    assert not paused(alpha, OTHER)
    (drop,) = scenario.dropped(events, "ownership-unreadable")
    assert drop["delivery_id"] == "c-4"
    assert len(scenario.named(events, "control.command")) == 1


def test_r3_a_completed_check_still_settles_at_the_intake(slow, events):
    """Not owner, and a damaged comment, are answers: nothing is deferred."""
    alpha, ticket = slow
    scenario.take_over(ticket, "beta")
    alpha.handle(command_event("c-3", "the-loop pause"))
    assert alpha.delivery_outcome("c-3") == "not-owner"
    (comment,) = scenario.ownership_comments(ticket, OTHER)
    ticket.edit(OTHER, comment.id, with_note(comment.body), editor=BOT)
    alpha.handle(command_event("c-4", "the-loop pause", OTHER))
    assert alpha.delivery_outcome("c-4") == "ownership-unreadable"
    assert scenario.named(events, "dispatch.intake_deferred") == []
    assert scenario.named(events, "control.command") == []


def test_r3_stop_reports_the_deferred_events_it_did_not_finish(slow, events):
    alpha, ticket = slow
    ticket.delay = 1.0
    alpha.handle(command_event("c-3", "the-loop pause"))
    alpha.handle(scenario.comment_event("c-4"))
    abandoned = alpha.stop(timeout=0.2)
    assert sorted(abandoned) == ["c-3", "c-4"]
    (record,) = scenario.named(events, "dispatch.abandoned")
    assert sorted(record["delivery_ids"]) == ["c-3", "c-4"]
    # The read that was under way ends later; what it allows is not done.
    assert scenario.wait_until(
        lambda: not [t for t in threading.enumerate() if t.name.startswith("intake-")]
    )
    assert not paused(alpha)
    assert scenario.named(events, "control.command") == []
    assert not alpha.delivery_outcome("c-3")


def test_r3_a_graceful_stop_finishes_the_deferred_events(slow, events):
    alpha, ticket = slow
    ticket.delay = 0.3
    alpha.handle(command_event("c-3", "the-loop pause"))
    assert alpha.stop(timeout=5) == []
    assert paused(alpha)


# -- R4: a paste nested under an unlocked admission ---------------------------------------


def test_r4_a_nested_act_waits_for_the_lock_the_intake_did_not_have(tmp_path, ticket):
    guard, _ = round1.owning_guard(tmp_path, ticket, lock_timeout=5.0)
    done = hold_lock(guard.registry)
    timer = threading.Timer(0.3, done)
    timer.start()
    try:
        with guard.acting(REF, wait=0, decide_only=True) as decision:
            assert decision.act and not decision.locked
            reads = ticket.reads
            started = time.monotonic()
            with guard.acting(REF) as nested:
                waited = time.monotonic() - started
                assert nested.act and nested.locked and not nested.busy
                assert waited >= 0.2
                # ... and it is this thread's lock now.
                with ownership_local.item_lock(guard.registry, REF, timeout=0):
                    pass
            # The intake's own read stands: no second one for the nested act.
            assert ticket.reads == reads
    finally:
        timer.cancel()
        done()


def test_r4_a_nested_act_is_refused_on_a_real_answer_only(tmp_path, ticket):
    guard, _ = round1.owning_guard(tmp_path, ticket, lock_timeout=0.2)
    done = hold_lock(guard.registry)
    try:
        with guard.acting(REF, wait=0, decide_only=True) as decision:
            assert decision.act and not decision.locked
            with guard.acting(REF) as nested:  # the whole bounded wait passed
                assert nested.busy and nested.reason == "item-busy"
            ownership_local.mark_saved(guard.registry, REF, owner="alpha")
            started = time.monotonic()
            with guard.acting(REF) as nested:
                assert not nested.act and nested.reason == "item-saved"
            assert time.monotonic() - started < 0.15  # an answer needs no lock
    finally:
        done()


def test_r4_the_intakes_own_paste_happens_once_the_worker_lets_go(
    tmp_path, ticket, monkeypatch
):
    """
    Feature: The check before each event
    Scenario: the intake acts for an item whose worker is mid-delivery
      Given instance alpha works an item, and its worker holds the item's lock
      When an event that makes the intake itself act reaches alpha
      Then the intake decides without the lock, as before
      And what the intake then pastes waits for the lock, and is pasted under it

    Requirement: docs/specs/issue-566/requirements.md#R7.3
    """
    alpha = scenario.make_dispatcher(tmp_path, ticket)
    alpha.config.authorized_users = ["operator"]
    scenario.register(alpha, tmp_path / "wt")
    pasted: list = []

    def paste():
        with ownership_local.item_lock(alpha.registry, REF, timeout=0):
            pasted.append(threading.current_thread().name)
        return True

    real = alpha._handle_owned
    answers: list = []

    def handle_owned(routed, locks, **kwargs):
        real(routed, locks, **kwargs)
        # What `_deliver_assignment` does when the intake advanced the graph.
        answers.append(alpha._if_owned(ITEM, None, paste))

    monkeypatch.setattr(alpha, "_handle_owned", handle_owned)
    try:
        scenario.deliver(alpha, "c-1")
        del pasted[:], answers[:]
        done = hold_lock(alpha.registry)
        ingress = threading.Thread(
            target=alpha.handle, args=(command_event("c-2", "the-loop pause"),)
        )
        try:
            ingress.start()
            assert scenario.wait_until(lambda: paused(alpha))  # decided unlocked
            time.sleep(0.2)
            assert pasted == [] and answers == []
        finally:
            done()
        ingress.join(5)
        assert answers == [True] and pasted == [ingress.name]
    finally:
        alpha.stop(timeout=5)


# -- R5: the last editor decides, not two clocks ------------------------------------------


@pytest.fixture
def github():
    client = FakeGitHubClient(viewer=BOT)
    store = LeaseStore(GitHubLeaseProvider(CONFIG, client=client))
    made = store.create(REF, LEASE)
    assert made.ok
    return client, store, made.comment_id


def moved(client, comment_id, at="2026-12-07T19:02:11Z"):
    """GitHub changes the comment's ``updated_at`` and records no edit."""
    created = client.comment_times[comment_id][0]
    client.comment_times[comment_id] = (created, at)


def test_r5_a_change_time_that_moved_without_an_edit_leaves_the_author_deciding(github):
    client, store, comment_id = github
    client.comment_editors.pop(comment_id, None)
    moved(client, comment_id)
    for _ in range(2):
        read = store.read(REF, full=True)
        assert read.found and read.owner == "laptop", read.reason
    assert (
        LeaseStore(GitHubLeaseProvider(CONFIG, client=client))
        .read(REF, full=True)
        .found
    )


def test_r5_the_editor_of_the_latest_edit_decides_whatever_its_time(github):
    client, store, comment_id = github
    # The last edit GitHub's other API knows of is an hour older than the
    # comment's change time. It is still the latest edit, and by the-loop.
    round1.github_edit(client, comment_id, body("desk"), BOT, T0)
    moved(client, comment_id)
    read = store.read(REF, full=True)
    assert read.found and read.owner == "desk"

    round1.github_edit(client, comment_id, body("mallory-box"), "mallory", T0)
    moved(client, comment_id, "2026-12-07T20:02:11Z")
    read = store.read(REF, full=True)
    assert read.unreadable and read.code == lease_mod.EDITED_BY_UNTRUSTED
    assert not read.transient

    # An edit by an account GitHub can no longer name is by nobody trusted.
    round1.github_edit(client, comment_id, body("ghost-box"), "", T0)
    moved(client, comment_id, "2026-12-07T21:02:11Z")
    assert store.read(REF, full=True).code == lease_mod.EDITED_BY_UNTRUSTED


def test_r5_an_editor_that_cannot_be_looked_up_is_unreadable_and_asked_again(
    github, monkeypatch
):
    client, store, comment_id = github
    round1.github_edit(client, comment_id, body("desk"), BOT, T0)
    moved(client, comment_id)
    answer = client.comment_last_editor

    def down(node_id, host=""):
        raise GitHubApiError("502 Bad Gateway", status=502)

    monkeypatch.setattr(client, "comment_last_editor", down)
    read = store.read(REF, full=True)
    assert read.unreadable and read.transient
    monkeypatch.setattr(client, "comment_last_editor", answer)
    assert store.read(REF, full=True).owner == "desk"
    asked = client.calls_to.count("comment_last_editor")
    assert store.read(REF, full=True).owner == "desk"
    assert client.calls_to.count("comment_last_editor") == asked  # remembered


# -- R6: the default branch is asked for, never guessed -----------------------------------


@pytest.fixture
def master(tmp_path, monkeypatch):
    """A clone, on ``master``, of a remote whose default branch is ``master``,
    with no ``origin/HEAD`` recorded."""
    isolate_git(monkeypatch, tmp_path)
    remote = make_remote(tmp_path)
    git(remote, "branch", "-m", "main", "master")
    git(remote, "symbolic-ref", "HEAD", "refs/heads/master")
    map_origin(monkeypatch, remote)
    machine = make_machine(tmp_path, "laptop", remote, FakeLeaseProvider())
    work = machine.checkout("master")
    git(work, "remote", "set-head", "origin", "-d")
    assert "origin/HEAD" not in git(work, "branch", "-r")
    return machine, work, remote


def test_r6_the_remote_is_asked_when_the_checkout_does_not_know(master):
    machine, work, remote = master
    assert checkpoint_git.default_branch(work) == "master"
    # A checkout that knows is not made to ask.
    git(work, "remote", "set-head", "origin", "master")
    git(work, "remote", "set-url", "origin", str(remote) + "-gone")
    assert checkpoint_git.default_branch(work) == "master"


def test_r6_save_does_not_push_work_to_a_default_branch_called_master(master):
    """
    Scenario: save refuses a checkout on the default branch that has work
      Given a checkout on `master`, the remote's default branch
      And the checkout has no record of the remote's default branch
      And it holds a commit the remote lacks
      When `checkpoint save` runs
      Then that checkout fails, with the reason that it is on the default branch
      And nothing is pushed

    Requirement: R2.9.
    """
    machine, work, remote = master
    commit_file(work, "done.py", "print('done')\n", "never pushed")
    (work / "notes.txt").write_text("half an idea\n", encoding="utf-8")
    machine.start(REF, work)
    on_remote = git(remote, "rev-parse", "refs/heads/master")
    head = git(work, "rev-parse", "HEAD")

    report = machine.save(REF)

    assert not report.ok
    [row] = report.checkouts
    assert row.reason == checkpoint.CHECKOUT_DEFAULT_BRANCH
    assert git(remote, "rev-parse", "refs/heads/master") == on_remote
    assert git(work, "rev-parse", "HEAD") == head


def test_r6_a_default_branch_nobody_can_name_refuses_a_checkout_with_work(master):
    machine, work, remote = master
    git(work, "checkout", "-q", "-b", BRANCH)
    git(work, "push", "-q", "-u", "origin", BRANCH)
    (work / "notes.txt").write_text("half an idea\n", encoding="utf-8")
    machine.start(REF, work)
    head = git(work, "rev-parse", "HEAD")
    git(work, "remote", "set-url", "origin", str(remote) + "-gone")
    assert checkpoint_git.default_branch(work) is None

    report = machine.save(REF)

    assert not report.ok
    [row] = report.checkouts
    assert row.reason == checkpoint.CHECKOUT_DEFAULT_UNKNOWN == "default-branch-unknown"
    assert "could not determine the default branch" in row.error
    assert git(work, "rev-parse", "HEAD") == head  # no checkpoint commit either
    assert "notes.txt" in git(work, "status", "--porcelain=v1")


def test_r6_a_clean_checkout_is_listed_when_the_default_branch_is_unknown(master):
    machine, work, remote = master
    git(work, "checkout", "-q", "-b", BRANCH)
    git(work, "push", "-q", "-u", "origin", BRANCH)
    machine.start(REF, work)
    git(work, "remote", "set-url", "origin", str(remote) + "-gone")
    [row] = machine.save(REF).checkouts
    assert row.ok and row.pushed_head == git(work, "rev-parse", "HEAD")


# -- nits: sessions restart ---------------------------------------------------------------


def test_a_dry_run_restart_reads_no_ticket_and_stands_nobody_down(
    config, registry, runner, taken
):
    reads = taken.reads
    result = core_sessions.restart_sessions(config=config, refs=[REF], dry_run=True)
    assert taken.reads == reads
    assert ownership_local.standing(registry, REF) == ownership_local.OWNER
    found = registry.find_by_work_item(REF)
    assert found is not None and not found.is_paused
    (row,) = result["sessions"]
    assert row["outcome"] not in ("refused", "skipped") and runner.respawned == []
    assert result["dryRun"] and result["exitCode"] == 0


def test_restart_all_fails_when_ownership_could_not_be_confirmed(
    config, registry, runner, taken
):
    registry.register(round1.session(OTHER))
    taken.fail = RuntimeError("503 from the ticket system")
    result = core_sessions.restart_sessions(config=config, all_sessions=True)
    assert {row["outcome"] for row in result["sessions"]} == {"skipped"}
    assert runner.respawned == []
    assert result["exitCode"] == 1
    errors = [m["text"] for m in result["messages"] if m["stream"] == "err"]
    assert any("2" in text and "confirm" in text for text in errors)


def test_restart_all_still_exits_zero_past_an_item_held_elsewhere(
    config, registry, runner, taken
):
    """Skipped because another instance owns it is an answer, not a failure."""
    registry.register(round1.session(OTHER))
    result = core_sessions.restart_sessions(config=config, all_sessions=True)
    rows = {row["ref"]: row["outcome"] for row in result["sessions"]}
    assert rows == {REF: "skipped", OTHER: "restarted"}
    assert result["exitCode"] == 0
