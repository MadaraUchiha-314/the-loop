"""The ownership comment and the lease store (issue-566, testing plan T1).

Feature: One ownership comment on the ticket says which instance works an item
Requirement: docs/specs/issue-566/requirements.md#requirement-4

Three layers, bottom up: the comment's text (:mod:`the_loop.ownership`), the
provider calls it needs (:mod:`the_loop.ghapi`, :mod:`the_loop.jiraapi`), and the
store that finds, creates and edits the comment (:mod:`the_loop.core.lease`).
Nothing here reaches a network: the store runs on ``checkpoint_fakes``, the
providers on ``ghfakes`` / ``jirafakes``, the real clients on their replay
doubles.
"""

from __future__ import annotations

import dataclasses
import json

import pytest
from checkpoint_fakes import FakeLeaseProvider
from ghfakes import FakeGitHubClient, http_error
from jirafakes import FakeJiraClient, FakeJiraSDK, cloud_config

from the_loop import ownership, strings
from the_loop.authz import (
    JIRA_SELF_ATTRIBUTION,
    JIRA_SELF_MARKER,
    SELF_COMMENT_ATTRIBUTION,
    SELF_COMMENT_MARKER,
    is_self_authored,
)
from the_loop.core import lease as lease_mod
from the_loop.core.lease import (
    GitHubLeaseProvider,
    JiraLeaseProvider,
    LeaseProviderError,
    LeaseStore,
    store_for,
)
from the_loop.ghapi import GitHubApiConfig, GitHubApiError, GitHubClient
from the_loop.jiraapi import JiraApiConfig, JiraApiError, JiraClient
from the_loop.jiraformat import from_jira, to_jira
from the_loop.ownership import Checkout, Lease
from the_loop.sessions import WorkItemRef

REF = "github:octo/repo#15"
JIRA_REF = "jira:acme.atlassian.net/PROJ-7"
T0 = "2026-12-07T18:02:11Z"
T1 = "2026-12-07T19:30:00Z"

LEASE = Lease(
    owner="laptop",
    state="working",
    changed=T0,
    checkouts=(
        Checkout.work_item(
            "MadaraUchiha-314/the-loop", "the-loop/issue-566-checkpoint"
        ),
        Checkout.pull_request(
            570, "MadaraUchiha-314/the-loop", "the-loop/issue-566-impl"
        ),
    ),
)


def github_body(*fields: str, marker: str = ownership.OWNERSHIP_MARKER) -> str:
    """A comment made by hand, in the form the-loop writes: the heading,
    ``fields`` as its lines, the attribution, the agent marker, then ``marker``."""
    return (
        strings.t("ownership.comment.heading")
        + "\n\n"
        + "\n".join(fields)
        + f"\n\n{SELF_COMMENT_ATTRIBUTION}\n{SELF_COMMENT_MARKER}\n{marker}\n"
    )


GOOD = ("Owner: laptop", "State: working", f"Changed: {T0}")


# -- the text: GitHub ------------------------------------------------------------


def test_the_github_comment_is_the_heading_the_fields_and_two_hidden_markers():
    assert ownership.render(LEASE) == (
        "the-loop ownership (this comment is edited in place)\n"
        "\n"
        "Owner: laptop\n"
        "State: working\n"
        "Changed: 2026-12-07T18:02:11Z\n"
        "Checkout: work item | MadaraUchiha-314/the-loop | the-loop/issue-566-checkpoint\n"
        "Checkout: PR #570 | MadaraUchiha-314/the-loop | the-loop/issue-566-impl\n"
        "\n"
        "🤖 _the-loop, autonomous comment_\n"
        "<!-- the-loop:agent-comment -->\n"
        "<!-- the-loop:ownership -->\n"
    )


def test_the_heading_comes_from_the_string_catalog():
    heading = strings.t("ownership.comment.heading")
    assert ownership.render(LEASE).split("\n")[0] == heading


@pytest.mark.parametrize(
    "lease",
    [
        LEASE,
        Lease(owner="a", state="saved", changed=T1),
        dataclasses.replace(LEASE, owner="build-box-2", state="saved"),
    ],
)
def test_a_github_comment_parses_back_to_the_lease_it_was_rendered_from(lease):
    body = ownership.render(lease)
    parsed = ownership.parse(body)
    assert parsed.marked and not parsed.unreadable
    assert parsed.lease == lease
    # No instance treats its own ownership comment as an event (R4.3).
    assert is_self_authored(body) and SELF_COMMENT_MARKER in body


def test_a_comment_survives_the_line_endings_a_browser_edit_leaves():
    body = ownership.render(LEASE).replace("\n", "\r\n")
    assert ownership.parse(body).lease == LEASE


def test_a_checkout_knows_which_pull_request_it_is_for():
    work, pull = LEASE.checkouts
    assert (work.label, work.pr_number) == ("work item", None)
    assert (pull.label, pull.pr_number) == ("PR #570", 570)


def test_now_is_a_utc_time_the_grammar_accepts():
    stamp = ownership.now()
    assert ownership.parse(ownership.render(Lease("a", "saved", stamp))).lease


# -- the text: Jira ---------------------------------------------------------------

#: Names git allows that Markdown or Jira's wiki markup would otherwise rewrite.
AWKWARD = (
    "feat/_wip_",
    "feat/__init__",
    "a`b`c",
    "x|y",
    "v1.0+build",
    "user@host",
    "#12",
    "-lead",
    "{code}",
    "h1.",
    "a--b",
    "(c)",
    "{{x}}",
    "+x+",
    "bq.",
    "PROJ-12",
    "www.example.com",
)


@pytest.mark.parametrize("rest_version", ["3", "2"])
@pytest.mark.parametrize("own", [True, False])
def test_a_jira_comment_round_trips_through_the_jira_rendering(rest_version, own):
    """What the-loop sends to Jira reads back as the same lease: as an ADF
    document (Cloud) and as wiki markup (Data Center), whether the reader
    restores the-loop's markers (its own comment) or leaves them visible (a
    comment an authorized person wrote)."""
    lease = dataclasses.replace(
        LEASE,
        checkouts=LEASE.checkouts
        + tuple(
            Checkout.pull_request(n + 1, "Mad_a_ra/the__loop__", branch)
            for n, branch in enumerate(AWKWARD)
        ),
    )
    sent = to_jira(ownership.render(lease, "jira"), rest_version)
    back = from_jira(sent, markers=own)
    parsed = ownership.parse(back, "jira")
    assert parsed.marked and parsed.lease == lease


def test_on_jira_both_markers_are_the_visible_sentinels():
    sent = json.dumps(to_jira(ownership.render(LEASE, "jira"), "3"))
    assert ownership.JIRA_OWNERSHIP_MARKER in sent and JIRA_SELF_MARKER in sent
    assert "<!--" not in sent
    back = from_jira(to_jira(ownership.render(LEASE, "jira"), "3"), markers=False)
    assert is_self_authored(back, "jira")
    assert ownership.is_marked(back, "jira")


def test_the_jira_sentinel_is_only_text_on_github():
    body = github_body(*GOOD, marker=ownership.JIRA_OWNERSHIP_MARKER)
    assert not ownership.is_marked(body)
    assert ownership.parse(body) == ownership.Parsed(marked=False)
    on_jira = (
        strings.t("ownership.comment.heading")
        + "\n\n"
        + "\n".join(GOOD)
        + f"\n\n{ownership.JIRA_OWNERSHIP_MARKER}\n\n{JIRA_SELF_ATTRIBUTION}\n"
    )
    assert ownership.parse(on_jira, "jira").lease is not None
    assert ownership.parse(on_jira) == ownership.Parsed(marked=False)


# -- the text: what does not parse --------------------------------------------------


def test_a_comment_without_the_marker_is_not_an_ownership_comment():
    parsed = ownership.parse("Owner: laptop\nState: working\n")
    assert not parsed.marked and not parsed.unreadable and parsed.lease is None


@pytest.mark.parametrize(
    "body",
    [
        f"> {ownership.OWNERSHIP_MARKER}\n",
        f"see `{ownership.OWNERSHIP_MARKER}` in the docs\n",
        "<!-- the-loop:ownership v2 -->\n",
    ],
)
def test_a_quoted_or_altered_marker_does_not_mark_a_comment(body):
    assert not ownership.is_marked(github_body(*GOOD, marker="") + body)


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param((), id="no fields"),
        pytest.param(GOOD[1:], id="no owner"),
        pytest.param((GOOD[0], GOOD[2]), id="no state"),
        pytest.param(GOOD[:2], id="no time"),
        pytest.param((GOOD[1], GOOD[0], GOOD[2]), id="wrong order"),
        pytest.param(("Owner: Laptop", *GOOD[1:]), id="owner not in the name grammar"),
        pytest.param(("Owner: a b", *GOOD[1:]), id="owner with a space"),
        pytest.param(("Owner: " + "a" * 41, *GOOD[1:]), id="owner too long"),
        pytest.param(("Owner:laptop", *GOOD[1:]), id="no space after the colon"),
        pytest.param((" Owner: laptop", *GOOD[1:]), id="indented"),
        pytest.param((GOOD[0], "State: paused", GOOD[2]), id="unknown state"),
        pytest.param((GOOD[0], "State: Working", GOOD[2]), id="state in capitals"),
        pytest.param((*GOOD[:2], "Changed: yesterday"), id="time in words"),
        pytest.param((*GOOD[:2], "Changed: 2026-12-07 18:02:11"), id="time not ISO"),
        pytest.param((*GOOD[:2], "Changed: 2026-13-40T25:00:00Z"), id="no such time"),
        pytest.param(
            (*GOOD[:2], "Changed: 2026-12-07T18:02:11+01:00"), id="time not UTC"
        ),
        pytest.param((*GOOD, "Checkout: work item | octo/repo"), id="two parts"),
        pytest.param(
            (*GOOD, "Checkout: work item | octo/repo | a | b"), id="four parts"
        ),
        pytest.param(
            (*GOOD, "Checkout: my laptop | octo/repo | main"), id="free label"
        ),
        pytest.param((*GOOD, "Checkout: PR #0x1f | octo/repo | main"), id="odd number"),
        pytest.param((*GOOD, "Checkout: work item |  | main"), id="empty repository"),
        pytest.param(
            (*GOOD, "Checkout: work item | octo/repo | a b"), id="spaced branch"
        ),
        pytest.param((*GOOD, "Host: laptop.local"), id="unknown line"),
        pytest.param((*GOOD, "Owner: desk"), id="owner twice"),
        pytest.param(
            (*GOOD, "Checkout: work item | o/r | b", GOOD[1]),
            id="state after checkouts",
        ),
    ],
)
def test_a_marked_comment_that_does_not_parse_is_unreadable(fields):
    parsed = ownership.parse(github_body(*fields))
    assert parsed.marked and parsed.unreadable
    assert parsed.lease is None and parsed.reason


def test_fields_stated_a_second_time_further_down_make_the_comment_unreadable():
    body = github_body(*GOOD) + "\nOwner: desk\nState: saved\n"
    assert ownership.parse(body).unreadable


def test_an_unreadable_reason_never_repeats_the_comment_text():
    parsed = ownership.parse(github_body("Owner: $(rm -rf /)", *GOOD[1:]))
    assert parsed.unreadable and "rm -rf" not in parsed.reason


# -- the text: what cannot be written (R4.6) -----------------------------------------


def test_the_data_model_has_no_field_for_a_path_a_host_or_a_session():
    """R4.6: the comment holds the owner, the state, the time and the checkouts'
    repository and branch — there is nowhere to put anything else."""
    assert [f.name for f in dataclasses.fields(Lease)] == [
        "owner",
        "state",
        "changed",
        "checkouts",
    ]
    assert [f.name for f in dataclasses.fields(Checkout)] == [
        "label",
        "repository",
        "branch",
    ]


def test_a_rendered_comment_has_only_the_heading_the_fields_and_the_stamp():
    lines = [line for line in ownership.render(LEASE).split("\n") if line]
    fields = [line for line in lines if line.split(":")[0] in ownership.FIELDS]
    assert len(fields) == 3 + len(LEASE.checkouts)
    assert len(lines) == len(fields) + 4  # heading, attribution, two markers


@pytest.mark.parametrize(
    "lease",
    [
        pytest.param(
            dataclasses.replace(LEASE, owner="Laptop.local"), id="host as owner"
        ),
        pytest.param(dataclasses.replace(LEASE, owner=""), id="no owner"),
        pytest.param(dataclasses.replace(LEASE, state="paused"), id="unknown state"),
        pytest.param(dataclasses.replace(LEASE, changed="now"), id="time in words"),
        pytest.param(
            Lease("a", "saved", T0, (Checkout("/home/me/work", "o/r", "main"),)),
            id="path as label",
        ),
        pytest.param(
            Lease("a", "saved", T0, (Checkout("tmux the-loop:3", "o/r", "main"),)),
            id="tmux target as label",
        ),
        pytest.param(
            Lease("a", "saved", T0, (Checkout.work_item("o/r", "main\nOwner: evil"),)),
            id="second line in a branch",
        ),
        pytest.param(
            Lease("a", "saved", T0, (Checkout.work_item("o/r | x", "main"),)),
            id="separator in a repository",
        ),
        pytest.param(
            Lease("a", "saved", T0, (Checkout.work_item("o/r", ""),)), id="no branch"
        ),
    ],
)
@pytest.mark.parametrize("provider", ["github", "jira"])
def test_a_lease_that_would_not_parse_back_is_refused_at_render(lease, provider):
    with pytest.raises(ValueError):
        ownership.render(lease, provider)


# -- the provider calls: GitHub -------------------------------------------------------


@pytest.fixture
def gh(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "ghp_test_token_1234567890")
    return GitHubClient(GitHubApiConfig(), timeout=7)


def _row(comment_id, body="hi", login="operator", updated="2026-12-07T18:00:02Z"):
    return {
        "id": comment_id,
        "body": body,
        "user": {"login": login},
        "created_at": "2026-12-07T18:00:01Z",
        "updated_at": updated,
        "html_url": f"https://github.com/octo/repo/issues/15#issuecomment-{comment_id}",
        "issue_url": "https://api.github.com/repos/octo/repo/issues/15",
    }


def test_github_comments_are_listed_with_rest_ids_authors_and_both_times(
    gh, github_replay
):
    github_replay.on(
        "GET", "/repos/octo/repo/issues/15/comments", 200, [_row(101), _row(102)]
    )
    first, second = gh.list_issue_comments_rest("octo", "repo", 15)
    assert (first.id, second.id) == ("101", "102")
    assert first.author == "operator" and first.body == "hi"
    assert first.created_at == "2026-12-07T18:00:01Z"
    assert first.updated_at == "2026-12-07T18:00:02Z"
    assert first.number == "15" and first.url.endswith("#issuecomment-101")
    [exchange] = github_replay.exchanges
    assert "since" not in exchange.query


def test_github_comments_can_be_listed_by_change_time(gh, github_replay):
    github_replay.on("GET", "/repos/octo/repo/issues/15/comments", 200, [_row(102)])
    found = gh.list_issue_comments_rest("octo", "repo", 15, since=T0)
    assert [c.id for c in found] == ["102"]
    [exchange] = github_replay.exchanges
    assert "since=2026-12-07T18%3A02%3A11Z" in exchange.query


def test_a_since_that_is_not_a_utc_time_never_reaches_github(gh, github_replay):
    with pytest.raises(GitHubApiError, match="since"):
        gh.list_issue_comments_rest("octo", "repo", 15, since="yesterday&page=9")
    assert github_replay.exchanges == []


def test_one_github_comment_is_read_by_its_rest_id(gh, github_replay):
    github_replay.on("GET", "/repos/octo/repo/issues/comments/101", 200, _row(101))
    found = gh.get_issue_comment("octo", "repo", 101)
    assert found is not None
    assert (found.id, found.author, found.number) == ("101", "operator", "15")
    assert found.updated_at == "2026-12-07T18:00:02Z"


def test_a_deleted_github_comment_reads_as_none_and_a_failure_raises(gh, github_replay):
    github_replay.on(
        "GET", "/repos/octo/repo/issues/comments/7", 404, {"message": "Not Found"}
    )
    github_replay.on(
        "GET", "/repos/octo/repo/issues/comments/8", 502, {"message": "Bad Gateway"}
    )
    assert gh.get_issue_comment("octo", "repo", 7) is None
    with pytest.raises(GitHubApiError):
        gh.get_issue_comment("octo", "repo", 8)


# -- the provider calls: Jira ---------------------------------------------------------


@pytest.fixture
def jira_env(monkeypatch):
    monkeypatch.setenv("JIRA_EMAIL", "bot@acme.example")
    monkeypatch.setenv("JIRA_API_TOKEN", "jira-test-token-0123456789")


def _jira(sdk: FakeJiraSDK) -> JiraClient:
    return JiraClient(
        JiraApiConfig.from_cli_config(cloud_config()), factory=lambda api, auth: sdk
    )


def _jira_doc(
    comment_id, text, account="5b10-bot", updated="2026-12-07T18:00:02.000+0000"
):
    return {
        "id": comment_id,
        "author": {"accountId": account},
        "body": to_jira(text, "3"),
        "created": "2026-12-07T18:00:01.000+0000",
        "updated": updated,
    }


def test_a_jira_comment_carries_its_change_time(jira_env):
    sdk = FakeJiraSDK(comment_docs={"PROJ-7": [_jira_doc("10", "hello")]})
    [found] = _jira(sdk).comments("PROJ-7")
    assert found.created == "2026-12-07T18:00:01.000+0000"
    assert found.updated == "2026-12-07T18:00:02.000+0000"
    one = _jira(sdk).comment("PROJ-7", "10")
    assert one is not None and one.updated == found.updated


def test_a_jira_comment_is_edited_in_place(jira_env):
    sdk = FakeJiraSDK(comment_docs={"PROJ-7": [_jira_doc("10", "old")]})
    client = _jira(sdk)
    client.edit_comment("PROJ-7", "10", "new text")
    [update] = [c for c in sdk.calls if c["method"] == "comment.update"]
    assert update["id"] == "10" and update["body"] == to_jira("new text", "3")
    [found] = client.comments("PROJ-7")
    assert found.id == "10" and found.body_md == "new text"
    assert "add_comment" not in [c["method"] for c in sdk.calls]


@pytest.mark.parametrize("comment_id", ["", "abc", "10/../11", "10?x=1"])
def test_an_odd_jira_comment_id_is_refused_before_any_request(jira_env, comment_id):
    sdk = FakeJiraSDK()
    with pytest.raises(JiraApiError, match="comment id"):
        _jira(sdk).edit_comment("PROJ-7", comment_id, "x")
    assert sdk.calls == []


def test_editing_a_jira_comment_that_is_gone_is_an_error(jira_env):
    with pytest.raises(JiraApiError) as caught:
        _jira(FakeJiraSDK()).edit_comment("PROJ-7", "10", "x")
    assert caught.value.status == 404


# -- the store ---------------------------------------------------------------------


@pytest.fixture
def ticket():
    return FakeLeaseProvider()


@pytest.fixture
def store(ticket):
    return LeaseStore(ticket)


def test_a_ticket_with_no_ownership_comment_reads_as_absent(ticket, store):
    ticket.post(REF, "just a comment", "operator")
    read = store.read(REF, full=True)
    assert read.absent and not read.found and not read.unreadable
    assert read.lease is None and read.owner == "" and read.comment_id == ""


def test_create_posts_the_comment_and_a_read_finds_it(ticket, store):
    result = store.create(REF, LEASE)
    assert result.ok and result.written
    [comment] = ticket.comments(REF)
    assert comment.author == "the-loop-bot" and result.comment_id == comment.id
    read = store.read(REF, full=True)
    assert read.found and read.lease == LEASE
    assert (read.owner, read.state, read.changed) == ("laptop", "working", T0)
    assert read.checkouts == LEASE.checkouts
    assert read.comment_id == comment.id and read.comment_url == comment.url
    assert read.duplicates == ()


def test_create_never_posts_a_second_comment(ticket, store):
    store.create(REF, LEASE)
    again = store.create(REF, dataclasses.replace(LEASE, owner="desk"))
    assert again.refused and not again.ok and not again.written
    assert again.read is not None and again.read.owner == "laptop"
    assert len(ticket.comments(REF)) == 1
    assert store.read(REF, full=True).owner == "laptop"


def test_a_write_edits_the_comment_in_place(ticket, store):
    """R4.4: a change of owner or state edits the one comment."""
    created = store.create(REF, LEASE)
    saved = dataclasses.replace(LEASE, state="saved", changed=T1)
    result = store.write(REF, saved, expect_owner="laptop")
    assert result.ok and result.written and result.comment_id == created.comment_id
    [comment] = ticket.comments(REF)
    assert comment.id == created.comment_id
    assert ticket.count("create_comment") == 1 and ticket.count("edit_comment") == 1
    assert result.read is not None and result.read.lease == saved
    assert store.read(REF, full=True).lease == saved


def test_a_write_is_refused_when_the_owner_is_no_longer_the_expected_one(ticket, store):
    store.create(REF, dataclasses.replace(LEASE, owner="desk"))
    before = ticket.comments(REF)
    result = store.write(REF, LEASE, expect_owner="laptop")
    assert result.refused and not result.written and not result.ok
    assert result.read is not None and result.read.owner == "desk"
    assert ticket.comments(REF) == before and ticket.count("edit_comment") == 0


def test_a_take_over_is_a_write_that_expects_the_previous_owner(ticket, store):
    store.create(REF, dataclasses.replace(LEASE, owner="desk"))
    result = store.write(REF, LEASE, expect_owner="desk")
    assert result.ok and store.read(REF, full=True).owner == "laptop"


def test_a_write_with_no_comment_to_edit_says_so_and_posts_nothing(ticket, store):
    result = store.write(REF, LEASE, expect_owner="laptop")
    assert result.status == lease_mod.WRITE_ABSENT and not result.ok
    assert ticket.comments(REF) == []


def test_a_write_another_instance_overwrote_is_reported_lost(ticket, store):
    """The comment cannot be edited on a condition, so the store reads again
    after its edit: not finding its own name there, it has lost."""
    created = store.create(REF, dataclasses.replace(LEASE, owner="desk", state="saved"))
    other = dataclasses.replace(LEASE, owner="tower", changed=T1)
    ticket.after["edit_comment"] = lambda: ticket.edit(
        REF, created.comment_id, ownership.render(other)
    )
    result = store.write(REF, LEASE, expect_owner="desk")
    assert result.lost and result.written and not result.ok
    assert result.read is not None and result.read.owner == "tower"


def test_a_write_reads_before_and_after_the_edit(ticket, store):
    store.create(REF, LEASE)
    ticket.calls.clear()
    store.write(REF, dataclasses.replace(LEASE, state="saved"), expect_owner="laptop")
    assert [name for name, _ in ticket.calls] == [
        "list_comments",
        "edit_comment",
        "list_comments",
    ]


def test_a_provider_failure_reads_as_unreadable_never_as_absent(ticket, store):
    """R4.9, R7.8: a caller must be able to tell "no comment" from "could not
    look", and fail closed on the second."""
    store.create(REF, LEASE)
    ticket.fail = LeaseProviderError("502 Bad Gateway")
    read = store.read(REF, full=True)
    assert read.unreadable and not read.absent and not read.found
    assert read.lease is None and "502" in read.reason


def test_an_unexpected_exception_from_a_provider_is_unreadable_too(ticket, store):
    ticket.fail = RuntimeError("socket closed")
    assert store.read(REF, full=True).unreadable


def test_a_write_fails_and_reports_no_success_when_the_provider_fails(ticket, store):
    store.create(REF, LEASE)
    saved = dataclasses.replace(LEASE, state="saved")
    ticket.fail_on["edit_comment"] = LeaseProviderError("403 Forbidden")
    failed = store.write(REF, saved, expect_owner="laptop")
    assert failed.status == lease_mod.WRITE_ERROR and not failed.ok
    assert not failed.written and "403" in failed.reason
    ticket.fail_on.clear()
    ticket.fail = LeaseProviderError("down")
    assert (
        store.write(REF, saved, expect_owner="laptop").status == lease_mod.WRITE_ERROR
    )
    assert store.create("github:octo/repo#16", LEASE).status == lease_mod.WRITE_ERROR


def test_a_write_that_cannot_be_read_back_is_not_a_success(ticket, store):
    store.create(REF, LEASE)

    def break_reads():
        ticket.fail_on["list_comments"] = LeaseProviderError("down")

    ticket.after["edit_comment"] = break_reads
    result = store.write(
        REF, dataclasses.replace(LEASE, state="saved"), expect_owner="laptop"
    )
    assert result.status == lease_mod.WRITE_ERROR and result.written and not result.ok


def test_a_lease_that_cannot_be_rendered_is_an_error_and_writes_nothing(ticket, store):
    bad = dataclasses.replace(LEASE, owner="Not A Name")
    assert store.create(REF, bad).status == lease_mod.WRITE_ERROR
    assert ticket.writes == 0


def test_the_newest_valid_comment_that_does_not_parse_makes_ownership_unreadable(
    ticket, store
):
    """An authorized hand broke the ownership comment itself: nothing is guessed
    from it, and no older comment either."""
    made = store.create(REF, LEASE)
    ticket.edit(
        REF,
        made.comment_id,
        github_body("Owner: laptop", "State: on fire"),
        editor="operator",
    )
    read = store.read(REF, full=True)
    assert read.unreadable and read.lease is None and read.reason
    assert read.comment_id == made.comment_id


def test_a_comment_with_no_author_is_never_an_ownership_comment(ticket, store):
    ticket.post(REF, ownership.render(LEASE), "")
    assert store.read(REF, full=True).absent


def test_a_ref_may_be_given_as_text_or_parsed(ticket, store):
    store.create(WorkItemRef.parse(REF), LEASE)
    assert store.read(REF, full=True).found
    with pytest.raises(ValueError):
        store.read("not a ref", full=True)


# -- the store: the cheap read -------------------------------------------------------


def test_a_check_reads_the_known_comment_and_only_what_changed_since(ticket, store):
    for n in range(5):
        ticket.post(REF, f"chatter {n}", "someone")
    store.create(REF, LEASE)
    first = store.read(REF, full=True)
    assert first.full and first.cursor
    ticket.calls.clear()
    again = store.read(
        REF, full=False, known_comment_id=first.comment_id, since=first.cursor
    )
    assert again.found and again.lease == LEASE and not again.full
    assert ticket.calls == [
        ("get_comment", {"ref": REF, "comment_id": first.comment_id}),
        ("list_comments", {"ref": REF, "since": first.cursor}),
    ]
    assert again.cursor >= first.cursor


def test_a_cheap_read_sees_a_take_over_of_the_known_comment(ticket, store):
    created = store.create(REF, LEASE)
    first = store.read(REF, full=True)
    taken = dataclasses.replace(LEASE, owner="desk", changed=T1)
    ticket.edit(REF, created.comment_id, ownership.render(taken))
    again = store.read(
        REF, full=False, known_comment_id=first.comment_id, since=first.cursor
    )
    assert again.owner == "desk" and again.cursor > first.cursor


def test_a_cheap_read_sees_a_second_ownership_comment(ticket, store):
    store.create(REF, LEASE)
    first = store.read(REF, full=True)
    second = ticket.post(
        REF, ownership.render(dataclasses.replace(LEASE, owner="desk")), "operator"
    )
    again = store.read(
        REF, full=False, known_comment_id=first.comment_id, since=first.cursor
    )
    assert again.owner == "desk" and again.comment_id == second.id
    assert [d.comment_id for d in again.duplicates] == [first.comment_id]


@pytest.mark.parametrize("gone", ["deleted", "unmarked", "foreign id"])
def test_a_cheap_read_falls_back_to_a_full_read_when_the_known_comment_is_gone(
    ticket, store, gone
):
    created = store.create(REF, LEASE)
    first = store.read(REF, full=True)
    known = first.comment_id
    if gone == "deleted":
        ticket.delete(REF, created.comment_id)
    elif gone == "unmarked":
        ticket.edit(REF, created.comment_id, "the marker was removed")
    else:
        known = "999999"
    ticket.calls.clear()
    again = store.read(REF, full=False, known_comment_id=known, since=first.cursor)
    assert again.full
    assert ("list_comments", {"ref": REF, "since": ""}) in ticket.calls
    assert again.absent if gone != "foreign id" else again.found


@pytest.mark.parametrize(
    "kwargs",
    [
        {"full": True, "known_comment_id": "1001", "since": T0},
        {"full": False},
        {"full": False, "known_comment_id": "1001"},
        {"full": False, "since": T0},
    ],
)
def test_a_read_is_full_when_asked_or_when_it_has_nothing_to_start_from(
    ticket, store, kwargs
):
    store.create(REF, LEASE)
    ticket.calls.clear()
    assert store.read(REF, **kwargs).full
    assert ticket.calls == [("list_comments", {"ref": REF, "since": ""})]


def test_a_provider_that_cannot_list_by_change_time_is_always_read_in_full():
    ticket = FakeLeaseProvider(name="jira")
    store = LeaseStore(ticket)
    created = store.create(JIRA_REF, LEASE)
    ticket.calls.clear()
    read = store.read(
        JIRA_REF, full=False, known_comment_id=created.comment_id, since=T0
    )
    assert read.found and read.full and read.lease == LEASE
    assert ticket.calls == [("list_comments", {"ref": JIRA_REF, "since": ""})]


def test_the_store_keeps_a_jira_lease_through_create_write_and_read():
    """R4.8: the same rules on a Jira ticket, where each body goes through the
    Jira rendering on its way in."""
    ticket = FakeLeaseProvider(name="jira")
    store = LeaseStore(ticket)
    assert store.create(JIRA_REF, LEASE).ok
    saved = dataclasses.replace(LEASE, state="saved", changed=T1)
    assert store.write(JIRA_REF, saved, expect_owner="laptop").ok
    [comment] = ticket.comments(JIRA_REF)
    assert "<!-- the-loop:agent-comment" not in comment.body
    assert store.read(JIRA_REF, full=True).lease == saved
    # An authorized person's hand-written copy reads with visible sentinels.
    by_hand = dataclasses.replace(LEASE, owner="desk")
    ticket.post(JIRA_REF, ownership.render(by_hand, "jira"), "operator")
    assert store.read(JIRA_REF, full=True).lease == by_hand


# -- the fake itself -----------------------------------------------------------------


def test_two_fakes_on_one_file_are_one_ticket(tmp_path):
    path = tmp_path / "tickets" / "ticket.json"
    alpha = LeaseStore(FakeLeaseProvider(path=path))
    beta = LeaseStore(FakeLeaseProvider(path=path))
    assert alpha.create(REF, dataclasses.replace(LEASE, owner="alpha")).ok
    assert beta.read(REF, full=True).owner == "alpha"
    taken = dataclasses.replace(LEASE, owner="beta", changed=T1)
    assert beta.write(REF, taken, expect_owner="alpha").ok
    read = alpha.read(REF, full=True)
    assert read.owner == "beta" and read.duplicates == ()
    assert len(json.loads(path.read_text())["threads"][REF]) == 1


# -- the store on GitHub ----------------------------------------------------------------

CONFIG = {"routing": {"authorizedUsers": ["operator", {"jira": "5b10-ann"}]}}


@pytest.fixture
def github():
    return FakeGitHubClient(viewer="the-loop-bot")


def test_the_github_provider_keeps_the_lease_in_one_issue_comment(github):
    store = LeaseStore(GitHubLeaseProvider(CONFIG, client=github))
    created = store.create(REF, LEASE)
    assert created.ok and created.comment_id.isdigit()
    saved = dataclasses.replace(LEASE, state="saved", changed=T1)
    assert store.write(REF, saved, expect_owner="laptop").ok
    assert github.calls_to.count("create_comment") == 1
    assert github.calls_to.count("edit_comment") == 1
    read = store.read(REF, full=True)
    assert read.lease == saved and read.comment_id == created.comment_id
    assert github.banner_comments[created.comment_id]["body"] == ownership.render(saved)


def test_the_github_provider_checks_cheaply_with_since(github):
    store = LeaseStore(GitHubLeaseProvider(CONFIG, client=github))
    store.create(REF, LEASE)
    first = store.read(REF, full=True)
    github.calls.clear()
    again = store.read(
        REF, full=False, known_comment_id=first.comment_id, since=first.cursor
    )
    assert again.found and not again.full
    assert [(name, kw.get("since")) for name, kw in github.calls] == [
        ("get_issue_comment", None),
        ("list_issue_comments_rest", first.cursor),
    ]


def test_the_github_provider_trusts_its_own_login_and_the_allow_list(github):
    provider = GitHubLeaseProvider(CONFIG, client=github)
    ITEM = WorkItemRef.parse(REF)
    assert provider.is_trusted_author(ITEM, "the-loop-bot")
    assert provider.is_trusted_author(ITEM, "operator")
    assert not provider.is_trusted_author(ITEM, "mallory")
    assert not provider.is_trusted_author(ITEM, "")
    assert not provider.is_trusted_author(ITEM, "5b10-ann")  # a Jira id is not a login


def test_a_known_comment_on_another_issue_is_not_this_items_comment(github):
    provider = GitHubLeaseProvider(CONFIG, client=github)
    other = provider.create_comment(WorkItemRef.parse("github:octo/repo#99"), "x")
    assert provider.get_comment(WorkItemRef.parse(REF), other) is None
    assert provider.get_comment(WorkItemRef.parse(REF), "not-a-number") is None


def test_a_github_failure_is_an_unreadable_lease(github):
    store = LeaseStore(GitHubLeaseProvider(CONFIG, client=github))
    store.create(REF, LEASE)
    github.fail = http_error(502, "Bad Gateway")
    read = store.read(REF, full=True)
    assert read.unreadable and "Bad Gateway" in read.reason
    assert (
        store.write(REF, LEASE, expect_owner="laptop").status == lease_mod.WRITE_ERROR
    )


def test_the_github_provider_refuses_a_ref_from_another_provider(github):
    provider = GitHubLeaseProvider(CONFIG, client=github)
    with pytest.raises(LeaseProviderError):
        provider.list_comments(WorkItemRef.parse(JIRA_REF))


# -- the store on Jira -------------------------------------------------------------------

JIRA_CONFIG = {**cloud_config(), **CONFIG}


class RenderingJira(FakeJiraClient):
    """``FakeJiraClient`` keeps the Markdown it is handed. The real client sends
    it through the Jira rendering and reads it back, which is what the lease's
    Jira form is written for — so this double does the same."""

    def add_comment(self, key, markdown):
        return super().add_comment(key, from_jira(to_jira(markdown, "3")))

    def edit_comment(self, key, comment_id, markdown):
        super().edit_comment(key, comment_id, from_jira(to_jira(markdown, "3")))


@pytest.fixture
def jira():
    return RenderingJira()


def test_the_jira_provider_keeps_the_lease_in_one_jira_comment(jira):
    store = LeaseStore(JiraLeaseProvider(JIRA_CONFIG, client=jira))
    created = store.create(JIRA_REF, LEASE)
    assert created.ok
    saved = dataclasses.replace(LEASE, state="saved", changed=T1)
    assert store.write(JIRA_REF, saved, expect_owner="laptop").ok
    assert jira.calls_to().count("add_comment") == 1
    assert jira.calls_to().count("edit_comment") == 1
    [comment] = jira.comment_table["PROJ-7"]
    assert comment.id == created.comment_id
    assert comment.body_md == from_jira(to_jira(ownership.render(saved, "jira"), "3"))
    read = store.read(JIRA_REF, full=True)
    assert read.lease == saved and read.full


def test_the_jira_provider_trusts_its_own_account_and_the_jira_allow_list(jira):
    provider = JiraLeaseProvider(JIRA_CONFIG, client=jira)
    ITEM = WorkItemRef.parse(JIRA_REF)
    assert not provider.supports_since
    assert provider.is_trusted_author(ITEM, jira.account_id)
    assert provider.is_trusted_author(ITEM, "5b10-ann")
    assert not provider.is_trusted_author(
        ITEM, "operator"
    )  # a GitHub login is not a Jira id
    assert not provider.is_trusted_author(ITEM, "")


def test_a_jira_failure_is_an_unreadable_lease(jira):
    store = LeaseStore(JiraLeaseProvider(JIRA_CONFIG, client=jira))
    jira.fail = JiraApiError("Service Unavailable", status=503)
    assert store.read(JIRA_REF, full=True).unreadable
    assert store.create(JIRA_REF, LEASE).status == lease_mod.WRITE_ERROR


def test_a_jira_ref_this_deployment_cannot_place_is_unreadable(jira):
    store = LeaseStore(JiraLeaseProvider(JIRA_CONFIG, client=jira))
    read = store.read("jira:other.atlassian.net/PROJ-7", full=True)
    assert read.unreadable and jira.calls == []


def test_store_for_picks_the_provider_from_the_ref(github, jira):
    on_github = store_for(REF, CONFIG, github_client=github)
    on_jira = store_for(JIRA_REF, JIRA_CONFIG, jira_client=jira)
    assert isinstance(on_github.provider, GitHubLeaseProvider)
    assert isinstance(on_jira.provider, JiraLeaseProvider)
    assert on_github.create(REF, LEASE).ok and on_jira.create(JIRA_REF, LEASE).ok


def test_every_provider_call_is_bounded_by_a_timeout():
    """A provider is built on a client with a request timeout: the caller's, or
    thirty seconds."""
    assert GitHubLeaseProvider(CONFIG, timeout=5).client.timeout == 5
    assert GitHubLeaseProvider(CONFIG).client.timeout == 30
    assert JiraLeaseProvider(JIRA_CONFIG, timeout=5).client.timeout == 5
    assert JiraLeaseProvider(JIRA_CONFIG).client.timeout == 30
