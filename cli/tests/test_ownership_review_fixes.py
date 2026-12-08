"""The ownership lease under pressure: what a code review of issue-566 found.

Each group is one finding, and each test fails on the code as it was reviewed.

* the comment's form: a quoted or extended ownership comment is not one;
* who may write it: the last editor counts, not only the author;
* the-loop's own account: a lookup that fails is "unreadable", never "absent";
* the local record: a session write and a standing write never lose each other;
* the check: a failing provider is retried for a worker, a busy lock refuses,
  a refusal for an item held nowhere here is remembered for a while;
* the intake: no provider call for an ordinary event;
* the operator's verbs: the ticket is asked before a reply, a restart, a start.

Spec: docs/specs/issue-566/requirements.md R4, R5, R7 and its security
considerations; design.md § The ownership check and its lifecycle.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time

import pytest
import test_ownership_guard_integration as scenario
from checkpoint_fakes import FakeLeaseProvider
from ghfakes import FakeGitHubClient, http_error
from jirafakes import FakeJiraClient, cloud_config

from the_loop import ghapi, ownership, ownership_local, strings
from the_loop.core import lease as lease_mod
from the_loop.core import ownership_guard, watchdog
from the_loop.core import sessions as core_sessions
from the_loop.core.lease import (
    GitHubLeaseProvider,
    JiraLeaseProvider,
    LeaseStore,
)
from the_loop.core.ownership_guard import OwnershipGuard
from the_loop.jiraapi import JiraApiError
from the_loop.jiraformat import from_jira, to_jira
from the_loop.ownership import Checkout, Lease
from the_loop.runner import TmuxResult
from the_loop.sessions.registry import Session, SessionRegistry
from the_loop.state import layout_from_config
from the_loop.workitem import WorkItemRef

REF = "github:octo/repo#15"
OTHER = "github:octo/repo#99"
JIRA_REF = "jira:acme.atlassian.net/PROJ-7"
ITEM = WorkItemRef.parse(REF)
BOT = "the-loop-bot"
T0 = "2026-12-07T18:02:11Z"
LEASE = Lease("laptop", "working", T0, (Checkout.work_item("octo/repo", "main"),))
CONFIG = {"routing": {"authorizedUsers": ["operator"]}}

# The watcher's own cycle: the suite replaces the name with a no-op (conftest).
REAL_CYCLE = watchdog._cycle

events = scenario.events
_isolated_git = scenario._isolated_git


@pytest.fixture
def ticket():
    return FakeLeaseProvider(viewer=BOT, authorized=("operator",))


@pytest.fixture
def store(ticket):
    return LeaseStore(ticket)


def body(owner="laptop", state="working"):
    return ownership.render(Lease(owner, state, T0, LEASE.checkouts))


# -- the comment's form: the whole body, or it is not an ownership comment -----------


def test_a_comment_that_quotes_the_ownership_comment_in_a_fence_is_not_one():
    quoted = f"status report, quoting the lease:\n```\n{body('evil')}```\n"
    parsed = ownership.parse(quoted)
    assert parsed.lease is None


def test_a_comment_that_quotes_it_in_a_blockquote_is_not_one():
    quoted = "\n".join(f"> {line}" for line in body("evil").split("\n"))
    parsed = ownership.parse(quoted)
    assert not parsed.marked and parsed.lease is None


@pytest.mark.parametrize(
    "changed",
    [
        pytest.param(lambda text: "see below\n\n" + text, id="prose before"),
        pytest.param(lambda text: text + "\nPS: thanks!\n", id="prose after"),
        pytest.param(
            lambda text: text.replace("State: working", "State: working\n\nnote"),
            id="prose between the fields",
        ),
        pytest.param(
            lambda text: text.replace("Owner: laptop", "Owner: laptop\nOwner: evil"),
            id="owner twice",
        ),
        pytest.param(
            lambda text: text.replace(f"Changed: {T0}", f"Changed: {T0}\nState: saved"),
            id="state twice",
        ),
        pytest.param(
            lambda text: text.replace(strings.t("ownership.comment.heading"), "hello"),
            id="another heading",
        ),
        pytest.param(
            lambda text: text.replace("🤖 _the-loop, autonomous comment_\n", ""),
            id="no attribution",
        ),
        pytest.param(
            lambda text: text.replace("<!-- the-loop:agent-comment -->\n", ""),
            id="no agent marker",
        ),
    ],
)
def test_a_body_that_is_more_or_less_than_the_form_is_not_an_ownership_comment(changed):
    parsed = ownership.parse(changed(body()))
    assert parsed.lease is None
    assert not parsed.marked or parsed.reason


def test_windows_line_endings_and_trailing_white_space_are_accepted():
    text = body().replace("\n", "\r\n") + "  \r\n\r\n"
    assert ownership.parse(text).lease == LEASE
    spaced = "\n".join(line + "  " for line in body().split("\n"))
    assert ownership.parse(spaced).lease == LEASE


def test_a_very_long_body_is_never_split_or_matched(monkeypatch):
    huge = body() + ("x" * 80 + "\n") * 20000

    def no_lines(_text):
        raise AssertionError("a body over the cap was split into lines")

    monkeypatch.setattr(ownership, "_lines", no_lines)
    started = time.monotonic()
    parsed = ownership.parse(huge)
    assert parsed.marked and parsed.lease is None and parsed.reason
    assert time.monotonic() - started < 0.5
    assert len(huge) > ownership.MAX_BODY


@pytest.mark.parametrize(
    "stamp",
    ["٢٠٢٦-12-07T18:02:11Z", "2026-12-07T18:02:1１Z", "२०२६-१२-०७T१८:०२:११Z"],
)
def test_only_ascii_digits_make_a_time(stamp):
    assert ownership.parse(body().replace(T0, stamp)).lease is None
    with pytest.raises(ValueError):
        ownership.render(dataclasses.replace(LEASE, changed=stamp))
    assert not ghapi._SINCE_RE.match(stamp)


def test_a_comment_id_in_another_scripts_digits_is_not_a_number():
    assert lease_mod._is_number("9001") and not lease_mod._is_number("９００１")
    assert not lease_mod._is_number("²")


def test_an_authorized_users_quotation_does_not_become_the_lease(ticket, store):
    """Abuse case 1, by accident: quoting the comment must not move the owner,
    and must not make ownership unreadable for everyone either."""
    made = store.create(REF, LEASE)
    ticket.post(REF, f"it says:\n```\n{body('desk')}```\n", "operator")
    ticket.post(REF, f"I think desk should have it:\n\n{body('desk')}", "operator")
    read = store.read(REF, full=True)
    assert read.found and read.owner == "laptop"
    assert read.comment_id == made.comment_id and read.duplicates == ()
    # ... nor for an instance that has never read the item.
    assert LeaseStore(ticket).read(REF, full=True).owner == "laptop"


def test_the_known_comment_damaged_is_unreadable_and_a_stranger_sees_no_lease(ticket):
    """The exception to "ignored": the comment an instance last read as the
    lease, by id. Damaged, it is the real comment, so nothing is guessed."""
    owner = LeaseStore(ticket)
    made = owner.create(REF, LEASE)
    ticket.edit(REF, made.comment_id, body() + "\nnote to self\n", editor="operator")
    read = owner.read(REF, full=True)
    assert read.unreadable and read.code == lease_mod.MALFORMED
    assert not read.transient
    # By the id alone, in a process that has just started:
    fresh = LeaseStore(ticket)
    assert fresh.read(REF, full=True, known_comment_id=made.comment_id).unreadable
    assert fresh.create(REF, LEASE, known_comment_id=made.comment_id).status == (
        lease_mod.WRITE_ERROR
    )
    assert ticket.count("create_comment") == 1


# -- who may write it: the last editor, not only the author ---------------------------


def test_abuse_case_1_an_edit_by_someone_not_authorized_does_not_change_the_owner(
    ticket, store
):
    """A collaborator with write access edits the-loop's comment. The author is
    still the-loop; the text is not."""
    made = store.create(REF, LEASE)
    ticket.edit(REF, made.comment_id, body("mallory-box"), editor="mallory")
    read = store.read(REF, full=True)
    assert not read.found and read.owner == ""
    # Not "absent" either: nobody re-creates the comment, and nobody acts.
    assert read.unreadable and read.code == lease_mod.EDITED_BY_UNTRUSTED
    assert "mallory" in read.reason
    assert LeaseStore(ticket).read(REF, full=True).unreadable
    assert store.create(REF, LEASE).status == lease_mod.WRITE_ERROR
    assert store.write(REF, LEASE, expect_owner="mallory-box").status == (
        lease_mod.WRITE_ERROR
    )
    assert ticket.count("create_comment") == 1 and ticket.count("edit_comment") == 0


def test_an_edit_by_an_authorized_user_or_by_the_loop_counts(ticket, store):
    made = store.create(REF, LEASE)
    ticket.edit(REF, made.comment_id, body("desk"), editor="operator")
    assert store.read(REF, full=True).owner == "desk"
    ticket.edit(REF, made.comment_id, body("laptop"), editor=BOT)
    assert store.read(REF, full=True).owner == "laptop"


def test_a_defaced_comment_stops_counting_once_a_trusted_account_repairs_it(
    ticket, store
):
    made = store.create(REF, LEASE)
    ticket.edit(REF, made.comment_id, body("mallory-box"), editor="mallory")
    assert store.read(REF, full=True).unreadable
    ticket.edit(REF, made.comment_id, body("laptop"), editor="operator")
    assert store.read(REF, full=True).owner == "laptop"


def github_edit(client, comment_id, text, editor, at):
    """An edit made on GitHub by ``editor``, behind the-loop's back."""
    client.banner_comments[comment_id]["body"] = text
    created = client.comment_times[comment_id][0]
    client.comment_times[comment_id] = (created, at)
    client.comment_editors[comment_id] = (editor, at)


def test_on_github_the_last_editor_is_read_once_per_change_and_then_remembered():
    client = FakeGitHubClient(viewer=BOT)
    store = LeaseStore(GitHubLeaseProvider(CONFIG, client=client))
    made = store.create(REF, LEASE)
    assert store.read(REF, full=True).found
    # A comment nobody edited costs no question about its editor.
    assert client.calls_to.count("comment_last_editor") == 0

    saved = dataclasses.replace(LEASE, state="saved")
    assert store.write(REF, saved, expect_owner="laptop").ok
    first = store.read(REF, full=True)
    assert first.found
    asked = client.calls_to.count("comment_last_editor")
    assert asked == 1
    for _ in range(3):
        again = store.read(
            REF, full=False, known_comment_id=made.comment_id, since=first.cursor
        )
        assert again.found and not again.full
    # ... and a second provider on the same client (the watcher builds one per
    # cycle) asks nothing either.
    other = LeaseStore(GitHubLeaseProvider(CONFIG, client=client))
    assert other.read(REF, full=True).found
    assert client.calls_to.count("comment_last_editor") == asked

    github_edit(client, made.comment_id, body("mallory-box"), "mallory", T0)
    read = store.read(REF, full=True)
    assert read.unreadable and read.code == lease_mod.EDITED_BY_UNTRUSTED
    assert client.calls_to.count("comment_last_editor") == asked + 1


def test_on_github_the_editor_of_the_latest_edit_decides_not_its_time():
    """Changed by the second review (R5): the edit's time is no longer compared
    with the comment's change time. A change time that moves without an edit of
    the body would otherwise leave the item unreadable for good."""
    client = FakeGitHubClient(viewer=BOT)
    provider = GitHubLeaseProvider(CONFIG, client=client)
    store = LeaseStore(provider)
    made = store.create(REF, LEASE)
    # The comment changed at 19:00; the last edit GitHub's other API knows of
    # is an hour older. It is the latest edit all the same, and the-loop's own.
    github_edit(client, made.comment_id, body("mallory-box"), BOT, T0)
    created = client.comment_times[made.comment_id][0]
    client.comment_times[made.comment_id] = (created, "2026-12-07T19:02:11Z")
    assert store.read(REF, full=True).owner == "mallory-box"
    # An editor that cannot be named at all is still "unreadable", and passes.
    client.comment_times[made.comment_id] = (created, "2026-12-07T20:02:11Z")
    row = provider.get_comment(ITEM, made.comment_id)
    assert row is not None
    nameless = dataclasses.replace(row, node_id="")
    with pytest.raises(lease_mod.LeaseProviderError) as unknown:
        provider.last_editor(ITEM, nameless)
    assert unknown.value.code == lease_mod.EDITOR_UNKNOWN and unknown.value.transient


class RenderingJira(FakeJiraClient):
    """What the real client does: Markdown out through the Jira rendering and
    back."""

    def add_comment(self, key, markdown):
        return super().add_comment(key, from_jira(to_jira(markdown, "3")))

    def edit_comment(self, key, comment_id, markdown):
        super().edit_comment(key, comment_id, from_jira(to_jira(markdown, "3")))


def test_on_jira_the_update_author_decides():
    jira = RenderingJira()
    store = LeaseStore(JiraLeaseProvider({**cloud_config(), **CONFIG}, client=jira))
    assert store.create(JIRA_REF, LEASE).ok
    saved = dataclasses.replace(LEASE, state="saved")
    assert store.write(JIRA_REF, saved, expect_owner="laptop").ok
    assert store.read(JIRA_REF, full=True).lease == saved
    [comment] = jira.comment_table["PROJ-7"]
    jira.comment_table["PROJ-7"] = [
        dataclasses.replace(
            comment,
            body_md=comment.body_md.replace("Owner: laptop", "Owner: mallory-box"),
            updated="2026-10-06T01:00:00.000+0000",
            update_author_id="5b10-mallory",
        )
    ]
    read = store.read(JIRA_REF, full=True)
    assert read.unreadable and read.code == lease_mod.EDITED_BY_UNTRUSTED


def test_the_jira_client_reads_who_updated_a_comment():
    from the_loop.jiraapi import JiraClient

    client = JiraClient.__new__(JiraClient)
    client.config = FakeJiraClient().config
    client._markdown = lambda body, markers=True: str(body or "")  # type: ignore[method-assign]
    found = client._comment_of(
        "PROJ-7",
        {
            "id": "7",
            "author": {"accountId": "a"},
            "updateAuthor": {"accountId": "b"},
            "body": "x",
        },
    )
    assert (found.author_id, found.update_author_id) == ("a", "b")


# -- the-loop's own account: unknown is "unreadable", never "that is not ours" --------


def planted(client, text=None, author=BOT, comment_id="9001"):
    """An ownership comment already on the issue, by ``author``."""
    client.banner_comments[comment_id] = {
        "author": author,
        "body": text or body(),
        "number": "15",
    }
    client.comment_times[comment_id] = (T0, T0)
    return comment_id


def test_an_own_login_that_cannot_be_read_makes_the_lease_unreadable_not_absent(
    caplog,
):
    """The fail-open: the-loop's own comment dropped as "not by a trusted
    author", the item read as having no owner, and a second comment posted."""
    client = FakeGitHubClient(viewer=BOT)
    planted(client)
    client.fail_on["viewer_login"] = http_error(503, "Service Unavailable")
    store = LeaseStore(GitHubLeaseProvider(CONFIG, client=client))
    with caplog.at_level(logging.DEBUG, logger="the-loop.lease"):
        for _ in range(4):
            read = store.read(REF, full=True)
            assert read.unreadable and not read.absent
            assert read.code == lease_mod.OWN_ACCOUNT_UNKNOWN and read.transient
        made = store.create(REF, dataclasses.replace(LEASE, owner="laptop-b"))
    assert made.status == lease_mod.WRITE_ERROR
    assert client.calls_to.count("create_comment") == 0
    # Said once at warning level, not once per event.
    warnings = [
        r
        for r in caplog.records
        if r.levelno == logging.WARNING and "token belongs to" in r.getMessage()
    ]
    assert len(warnings) == 1

    del client.fail_on["viewer_login"]
    assert store.read(REF, full=True).owner == "laptop"


def test_no_comment_is_posted_while_the_own_login_cannot_be_read():
    """A token that can never answer must not post a comment it could not
    recognise as its own afterwards — one per check, for ever."""
    client = FakeGitHubClient(viewer=BOT)
    client.fail_on["viewer_login"] = http_error(403, "Resource not accessible")
    store = LeaseStore(GitHubLeaseProvider(CONFIG, client=client))
    assert store.read(REF, full=True).absent  # nothing marked: nothing to ask
    for _ in range(3):
        assert store.create(REF, LEASE).status == lease_mod.WRITE_ERROR
    assert client.calls_to.count("create_comment") == 0


def test_the_own_login_is_looked_up_once_per_client_and_not_for_an_authorized_author():
    client = FakeGitHubClient(viewer=BOT)
    planted(client)
    for _ in range(3):  # a new provider each time, as the watcher builds one
        store = LeaseStore(GitHubLeaseProvider(CONFIG, client=client))
        assert store.read(REF, full=True).found
    assert client.calls_to.count("viewer_login") == 1

    # The usual deployment posts as the operator, who is on the allow-list:
    # nothing is looked up at all (as for a handoff record).
    operator = FakeGitHubClient(viewer="operator")
    planted(operator, author="operator")
    operator.fail_on["viewer_login"] = http_error(503)
    assert (
        LeaseStore(GitHubLeaseProvider(CONFIG, client=operator))
        .read(REF, full=True)
        .found
    )
    assert operator.calls_to.count("viewer_login") == 0


def test_on_jira_an_own_account_that_cannot_be_read_is_unreadable_too():
    jira = RenderingJira()
    store = LeaseStore(JiraLeaseProvider({**cloud_config(), **CONFIG}, client=jira))
    assert store.create(JIRA_REF, LEASE).ok
    jira.fail_on["myself"] = JiraApiError("Service Unavailable", status=503)
    jira.__dict__.pop("_lease_memory", None)  # a process that has just started
    read = store.read(JIRA_REF, full=True)
    assert read.unreadable and read.code == lease_mod.OWN_ACCOUNT_UNKNOWN


def test_a_provider_that_cannot_say_who_is_trusted_fails_closed(ticket, store):
    """The reviewer's probe: a trust test that answers "no" while it cannot know."""
    store.create(REF, LEASE)

    def cannot_tell(ref, author):
        raise lease_mod.LeaseProviderError(code=lease_mod.OWN_ACCOUNT_UNKNOWN)

    ticket.is_trusted_author = cannot_tell
    assert store.read(REF, full=True).unreadable
    assert store.create(REF, dataclasses.replace(LEASE, owner="b")).status == (
        lease_mod.WRITE_ERROR
    )
    assert ticket.count("create_comment") == 1


def test_a_failure_carries_a_code_and_its_words_come_from_the_catalogue():
    error = lease_mod.LeaseProviderError(
        code=lease_mod.WRONG_PROVIDER, ref=JIRA_REF, provider="github"
    )
    assert error.code == lease_mod.WRONG_PROVIDER and not error.transient
    assert str(error) == strings.t(
        "core.lease.error.wrong-provider", ref=JIRA_REF, provider="github"
    )
    provider = GitHubLeaseProvider(CONFIG, client=FakeGitHubClient())
    with pytest.raises(lease_mod.LeaseProviderError) as raised:
        provider.list_comments(WorkItemRef.parse(JIRA_REF))
    assert raised.value.code == lease_mod.WRONG_PROVIDER
    read = LeaseStore(provider).read(JIRA_REF, full=True)
    assert read.code == lease_mod.WRONG_PROVIDER and not read.transient

    timeout = ownership_local.ItemLockTimeout(REF, 2.5, "/state/local/x.lock")
    assert timeout.reason == "item-lock-timeout"
    assert str(timeout) == strings.t(
        "ownership.lock.timeout", ref=REF, seconds="2.5", path="/state/local/x.lock"
    )


# -- the local record: two writers of one file ----------------------------------------


def session(ref=REF, cwd="/work"):
    item = WorkItemRef.parse(ref)
    return Session(
        work_item=item,
        harness="claude",
        harness_session_id="5f0c9a8e-0d6c-4b8e-9a51-6d1c3c1e2f10",
        cwd=str(cwd),
        tmux_target=f"loop-{item.slug}",
    )


def test_a_session_write_and_a_standing_write_at_once_lose_neither(tmp_path):
    """The registry rewrites the whole file from a Session, carrying the
    ownership section as it read it. A standing written between that read and
    the rename was lost; the read and the rename are now one step."""
    registry = SessionRegistry(tmp_path / "local")
    registry.register(session())
    ownership_local.mark_owner(registry, REF, owner="alpha")

    reached, release = threading.Event(), threading.Event()
    real = registry._write_json
    first = []

    def held_write(target, payload):
        if not first:
            first.append(1)
            reached.set()  # the session writer has read the old section ...
            assert release.wait(5)  # ... and is about to replace the file
        real(target, payload)

    registry._write_json = held_write  # type: ignore[method-assign]
    pausing = threading.Thread(target=lambda: registry.pause(REF))
    pausing.start()
    assert reached.wait(5)
    other = SessionRegistry(tmp_path / "local")  # another caller's registry
    saving = threading.Thread(
        target=lambda: ownership_local.mark_saved(other, REF, owner="alpha")
    )
    saving.start()
    saving.join(0.3)  # the old code finishes here, and is then overwritten
    release.set()
    pausing.join(5)
    saving.join(5)
    assert not pausing.is_alive() and not saving.is_alive()

    assert ownership_local.standing(registry, REF) == ownership_local.SAVED
    found = registry.find_by_work_item(REF)
    assert found is not None and found.is_paused


def test_a_check_note_does_not_undo_a_session_transition_written_meanwhile(tmp_path):
    registry = SessionRegistry(tmp_path / "local")
    registry.register(session())
    ownership_local.mark_owner(registry, REF, owner="alpha")

    reached, release = threading.Event(), threading.Event()
    real = registry._write_json

    def held_write(target, payload):
        reached.set()
        assert release.wait(5)
        real(target, payload)

    registry._write_json = held_write  # type: ignore[method-assign]
    noting = threading.Thread(
        target=lambda: ownership_local.record_check(registry, REF, owner="alpha")
    )
    noting.start()
    assert reached.wait(5)
    other = SessionRegistry(tmp_path / "local")
    pausing = threading.Thread(target=lambda: other.pause(REF))
    pausing.start()
    pausing.join(0.3)
    release.set()
    noting.join(5)
    pausing.join(5)

    found = registry.find_by_work_item(REF)
    assert found is not None and found.is_paused
    assert ownership_local.standing(registry, REF) == ownership_local.OWNER


def test_the_registry_write_lock_is_a_leaf_and_leaves_no_file(tmp_path):
    registry = SessionRegistry(tmp_path / "local")
    registry.write_section(REF, "ownership", None)
    assert not (tmp_path / "local").exists()  # nothing to remove: nothing made
    registry.register(session())
    # Inside the item's own lock, and outside it: neither order waits.
    with ownership_local.item_lock(registry, REF, timeout=1):
        ownership_local.mark_owner(registry, REF, owner="alpha")
        registry.pause(REF)
    registry.resume(REF)
    names = sorted(p.name for p in (tmp_path / "local").iterdir())
    assert names == [f"{ITEM.slug}.json", f"{ITEM.slug}.lock"]


# -- the check ---------------------------------------------------------------------------


class Flaky(FakeLeaseProvider):
    """Fails its next ``failures`` reads, then answers."""

    failures = 0
    error: BaseException = RuntimeError("502 Bad Gateway")

    def _enter(self, method, **kwargs):
        super()._enter(method, **kwargs)
        if method in ("list_comments", "get_comment") and self.failures > 0:
            self.failures -= 1
            raise self.error


def owning_guard(tmp_path, ticket, **kwargs):
    """A guard for an instance that holds a session of REF and owns it."""
    registry = SessionRegistry(tmp_path / "alpha" / "local")
    registry.register(session(cwd=tmp_path / "wt"))
    sleeps: list = []
    guard = OwnershipGuard(
        registry,
        instance="alpha",
        stores=LeaseStore(ticket),
        branch_of=lambda path: "main",
        retry_pauses=(1.0, 3.0),
        sleep=sleeps.append,
        **kwargs,
    )
    assert guard.check(REF).act
    return guard, sleeps


def test_a_worker_tries_a_failed_read_again_before_it_answers_unreadable(
    tmp_path, caplog
):
    ticket = Flaky(viewer=BOT)
    guard, sleeps = owning_guard(tmp_path, ticket)

    ticket.failures = 1
    with guard.acting(REF, retry=True) as decision:
        assert decision.act and decision.locked
    assert sleeps == [1.0]

    del sleeps[:]
    ticket.failures = 99
    with caplog.at_level(logging.WARNING, logger="the-loop.ownership-guard"):
        with guard.acting(REF, retry=True) as decision:
            assert decision.outcome == ownership_guard.UNREADABLE
    assert sleeps == [1.0, 3.0] and sum(sleeps) <= ownership_guard.RETRY_BUDGET
    assert len([r for r in caplog.records if "after 3 tries" in r.getMessage()]) == 1

    # A caller that did not ask is answered at once, as the intake must be.
    del sleeps[:]
    with guard.acting(REF) as decision:
        assert decision.outcome == ownership_guard.UNREADABLE
    assert sleeps == []


def test_a_damaged_comment_is_not_read_again(tmp_path):
    ticket = Flaky(viewer=BOT)
    guard, sleeps = owning_guard(tmp_path, ticket)
    (comment,) = ticket.comments(REF)
    ticket.edit(REF, comment.id, comment.body + "\nscribble\n", editor="operator")
    reads = ticket.reads
    with guard.acting(REF, retry=True) as decision:
        assert decision.outcome == ownership_guard.UNREADABLE
    assert sleeps == [] and ticket.reads - reads <= 3


def test_an_event_is_delivered_when_the_ticket_fails_once(tmp_path, events):
    """
    Feature: The guard fails closed
    Scenario: one failed read of the ticket does not cost a person's comment
      Given instance alpha works an item
      And the ticket system fails the next read and answers the one after
      When an event for the item reaches alpha
      Then alpha reads again and delivers the event

    Requirement: docs/specs/issue-566/requirements.md#R7.8
    """
    ticket = Flaky(viewer=BOT)
    alpha = scenario.make_dispatcher(tmp_path, ticket)
    scenario.register(alpha, tmp_path / "wt")
    try:
        scenario.deliver(alpha, "c-1")
        ticket.failures = 1
        scenario.deliver(alpha, "c-2")
        assert [ref for ref, _ in scenario.tmux_of(alpha).delivers] == [REF, REF]
        assert scenario.dropped(events, "ownership-unreadable") == []
    finally:
        alpha.stop(timeout=5)


def hold_lock(registry, ref=REF):
    """Another thread holding the item's lock, as `checkpoint save` does."""
    taken, release = threading.Event(), threading.Event()

    def hold():
        with ownership_local.item_lock(registry, ref, timeout=5):
            taken.set()
            release.wait(10)

    thread = threading.Thread(target=hold, daemon=True)
    thread.start()
    assert taken.wait(5)

    def done():
        release.set()
        thread.join(5)

    return done


def test_a_busy_lock_refuses_an_act_and_only_a_decision_goes_on_without_it(tmp_path):
    ticket = FakeLeaseProvider(viewer=BOT)
    guard, _ = owning_guard(tmp_path, ticket, lock_timeout=0.05)
    done = hold_lock(guard.registry)
    try:
        reads = ticket.reads
        with guard.acting(REF) as decision:
            assert not decision.act and decision.busy and not decision.locked
            assert decision.outcome == ownership_guard.UNREADABLE
        assert ticket.reads == reads  # never confirmed, so nothing is done
        assert guard.check(REF).busy
        with guard.acting(REF, wait=0, decide_only=True) as decision:
            assert decision.act and not decision.locked
            # ... and what that caller then does under the guard needs the lock.
            with guard.acting(REF) as nested:
                assert not nested.act and nested.busy
    finally:
        done()
    with guard.acting(REF) as decision:
        assert decision.act and decision.locked


@pytest.mark.parametrize("standing", ["saved", "stood-down"])
def test_a_saved_or_stood_down_item_is_answered_without_waiting_for_the_lock(
    tmp_path, standing
):
    ticket = FakeLeaseProvider(viewer=BOT)
    guard, _ = owning_guard(tmp_path, ticket, lock_timeout=30.0)
    if standing == "saved":
        ownership_local.mark_saved(guard.registry, REF, owner="alpha")
    else:
        ownership_local.mark_stood_down(guard.registry, REF, owner="beta")
    done = hold_lock(guard.registry)
    try:
        reads, started = ticket.reads, time.monotonic()
        with guard.acting(REF) as decision:
            assert not decision.act
            assert decision.reason == (
                "item-saved" if standing == "saved" else "not-owner"
            )
        assert time.monotonic() - started < 2 and ticket.reads == reads
    finally:
        done()


def test_the_watcher_skips_an_item_whose_lock_is_held(tmp_path, monkeypatch):
    """The watcher has one thread; `checkpoint save` holds a lock for its whole
    run. The item is skipped for the cycle, not waited for and not typed into."""
    from watchdog_world import World

    world = World(tmp_path, monkeypatch)
    world.register(REF, "loop-github-octo-repo-15")
    world.started(-1, ref=REF)
    world.ended(0, ref=REF)
    config = {"routing": {"registryDir": str(world.registry.root)}}
    seen = {}

    def run_cycle(**kwargs):
        seen.update(kwargs)

    monkeypatch.setattr(watchdog, "run_cycle", run_cycle)
    REAL_CYCLE(config)
    admit = seen["admit"]

    done = hold_lock(world.registry)
    try:
        started = time.monotonic()
        with admit(ITEM) as decision:
            assert not decision.act and decision.busy
        assert time.monotonic() - started < 2
    finally:
        done()
    with admit(ITEM) as decision:
        assert decision.act


def test_a_refusal_for_an_item_held_nowhere_here_is_remembered_for_a_while(
    tmp_path, monkeypatch
):
    ticket = FakeLeaseProvider(viewer=BOT)
    ticket.post(REF, body("beta"), BOT)
    registry = SessionRegistry(tmp_path / "alpha" / "local")
    guard = OwnershipGuard(registry, instance="alpha", stores=LeaseStore(ticket))

    first = guard.check(REF)
    assert first.outcome == ownership_guard.OWNED_ELSEWHERE and first.owner == "beta"
    reads = ticket.reads
    assert reads == 1
    for _ in range(5):
        again = guard.check(REF)
        assert again.outcome == ownership_guard.OWNED_ELSEWHERE
        assert again.owner == "beta"
    assert ticket.reads == reads
    assert not ownership_local.load(registry, REF).known  # still nothing kept

    # A full check always reads, and so does a check after the time is up.
    assert guard.check(REF, full=True).outcome == ownership_guard.OWNED_ELSEWHERE
    assert ticket.reads == reads + 1
    clock = time.monotonic()
    monkeypatch.setattr(
        ownership_guard.time,
        "monotonic",
        lambda: clock + ownership_guard.REFUSAL_SECONDS + 1,
    )
    guard.check(REF)
    assert ticket.reads == reads + 2


def test_a_remembered_refusal_ends_when_the_item_is_resumed_here(tmp_path):
    ticket = FakeLeaseProvider(viewer=BOT)
    (comment,) = [ticket.post(REF, body("beta"), BOT)]
    registry = SessionRegistry(tmp_path / "alpha" / "local")
    guard = OwnershipGuard(registry, instance="alpha", stores=LeaseStore(ticket))
    assert not guard.check(REF).act
    # `checkpoint resume` in another process: the comment, then the record.
    ticket.edit(REF, comment.id, body("alpha"), editor=BOT)
    ownership_local.mark_owner(registry, REF, owner="alpha", comment_id=comment.id)
    assert guard.check(REF).act


# -- the intake: no provider call for an ordinary event ----------------------------------


class Slow(FakeLeaseProvider):
    """Every read takes ``delay`` seconds, on whichever thread makes it."""

    delay = 0.0

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.threads: list = []

    def _enter(self, method, **kwargs):
        self.threads.append((method, threading.current_thread().name))
        if method in ("list_comments", "get_comment") and self.delay:
            time.sleep(self.delay)
        super()._enter(method, **kwargs)


def test_the_intake_reads_no_ticket_for_an_ordinary_event(tmp_path, events):
    """
    Feature: The check before each event is cheap
    Scenario: the thread that answers the webhook makes no provider call
      Given instance alpha works an item whose ticket system is slow
      When an ordinary event for the item reaches alpha
      Then `handle` returns without a provider call on its own thread
      And the item's worker reads the ticket, twice, and delivers the event

    Requirement: docs/specs/issue-566/testing-plan.md (T7), requirements.md#R7.3
    """
    ticket = Slow(viewer=BOT)
    alpha = scenario.make_dispatcher(tmp_path, ticket)
    scenario.register(alpha, tmp_path / "wt")
    try:
        scenario.deliver(alpha, "c-1")
        ticket.delay = 0.3
        del ticket.threads[:]
        me = threading.current_thread().name
        started = time.monotonic()
        alpha.handle(scenario.comment_event("c-2"))
        took = time.monotonic() - started
        assert took < 0.25, "the intake waited for the ticket system"
        assert scenario.wait_until(lambda: "c-2" in scenario._recent(alpha))
        with ownership_local.item_lock(alpha.registry, REF, timeout=5):
            pass
        assert [name for name, thread in ticket.threads if thread == me] == []
        assert [name for name, _ in ticket.threads] == ["get_comment", "list_comments"]
    finally:
        alpha.stop(timeout=5)


def command_event(delivery, text, ref=REF):
    routed = scenario.comment_event(delivery, ref, body=text)
    routed.payload["comment"]["user"]["login"] = "operator"
    routed.payload["sender"]["login"] = "operator"
    return routed


def test_a_command_is_checked_at_intake_within_a_deadline_and_fails_closed(
    tmp_path, events, monkeypatch
):
    """
    Feature: The guard fails closed
    Scenario: a control command whose ownership cannot be read in time does nothing
      Given instance alpha works an item another instance has taken over
      When a control command for the item reaches alpha
      Then alpha reads the ticket at intake and executes nothing
      Given the ticket system does not answer within the intake's deadline
      When a control command for an item alpha owns reaches alpha
      Then `handle` returns at the deadline and has executed nothing
      And the event is not dropped: its check is finished on another thread

    Requirement: docs/specs/issue-566/requirements.md#R7.3 R7.8
    """
    from the_loop.webhook import dispatcher as dispatcher_mod

    ticket = Slow(viewer=BOT)
    alpha = scenario.make_dispatcher(tmp_path, ticket)
    scenario.register(alpha, tmp_path / "wt")
    scenario.register(alpha, tmp_path / "wt2", OTHER)
    try:
        scenario.deliver(alpha, "c-1")
        scenario.deliver(alpha, "c-2", OTHER)
        scenario.take_over(ticket, "beta")
        reactions = list(scenario.reactions_of(alpha))

        alpha.handle(command_event("c-3", "the-loop pause"))
        assert alpha.delivery_outcome("c-3") == "not-owner"
        assert ownership_local.standing(alpha.registry, REF) in (
            ownership_local.STOOD_DOWN,
            ownership_local.OWNER,  # the lock was busy: the worker stands down
        )
        assert scenario.reactions_of(alpha) == reactions
        assert scenario.named(events, "control.command") == []

        monkeypatch.setattr(dispatcher_mod, "OWNERSHIP_INTAKE_SECONDS", 0.2)
        ticket.delay = 1.0
        started = time.monotonic()
        alpha.handle(command_event("c-4", "the-loop pause", OTHER))
        took = time.monotonic() - started
        assert took < 0.9, "the intake waited past its deadline"
        # Nothing is done on an unconfirmed item ...
        assert not scenario.session_of(alpha.registry, OTHER).is_paused
        assert scenario.named(events, "control.command") == []
        assert scenario.reactions_of(alpha) == reactions
        # ... and the event is not lost either (the second review, R3): a
        # timeout is not an answer, so nothing is settled at the deadline.
        assert not alpha.delivery_outcome("c-4")
        (deferred,) = scenario.named(events, "dispatch.intake_deferred")
        assert deferred["delivery_id"] == "c-4" and deferred["work_item"] == OTHER
        assert scenario.wait_until(lambda: bool(alpha.delivery_outcome("c-4")))
        assert alpha.delivery_outcome("c-4") != "ownership-unreadable"
        assert scenario.dropped(events, "ownership-unreadable") == []
    finally:
        ticket.delay = 0.0
        alpha.stop(timeout=5)


# -- the operator's verbs: the ticket is asked -------------------------------------------


@pytest.fixture
def config(tmp_path, monkeypatch):
    env_file = tmp_path / "the-loop.env"
    env_file.write_text("HTTPS_PROXY=http://proxy\n", encoding="utf-8")
    monkeypatch.setattr(
        core_sessions.cli_config,
        "default_cli_config_path",
        lambda: tmp_path / "cli-config.yaml",
    )
    return {
        "state": {"root": str(tmp_path / ".the-loop")},
        "instance": {"name": "laptop"},
        "env": {"file": str(env_file), "sessionPassthrough": ["HTTPS_PROXY"]},
    }


@pytest.fixture
def registry(config):
    return SessionRegistry(layout_from_config(config).local_dir)


class Runner:
    """A tmux double: every pane is live and comes back on the declared values."""

    def __init__(self):
        self.respawned = []
        self.delivered = []

    def live_pane_pids(self, target):
        return [1]

    def live_pane_pids_by_session(self):
        return {}

    def respawn_in(self, target, adapter, prompt, cwd, session_id, work_item=""):
        self.respawned.append(target)
        return TmuxResult(ok=True, exit_code=0)

    def survived(self, target, delay):
        return True

    def deliver(self, session, prompt, timeout=None):
        self.delivered.append(session.work_item.ref)
        return TmuxResult(ok=True)


@pytest.fixture
def runner(monkeypatch):
    double = Runner()
    monkeypatch.setattr(core_sessions, "TmuxRunner", lambda *a, **k: double)
    monkeypatch.setattr(
        core_sessions.envstate,
        "environ_matches_declared",
        lambda declared, pid: ("fresh", []),
    )
    return double


@pytest.fixture
def taken(registry, lease_tickets):
    """An item this instance's record calls its own, and that the ticket says
    another instance took while no event came by. Returns the ticket."""
    ticket = lease_tickets["github"] = FakeLeaseProvider(viewer=BOT)
    registry.register(session())
    comment = ticket.post(REF, body("laptop"), BOT)
    ownership_local.mark_owner(registry, REF, owner="laptop", comment_id=comment.id)
    ticket.edit(REF, comment.id, body("desk"), editor=BOT)
    return ticket


def assert_stood_down(registry, ticket, writes=0):
    record = ownership_local.load(registry, REF)
    assert (record.standing, record.owner) == (ownership_local.STOOD_DOWN, "desk")
    found = registry.find_by_work_item(REF)
    assert found is not None and found.is_paused
    assert ticket.writes == writes  # a stood-down instance writes nothing


def test_reply_asks_the_ticket_and_types_nothing_into_an_item_taken_elsewhere(
    config, registry, runner, taken
):
    with pytest.raises(core_sessions.OwnershipRefusal) as refusal:
        core_sessions.reply_session(REF, "Use OAuth.", comment=False, config=config)
    assert "desk" in str(refusal.value)
    assert f"the-loop checkpoint resume {REF}" in str(refusal.value)
    assert refusal.value.standing == ownership_local.STOOD_DOWN
    assert runner.delivered == []
    assert_stood_down(registry, taken)


def test_restart_asks_the_ticket_and_leaves_the_pane_of_an_item_taken_elsewhere(
    config, registry, runner, taken, lease_tickets
):
    registry.register(session(OTHER))
    result = core_sessions.restart_sessions(config=config, all_sessions=True)
    rows = {row["ref"]: row for row in result["sessions"]}
    assert rows[REF]["outcome"] == "skipped" and "desk" in rows[REF]["detail"]
    assert rows[OTHER]["outcome"] == "restarted"
    assert runner.respawned == [f"loop-{WorkItemRef.parse(OTHER).slug}"]
    assert_stood_down(registry, taken)


def test_a_named_restart_of_an_item_taken_elsewhere_is_refused(
    config, registry, runner, taken
):
    result = core_sessions.restart_sessions(config=config, refs=[REF])
    (row,) = result["sessions"]
    assert row["outcome"] == "refused" and result["exitCode"] == 1
    assert runner.respawned == []


@pytest.mark.parametrize("verb", ["resume", "start"])
def test_resume_and_start_ask_the_ticket_first(
    config, registry, taken, verb, monkeypatch, events
):
    registry.pause(REF)

    def fail(*args, **kwargs):
        raise AssertionError("a refused verb built a dispatcher")

    monkeypatch.setattr(core_sessions, "_dispatcher_for", fail)
    with pytest.raises(core_sessions.OwnershipRefusal):
        core_sessions.control_session(REF, verb, comment=False, config=config)
    assert_stood_down(registry, taken)
    (rejected,) = scenario.named(events, "control.rejected")
    assert rejected["reason"] == ownership_local.STOOD_DOWN


def test_a_verb_whose_ownership_cannot_be_confirmed_refuses_and_says_so(
    config, registry, runner, taken
):
    taken.fail = RuntimeError("503 from the ticket system")
    with pytest.raises(core_sessions.OwnershipRefusal) as refusal:
        core_sessions.reply_session(REF, "Use OAuth.", comment=False, config=config)
    assert refusal.value.standing == core_sessions.UNCONFIRMED
    assert str(refusal.value) == strings.t(
        "core.sessions.ownership.unconfirmed",
        ref=REF,
        reason=strings.t(
            "core.lease.read-failed", ref=REF, error="503 from the ticket system"
        ),
    )
    assert runner.delivered == []
    # Not a stand-down: the next try reads again.
    assert ownership_local.standing(registry, REF) == ownership_local.OWNER
    result = core_sessions.restart_sessions(config=config, refs=[REF])
    assert result["sessions"][0]["outcome"] == "refused" and runner.respawned == []


def test_a_verb_refuses_while_another_operation_holds_the_item(
    config, registry, runner, taken, monkeypatch
):
    monkeypatch.setattr(core_sessions, "VERB_LOCK_WAIT_SECONDS", 0.05)
    done = hold_lock(registry)
    try:
        reads = taken.reads
        with pytest.raises(core_sessions.OwnershipRefusal) as refusal:
            core_sessions.reply_session(REF, "Use OAuth.", comment=False, config=config)
        assert refusal.value.standing == core_sessions.BUSY
        assert runner.delivered == [] and taken.reads == reads
    finally:
        done()


def test_a_verb_on_an_item_this_instance_owns_costs_two_reads_and_runs(
    config, registry, runner, lease_tickets
):
    ticket = lease_tickets["github"] = FakeLeaseProvider(viewer=BOT)
    registry.register(session())
    comment = ticket.post(REF, body("laptop"), BOT)
    ownership_local.mark_owner(registry, REF, owner="laptop", comment_id=comment.id)
    first = core_sessions.reply_session(REF, "one", comment=False, config=config)
    calls = len(ticket.calls)
    second = core_sessions.reply_session(REF, "two", comment=False, config=config)
    assert first["delivered"] and second["delivered"]
    assert runner.delivered == [REF, REF]
    assert [name for name, _ in ticket.calls[calls:]] in (
        ["get_comment", "list_comments"],
        ["list_comments"],  # a new process has no cursor yet: one full listing
    )
    assert ticket.writes == 0
