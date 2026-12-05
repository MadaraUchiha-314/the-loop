"""A pull request's events are posted in its work item's declared room (issue-562).

The real poller, the real webhook router, the real bus and the real
:class:`SlackBotChannel` against the fake Slack client. The work item is in one
repository and declares a room; the pull request is in another repository and is
bound to the work item only by the session records, as `the-loop pr create`
binds it.

Requirement: docs/specs/issue-562/bugfix.md
"""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import _state_with_stores
from test_bus_integration import FakeSlackClient
from test_poller import LABEL, FakeProvider, RecordingDispatcher, _comment, make_poller
from the_loop.authz import mark_self_authored
from the_loop.channels.publishers import comment_publisher
from the_loop.channels.slack import DEFAULT_BOT_TOKEN_ENV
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
            "authorizedUsers": [{"github": OPERATOR, "slack": "UHUMAN", "name": "Octo"}]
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
    """A live session for ``work_item`` in this machine's session records."""
    registry = registry_of(config)
    registry.register(
        Session(WorkItemRef.parse(work_item), "claude", session_id, "/tmp")
    )
    return registry


def link(config, pull_request=PR, work_item=W):
    """What `the-loop sessions link-pr` writes: the pull request under its owner."""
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
