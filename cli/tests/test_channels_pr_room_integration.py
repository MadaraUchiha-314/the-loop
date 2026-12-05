"""A pull request's events are posted in its work item's declared room (issue-562).

The real poller, the real webhook router, the real bus and the real
:class:`SlackBotChannel` against the fake Slack client. The work item is in one
repository and declares a room; the pull request is in another repository and is
linked to the work item as `the-loop pr create` links it: the session registry
names the work item, and the work item's own checked-in state lists the pull
request as a delivery. The checkout is a real ``git init`` with the work item's
``origin``, because the graph coupling refuses a foreign checkout.

Requirement: docs/specs/issue-562/bugfix.md
"""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import _state_with_stores
from test_channels import FakeSlackClient
from test_channels_declared_integration import Sink, socket
from test_channels_declared_integration import _message as _room_message
from test_collaborator_scope_integration import _checkout
from test_poller import LABEL, FakeProvider, RecordingDispatcher, _comment, make_poller
from the_loop.authz import mark_self_authored
from the_loop.channels import inbound, sessionnotes
from the_loop.channels.base import Event
from the_loop.channels.publishers import comment_publisher
from the_loop.channels.slack import (
    DEFAULT_BOT_TOKEN_ENV,
    SlackBotChannel,
    SlackChannelConfig,
)
from the_loop.poller import PollState, WorkItem
from the_loop.sessions import Session, SessionRegistry, WorkItemRef
from the_loop.webhook.router import Router
from the_loop.workchannels import CollaborationChannelStore
from the_loop.workitem import WorkItemStore

OPERATOR = "octocat"
W = "github:octo/hub#764"
PR = "github:octo/service#281"
PR_URL = "https://github.com/octo/service/pull/281"
CENTRAL = "D123"
ROOM = "C0ROOM764"


@pytest.fixture
def slack(monkeypatch):
    client = FakeSlackClient()
    monkeypatch.setenv(DEFAULT_BOT_TOKEN_ENV, "xoxb-test")
    monkeypatch.setattr("the_loop.channels.slack.build_client", lambda token: client)
    return client


def cli_config(tmp_path, **slack_section):
    section = {
        "enabled": True,
        "channel": CENTRAL,
        "subscribe": ["comment.agent", "comment.human"],
        **slack_section,
    }
    return {
        "state": {"root": str(tmp_path / "state")},
        "routing": {
            "authorizedUsers": [
                {"github": OPERATOR, "slack": "UHUMAN", "name": "Octo"}
            ],
            # the start gate has its own tests; here every work item is started
            "control": {"requireStartCommand": False},
        },
        "channels": {"ledger": "github", "slack": section},
    }


def root_of(config) -> Path:
    return Path(config["state"]["root"])


def registry_of(config) -> SessionRegistry:
    return SessionRegistry(root_of(config) / "local")


def declare(config, work_item=W, target=ROOM):
    CollaborationChannelStore(root_of(config) / "portable").add(
        work_item, f"slack@{target}", actor=OPERATOR, source="cli"
    )


def running(config, work_item=W, session_id="sess-w"):
    """A live session for ``work_item``, in a checkout of its own repository."""
    item = WorkItemRef.parse(work_item)
    cwd = _checkout(
        root_of(config).parent / f"checkout-{item.repo}-{item.number}",
        f"issue-{item.number}",
        f"{item.owner}/{item.repo}",
    )
    registry = registry_of(config)
    registry.register(Session(item, "claude", session_id, str(cwd)))
    return registry


def link(config, pull_request=PR, work_item=W):
    """What `the-loop sessions link-pr` does: the registry binding, and the row
    in the work item's checked-in state that proves the delivery."""
    owner, pull = WorkItemRef.parse(work_item), WorkItemRef.parse(pull_request)
    registry = registry_of(config)
    registry.link_pull_request(owner, pull)
    record = registry.find_by_work_item(owner)
    assert record is not None, f"{work_item} has no session"
    _, _, graph = inbound._graph_reader(config)
    graph.on_pr_linked(owner, pull, record.cwd)


def claim(config, pull_request, work_item=W):
    """What a routed event writes for a pull request whose branch or body names
    the work item: the registry binding alone, and no row in the state."""
    registry_of(config).link_pull_request(
        WorkItemRef.parse(work_item), WorkItemRef.parse(pull_request)
    )


def state_of(config):
    return _state_with_stores(root_of(config) / "channels" / "slack.json")


def channels_posted(slack):
    return [post["channel"] for post in slack.posted]


def texts_in(slack, channel):
    return [post["text"] for post in slack.posted if post["channel"] == channel]


# -- the two ingresses ----------------------------------------------------------


def pull_request_item(ref=PR) -> WorkItem:
    parsed = WorkItemRef.parse(ref)
    return WorkItem(
        "github",
        parsed.owner,
        parsed.repo,
        parsed.number,
        "pull-request",
        author=OPERATOR,
        labels=[LABEL],
    )


def poll(config, comments, ref=PR, linked=None):
    """Run the real poller over one pull request: a baseline cycle, then
    ``comments`` appear and a second cycle sees them."""
    number = WorkItemRef.parse(ref).number
    provider = FakeProvider(
        items=[pull_request_item(ref)],
        comments={number: [_comment("IC_0")]},
        linked=linked or {},
    )
    registry = registry_of(config)
    poller = make_poller(
        provider,
        registry,
        RecordingDispatcher(registry=registry),
        PollState(WorkItemStore(root_of(config) / "portable")),
        authorized=(OPERATOR,),
        publisher=comment_publisher(lambda: config),
    )
    poller.poll_once()
    provider._comments[number] = [_comment("IC_0"), *comments]
    poller.poll_once()


def webhook(config, body, *, ref=PR, branch=""):
    """Route one conversation comment on the pull request through the real router."""
    parsed = WorkItemRef.parse(ref)
    url = f"https://github.com/{parsed.owner}/{parsed.repo}/pull/{parsed.number}"
    issue = {
        "number": parsed.number,
        "html_url": url,
        "pull_request": {"html_url": url},
    }
    if branch:
        issue["head"] = {"ref": branch}
    payload = {
        "action": "created",
        "repository": {"full_name": f"{parsed.owner}/{parsed.repo}"},
        "issue": issue,
        "comment": {
            "body": body,
            "user": {"login": OPERATOR},
            "html_url": f"{url}#issuecomment-1",
        },
    }
    router = Router(
        events=[],
        authorized_users=[OPERATOR],
        publisher=comment_publisher(lambda: config),
    )
    router.route("issue_comment", payload, "delivery-1")


HUMAN = "please rename the retry flag"
AGENT = "## Review notes\n\nThe retry flag is renamed."


def _through(ingress, config, kind):
    body = HUMAN if kind == "human" else mark_self_authored(AGENT)
    if ingress == "poller":
        poll(config, [_comment("IC_1", body=body)])
    else:
        webhook(config, body)


@pytest.mark.parametrize("ingress", ["poller", "webhook"])
@pytest.mark.parametrize("kind", ["human", "agent"])
def test_a_comment_on_a_bound_pull_request_is_posted_in_the_work_items_room(
    tmp_path, slack, ingress, kind
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A human comment on a bound pull request is posted in the work item's room (poller)
      Scenario: An agent comment on a bound pull request is posted in the work item's room (poller)
      Scenario: A human comment on a bound pull request is posted in the work item's room (webhook)
      Scenario: An agent comment on a bound pull request is posted in the work item's room (webhook)
        Given work item octo/hub#764 is running and declared the room C0ROOM764
        And the-loop linked octo/service#281, a pull request in another repository
        When a comment on octo/service#281 reaches the ingress
        Then it is posted in C0ROOM764
        And nothing is posted in the central channel

    Requirement: docs/specs/issue-562/bugfix.md R1.1, R1.2, R1.3, R1.4, R1.7
    """
    config = cli_config(tmp_path)
    running(config)
    link(config)
    declare(config)

    _through(ingress, config, kind)

    assert slack.posted, "the comment reached no channel"
    assert set(channels_posted(slack)) == {ROOM}
    words = "rename the retry flag" if kind == "human" else "retry flag is renamed"
    assert any(words in text for text in texts_in(slack, ROOM))


@pytest.mark.parametrize("ingress", ["poller", "webhook"])
def test_without_a_declared_room_a_pull_requests_comment_goes_to_the_central_channel(
    tmp_path, slack, ingress
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: Without a declared room a pull request's comment goes to the central channel
        Given work item octo/hub#764 is running and declared no room
        And the-loop linked octo/service#281
        When a human comment on octo/service#281 reaches the ingress
        Then it is posted in the central channel, in a thread for the pull request

    Requirement: docs/specs/issue-562/bugfix.md R2.1
    """
    config = cli_config(tmp_path)
    running(config)
    link(config)

    _through(ingress, config, "human")

    assert channels_posted(slack) == [CENTRAL, CENTRAL]  # the root, then the reply
    assert slack.posted[1]["thread_ts"] == "1700.000001"
    bound = state_of(config).conversation(PR)
    assert bound is not None and bound["channel"] == CENTRAL
    assert state_of(config).conversation(W) is None


# -- helpers for the remaining scenarios ----------------------------------------

V = "github:octo/hub#900"
ROOM_V = "C0ROOM900"
PR_CLAIMING = "github:octo/hub#766"


def _message(text, **kwargs):
    return _room_message(text, channel=ROOM, **kwargs)


def bot_for(config, slack):
    return SlackBotChannel(
        SlackChannelConfig.from_mapping(config),
        root_of(config) / "channels" / "slack.json",
        client_factory=lambda token: slack,
        cli_config=config,
    )


def comment_on(pull_request=PR, text=HUMAN, kind="comment.human"):
    return Event(
        event_type=kind,
        work_item=pull_request,
        text=text,
        url=f"{PR_URL}#issuecomment-1",
        detail={"author": OPERATOR},
        source="github",
    )


def room_scene(tmp_path, **slack_section):
    config = cli_config(tmp_path, **slack_section)
    running(config)
    link(config)
    declare(config)
    return config


def declared_by(config, target=ROOM):
    return CollaborationChannelStore(root_of(config) / "portable").declared_by(
        f"slack@{target}"
    )


# -- only the-loop's own binding moves an event (S1, S2) ------------------------


def test_a_pull_request_that_only_claims_a_work_item_does_not_post_in_its_room(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A pull request that only claims a work item does not post in its room
        Given work item octo/hub#764 is running and declared the room C0ROOM764
        And octo/hub#766 names issue 764 by its branch, and the-loop linked nothing
        And a routed event has already written the registry binding for it
        When a human comment on octo/hub#766 is polled, and one reaches the webhook
        Then neither is posted in C0ROOM764

    Requirement: docs/specs/issue-562/bugfix.md R2.3, abuse case S1
    """
    config = cli_config(tmp_path)
    running(config)
    declare(config)
    claim(config, PR_CLAIMING)

    poll(
        config,
        [_comment("IC_1", body=HUMAN)],
        ref=PR_CLAIMING,
        linked={PR_CLAIMING: [W]},  # what the branch convention resolves to
    )
    bot_for(config, slack).post(comment_on(PR_CLAIMING, "a second one"))

    assert slack.posted, "the comment reached no channel"
    assert ROOM not in channels_posted(slack)


def test_a_pull_request_posts_only_in_the_room_of_the_other_work_item_it_is_bound_to(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A pull request posts only in the room of the work item it is bound to
        Given octo/hub#764 and octo/hub#900 are running and each declared a room
        And the-loop linked octo/service#281 to octo/hub#900
        When a human comment on octo/service#281 reaches the webhook router
        Then it is posted in the room of #900 and not in the room of #764

    Requirement: docs/specs/issue-562/bugfix.md R1.1, abuse case S2
    """
    config = cli_config(tmp_path)
    running(config)
    running(config, work_item=V, session_id="sess-v")
    declare(config)
    declare(config, work_item=V, target=ROOM_V)
    link(config, work_item=V)

    webhook(config, HUMAN)

    assert set(channels_posted(slack)) == {ROOM_V}


# -- the label (R4) -------------------------------------------------------------


def test_a_pull_requests_message_in_the_room_names_and_links_the_pull_request(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A pull request's message in the room names and links the pull request
        Given a bound pull request octo/service#281 and a declared room
        When a comment on the pull request and a comment on the ticket are posted
        Then the pull request's message opens with a label naming octo/service#281
        And the label links to the pull request
        And the ticket's own message carries no label

    Requirement: docs/specs/issue-562/bugfix.md R4.1, R4.2, R2.4
    """
    config = room_scene(tmp_path)
    bot = bot_for(config, slack)

    bot.post(comment_on(W, "a note on the ticket"))
    bot.post(comment_on(PR))

    ours, theirs = slack.posted[-2], slack.posted[-1]
    assert "Pull request" not in ours["text"]
    first_line = theirs["text"].splitlines()[0]
    assert "octo/service#281" in first_line
    assert "https://github.com/octo/service/" in first_line and "281" in first_line
    assert "rename the retry flag" in theirs["text"]
    assert theirs["thread_ts"] is None  # a top-level message, as the ticket's are


def test_the_label_is_built_from_the_ref_and_never_from_the_events_text():
    from the_loop.channels.slack import subject_label

    assert subject_label(PR) == (
        "Pull request <https://github.com/octo/service/issues/281|octo/service#281>"
    ) or subject_label(PR) == (
        "Pull request <https://github.com/octo/service/pull/281|octo/service#281>"
    )
    assert subject_label("not a ref") == "Pull request not a ref"


# -- the room keeps one work item and one conversation (R3, S3) -----------------


def test_a_pull_requests_post_leaves_the_room_declared_by_its_work_item_only(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A pull request's post leaves the room declared by its work item only
        Given a bound pull request octo/service#281 and a declared room
        When a comment on the pull request is posted in the room
        Then the room is still declared by octo/hub#764 alone
        And the pull request holds no conversation and no declaration
        And a top-level message typed in the room is attributed to octo/hub#764

    Requirement: docs/specs/issue-562/bugfix.md R3.1, R3.2, R3.3, abuse case S3
    """
    config = room_scene(tmp_path, publish=["work-item.reply"])
    bot_for(config, slack).post(comment_on(PR))

    assert declared_by(config) == W
    state = state_of(config)
    assert state.conversation(PR) is None
    room = state.conversation(W)
    assert room is not None and room["channel"] == ROOM
    stores = bot_for(config, slack).stores
    assert stores.declared(PR) == ""

    sink = Sink()
    outcome = socket(config, _message("where are we?", ts="1700.000500"), sink, slack)
    assert outcome["outcome"] == "processed"
    assert sink.refs == [W]


def test_the_full_text_of_a_pull_requests_comment_follows_in_the_same_room(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: The full text of a pull request's comment follows in the same room
        Given a bound pull request and a declared room
        When a long agent comment on the pull request is posted
        Then the short form is a top-level message in the room
        And every long-form part is in that message's thread, in the room

    Requirement: docs/specs/issue-562/bugfix.md R3.4
    """
    config = room_scene(tmp_path)
    long_text = "## Review notes\n\n" + "\n\n".join(
        f"Paragraph {n}: " + "the retry budget is per host. " * 12 for n in range(8)
    )
    event = Event(
        event_type="comment.agent",
        work_item=PR,
        text=long_text,
        summary="The retry budget is per host; details in the thread.",
        url=f"{PR_URL}#issuecomment-2",
        source="cli",
    )

    bot_for(config, slack).post(event)

    assert set(channels_posted(slack)) == {ROOM}
    at = next(
        index
        for index, post in enumerate(slack.posted)
        if "retry budget is per host; details" in post["text"]
    )
    assert slack.posted[at]["thread_ts"] is None
    top_ts = f"1700.{at + 1:06d}"
    parts = slack.posted[at + 1 :]
    assert parts and all(part["thread_ts"] == top_ts for part in parts)


def test_a_pull_request_follows_its_work_item_when_the_declaration_is_cleared(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A pull request follows its work item when the declaration is cleared
        Given a bound pull request whose comment was posted in the declared room
        When the work item's declaration is cleared
        And another comment on the pull request is posted
        Then it goes to the central channel, as it does with no declaration
        And nothing of the pull request keeps the room held

    Requirement: docs/specs/issue-562/bugfix.md R1.6, R3.5
    """
    config = room_scene(tmp_path)
    bot = bot_for(config, slack)
    bot.post(comment_on(PR))
    before = len(slack.posted)

    CollaborationChannelStore(root_of(config) / "portable").clear(W)
    bot.post(comment_on(PR, "one more thing"))

    assert {p["channel"] for p in slack.posted[before:]} == {CENTRAL}
    assert declared_by(config) == ""
    assert bot.stores.declared_targets() == {}


# -- the move (R6) --------------------------------------------------------------


def _central_thread_then_room(tmp_path, slack):
    """A pull request that posted in the central channel before its work item
    declared a room — the state every deployment is in when the fix ships."""
    config = cli_config(tmp_path)
    running(config)
    link(config)
    bot = bot_for(config, slack)
    bot.post(comment_on(PR, "before the room"))
    old = state_of(config).conversation(PR)
    assert old is not None and old["channel"] == CENTRAL
    declare(config)
    return config, bot, old["thread"]


def test_a_pull_request_with_a_central_thread_says_once_where_its_conversation_went(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A pull request with a central thread says once where its conversation went
        Given a bound pull request with a thread in the central channel
        And its work item has since declared a room
        When two more comments on the pull request are posted
        Then both are posted in the room
        And the old thread gets exactly one message saying where the conversation went
        And the pull request no longer holds a conversation of its own

    Requirement: docs/specs/issue-562/bugfix.md R6.1, R6.2
    """
    config, bot, old_thread = _central_thread_then_room(tmp_path, slack)
    before = len(slack.posted)

    bot.post(comment_on(PR, "first in the room"))
    bot.post(comment_on(PR, "second in the room"))

    later = slack.posted[before:]
    pointers = [p for p in later if p["thread_ts"] == old_thread]
    assert len(pointers) == 1 and pointers[0]["channel"] == CENTRAL
    assert PR in pointers[0]["text"] and ROOM in pointers[0]["text"]
    assert "the work item it delivers" in pointers[0]["text"]
    in_room = [p["text"] for p in later if p["channel"] == ROOM]
    assert any("first in the room" in text for text in in_room)
    assert any("second in the room" in text for text in in_room)
    assert state_of(config).conversation(PR) is None
    assert state_of(config).work_item_for(old_thread) is None


def test_a_pointer_that_fails_to_post_does_not_stop_the_event(
    tmp_path, slack, monkeypatch
):
    """R6.3: the pointer is best effort; the event is posted in the room anyway."""
    config, bot, old_thread = _central_thread_then_room(tmp_path, slack)
    real = slack.chat_postMessage

    def flaky(*, channel, text, thread_ts=None, blocks=None, **unfurl):
        if thread_ts == old_thread:
            raise RuntimeError("channel_not_found")
        return real(
            channel=channel, text=text, thread_ts=thread_ts, blocks=blocks, **unfurl
        )

    monkeypatch.setattr(slack, "chat_postMessage", flaky)

    result = bot.post(comment_on(PR, "first in the room"))

    assert result.ok
    assert any(
        p["channel"] == ROOM and "first in the room" in p["text"] for p in slack.posted
    )


# -- replies (R5, S4, S5) -------------------------------------------------------


def _labelled_message(config, slack):
    """Post a pull request's comment in the room; return that message's ts."""
    bot_for(config, slack).post(comment_on(PR))
    top = [p for p in slack.posted if "octo/service#281" in p["text"]][-1]
    return f"1700.{slack.posted.index(top) + 1:06d}"


def test_a_reply_under_a_pull_requests_message_reaches_the_pull_requests_session(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A reply under a pull request's message reaches the pull request's session
        Given a bound pull request with a session of its own and a declared room
        And a comment on the pull request was posted in the room
        When an authorized member replies in that message's thread
        Then the reply is delivered for octo/service#281
        And the session that owns that ref is the pull request's own
        And a top-level message in the room still goes to octo/hub#764

    Requirement: docs/specs/issue-562/bugfix.md R5.1, R5.4, R3.2
    """
    config = room_scene(tmp_path, publish=["work-item.reply"])
    ts = _labelled_message(config, slack)
    sink = Sink()

    outcome = socket(
        config, _message("use --retries", ts="1700.000600", thread=ts), sink, slack
    )
    socket(config, _message("and the ticket?", ts="1700.000700"), sink, slack)

    assert outcome["outcome"] == "processed"
    assert sink.refs == [PR, W]
    assert [ref for ref, _ in sink.recorded] == [PR, W]
    endpoint = registry_of(config).session_for(PR)
    assert endpoint is not None and endpoint.work_item.ref == PR


def test_a_reply_under_a_pull_requests_message_reaches_the_work_items_session_when_the_pull_request_has_none(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A reply under a pull request's message reaches the work item's session when the pull request has none
        Given a bound pull request whose events land in its work item's one session
        And a comment on the pull request was posted in the declared room
        When an authorized member replies in that message's thread
        Then the reply is delivered naming octo/service#281
        And the session that hears that ref is the work item's

    Requirement: docs/specs/issue-562/bugfix.md R5.2
    """
    config = room_scene(tmp_path, publish=["work-item.reply"])
    ts = _labelled_message(config, slack)
    sink = Sink()

    socket(config, _message("use --retries", ts="1700.000600", thread=ts), sink, slack)

    assert sink.refs == [PR]  # the delivery names the pull request
    heard_by = registry_of(config).session_for(PR, session_per_pr=False)
    assert heard_by is not None and heard_by.work_item.ref == W


def test_an_unauthorized_reply_under_a_pull_requests_message_is_refused(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: An unauthorized reply under a pull request's message is refused
        Given a comment on a bound pull request was posted in the declared room
        When a member who is not authorized replies in that message's thread
        Then the reply is refused exactly as under one of the work item's messages
        And nothing is delivered or recorded

    Requirement: docs/specs/issue-562/bugfix.md R5.3, abuse case S4
    """
    config = room_scene(tmp_path, publish=["work-item.reply"])
    ts = _labelled_message(config, slack)
    sink = Sink()

    under_pr = socket(
        config,
        _message("ship it", ts="1700.000600", thread=ts, user="USTRANGER"),
        sink,
        slack,
    )
    under_w = socket(
        config,
        _message("ship it", ts="1700.000700", thread="1700.000001", user="USTRANGER"),
        sink,
        slack,
    )

    assert under_pr["outcome"] == under_w["outcome"] == "unauthorized-actor"
    assert sink.delivered == [] and sink.recorded == []


def test_a_collaborator_on_the_work_item_is_still_heard_under_a_pull_requests_message(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A collaborator on the work item is still heard under a pull request's message
        Given a Slack member who is a collaborator on octo/hub#764 and not authorized
        And a comment on the bound pull request was posted in the declared room
        When that member replies in the message's thread
        Then the reply is heard, as it was when every room reply was the work item's
        And a collaborator on another work item is refused there
        And a member granted on the pull request alone is refused there, as before

    Requirement: docs/specs/issue-562/bugfix.md R5.3
    """
    from the_loop.collaborators import CollaboratorStore

    config = room_scene(tmp_path, publish=["work-item.reply"])
    ts = _labelled_message(config, slack)
    roster = CollaboratorStore(root_of(config) / "portable")
    roster.add(W, slack="UCOLLAB", actor=OPERATOR)
    roster.add(V, slack="UOTHER", actor=OPERATOR)
    roster.add(PR, slack="UONPR", actor=OPERATOR)  # granted on the pull request only
    sink = Sink()

    heard = socket(
        config,
        _message("use --retries", ts="1700.000600", thread=ts, user="UCOLLAB"),
        sink,
        slack,
    )
    refused = socket(
        config,
        _message("ship it", ts="1700.000700", thread=ts, user="UOTHER"),
        sink,
        slack,
    )

    on_pr_only = socket(
        config,
        _message("ship it", ts="1700.000800", thread=ts, user="UONPR"),
        sink,
        slack,
    )

    assert heard["outcome"] == "processed"
    assert sink.refs == [PR]
    assert refused["outcome"] == "unauthorized-actor"
    # refused in the room before the fix, so still refused: no wider input
    assert on_pr_only["outcome"] == "unauthorized-actor"


def test_a_reply_that_names_another_pull_request_is_delivered_by_its_thread_alone(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A reply that names another pull request is delivered by its thread alone
        Given a comment on a bound pull request was posted in the declared room
        When an authorized member replies there naming a different pull request
        Then the reply is delivered for the pull request of that thread
        And a reply naming a pull request in a thread of the work item goes to the work item

    Requirement: docs/specs/issue-562/bugfix.md R5.4, abuse case S5
    """
    config = room_scene(tmp_path, publish=["work-item.reply"])
    ts = _labelled_message(config, slack)
    sink = Sink()

    socket(
        config,
        _message("this is for github:octo/hub#900", ts="1700.000600", thread=ts),
        sink,
        slack,
    )
    socket(
        config,
        _message(f"this is for {PR}", ts="1700.000700", thread="1700.000001"),
        sink,
        slack,
    )

    assert sink.refs == [PR, W]


def test_a_remembered_message_of_a_pull_request_no_longer_bound_goes_to_the_room(
    tmp_path, slack
):
    """Fail closed (unreadable / stale): an entry is honoured only while
    the-loop's records still bind the pull request to the room's work item."""
    config = room_scene(tmp_path, publish=["work-item.reply"])
    ts = _labelled_message(config, slack)
    registry = registry_of(config)
    registry.close(W)
    registry.forget(W)
    sink = Sink()

    socket(config, _message("use --retries", ts="1700.000600", thread=ts), sink, slack)

    assert sink.refs == [W]


def test_a_state_file_written_before_the_fix_loads_without_the_new_map(tmp_path):
    """Migration (testing-plan T10): no ``subjects`` key is an empty map."""
    import json

    from the_loop.channels.state import ChannelState

    path = tmp_path / "slack.json"
    path.write_text(json.dumps({"cursors": {}, "pending": {}, "delivery": {}}))
    state = ChannelState.load(path)
    assert state.subjects == {}
    assert state.subject_for(ROOM, "1700.000001") == ""


# -- the other events that carry a pull request's ref (R1.5) --------------------


def test_a_stall_note_of_a_pull_requests_session_is_posted_and_closed_in_the_room(
    tmp_path, slack
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A stall note of a pull request's session is posted and closed in the room
        Given a bound pull request with a session of its own and a declared room
        When that session stalls and the notice is published under the pull request's ref
        Then the notice is posted in the room, labelled with the pull request
        When the stall ends
        Then the same message is edited in the room and nothing new is posted

    Requirement: docs/specs/issue-562/bugfix.md R1.5, R3.4
    """
    config = room_scene(
        tmp_path, subscribe=[sessionnotes.STALLED, sessionnotes.STALL_ENDED]
    )
    bot = bot_for(config, slack)

    bot.post(
        sessionnotes.stalled(
            PR,
            stall_id="s1",
            node="implementation",
            idle_seconds=900,
            nudges=2,
            tmux_target="loop-pr-281",
        )
    )
    notice = slack.posted[-1]
    assert notice["channel"] == ROOM and "octo/service#281" in notice["text"]
    posted = len(slack.posted)

    bot.post(
        sessionnotes.stall_ended(
            PR,
            stall_id="s1",
            node="implementation",
            began=None,
            ended=None,
            notified=True,
        )
    )

    assert len(slack.posted) == posted
    assert [(channel, ts) for channel, ts, *_ in slack.updates] == [
        (ROOM, f"1700.{posted:06d}")
    ]
    resolved = slack.updates[0][2]
    assert "octo/service#281" in resolved.splitlines()[0]  # still names it (R4)


def test_a_question_from_a_pull_requests_session_is_posted_in_the_room(tmp_path, slack):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A question from a pull request's session is posted in the room
        Given a bound pull request with a session of its own and a declared room
        When that session asks a question under the pull request's ref
        Then the question is posted in the room, labelled with the pull request

    Requirement: docs/specs/issue-562/bugfix.md R1.5
    """
    config = room_scene(tmp_path, subscribe=["session.awaiting_input"])

    bot_for(config, slack).post(
        Event(
            event_type="session.awaiting_input",
            work_item=PR,
            text="Should the retry budget be per host?",
            summary="Should the retry budget be per host?",
            url=f"{PR_URL}#issuecomment-3",
            detail={"actor": "agent"},
            source="cli",
        )
    )

    question = slack.posted[-1]
    assert question["channel"] == ROOM
    assert "octo/service#281" in question["text"]
    assert "retry budget be per host" in question["text"]
    assert set(channels_posted(slack)) == {ROOM}


# -- the Jira mirror (R2.5) -----------------------------------------------------


def test_a_bound_pull_requests_comment_is_mirrored_to_the_work_items_jira_ticket(
    tmp_path,
):
    """
    Feature: a pull request's events are posted in its work item's declared room
      Scenario: A bound pull request's comment is mirrored to the work item's Jira ticket
        Given work item octo/hub#764 declared the mirror jira@LOOP-7
        And the-loop linked octo/service#281
        When a comment event on the pull request reaches the Jira channel
        Then the channel addresses it and comments on LOOP-7
        And an unbound pull request's event is still not addressed

    Requirement: docs/specs/issue-562/bugfix.md R2.5
    """
    from test_jira_channels import _jira_channel

    channel, client, store, config = _jira_channel(
        tmp_path, subscribe=["comment.human"]
    )
    project = sorted(channel.api.projects)[0]
    key = f"{project}-7"
    store.add(W, f"jira@{key}", actor=OPERATOR, source="cli")
    channel.cli_config["routing"] = {"control": {"requireStartCommand": False}}
    config["routing"] = channel.cli_config["routing"]
    running(config)
    link(config)

    claim(config, PR_CLAIMING)

    assert channel.room_for(PR) == key
    assert channel.addresses(comment_on(PR))
    assert channel.room_for(PR_CLAIMING) == ""  # the registry alone proves nothing
    result = channel.post(comment_on(PR))
    assert result.ok
