"""The GitHub operations the quiz banner needs (issue-557, task 9) — unit level.

`pull-people`, `set-pull-body`, `create-comment`, `get-comment` and
`edit-comment`: what each asks GitHub for, what it returns, and that Jira
refuses all five.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import pytest

from the_loop.ghapi import GitHubApiError, GitHubClient
from the_loop.graph.integrations import OperationUnsupported
from the_loop.graph.integrations.github import GitHubProvider

REF = "github:octo/repo#42"


class RestClient(GitHubClient):
    """The real client with its two HTTP seams answered from memory."""

    def __init__(self, answers: Optional[Dict[Tuple[str, str], Any]] = None):
        super().__init__()
        self.answers = answers or {}
        self.calls: List[Tuple[str, str, Any]] = []
        self.pages: Dict[str, List[Dict[str, Any]]] = {}

    def rest(self, method, path, payload=None, host=""):
        self.calls.append((method, path, payload))
        return self.answers.get((method, path), {})

    def rest_pages(self, path, params=None, host=""):
        self.calls.append(("PAGES", path, None))
        return self.pages.get(path, [])


def _pull(**extra: Any) -> Dict[str, Any]:
    return {
        "number": 42,
        "state": "open",
        "user": {"login": "the-operator"},
        "body": "## The short version\n\ntext",
        "requested_reviewers": [{"login": "reviewer-a"}, {"login": "reviewer-b"}],
        "requested_teams": [{"slug": "platform"}],
        **extra,
    }


def test_pull_people_names_the_author_the_requested_and_the_reviewed():
    gh = RestClient({("GET", "/repos/octo/repo/pulls/42"): _pull()})
    gh.pages["/repos/octo/repo/pulls/42/reviews"] = [
        {"user": {"login": "reviewer-c"}, "state": "APPROVED", "body": ""},
        {"user": {"login": "reviewer-c"}, "state": "COMMENTED", "body": "again"},
        {"user": {"login": "drafting"}, "state": "PENDING", "body": "wip"},
        {"user": None, "state": "APPROVED", "body": "ghost"},
    ]
    people = GitHubProvider(client=gh).call("pull-people", ref=REF)
    assert people == {
        "author": "the-operator",
        "body": "## The short version\n\ntext",
        "state": "open",
        # a team is not a person; a pending draft and a deleted account are nobody
        "requested": ["reviewer-a", "reviewer-b"],
        "reviewed": ["reviewer-c"],
    }


def test_an_approval_without_text_still_counts_as_a_review():
    """R8.3 — GitHub drops a reviewer from `requested` once they review; an
    empty-bodied approval must keep their row."""
    gh = RestClient(
        {("GET", "/repos/octo/repo/pulls/42"): _pull(requested_reviewers=[])}
    )
    gh.pages["/repos/octo/repo/pulls/42/reviews"] = [
        {"user": {"login": "reviewer-a"}, "state": "APPROVED", "body": ""}
    ]
    people = GitHubProvider(client=gh).call("pull-people", ref=REF)
    assert people["requested"] == [] and people["reviewed"] == ["reviewer-a"]


def test_set_pull_body_patches_only_the_body():
    gh = RestClient()
    assert GitHubProvider(client=gh).call("set-pull-body", ref=REF, body="new") == {
        "result": "ok"
    }
    assert gh.calls == [("PATCH", "/repos/octo/repo/pulls/42", {"body": "new"})]


def test_create_comment_returns_the_id_to_edit_later():
    gh = RestClient(
        {
            ("POST", "/repos/octo/repo/issues/42/comments"): {
                "id": 9001,
                "html_url": "https://github.com/octo/repo/pull/42#issuecomment-9001",
            }
        }
    )
    made = GitHubProvider(client=gh).call("create-comment", ref=REF, body="table")
    assert made == {
        "id": "9001",
        "url": "https://github.com/octo/repo/pull/42#issuecomment-9001",
    }
    assert gh.calls == [
        ("POST", "/repos/octo/repo/issues/42/comments", {"body": "table"})
    ]


def test_get_comment_says_who_wrote_it_and_where_it_sits():
    gh = RestClient(
        {
            ("GET", "/repos/octo/repo/issues/comments/9001"): {
                "user": {"login": "reviewer-a"},
                "body": "the-loop quiz-taken",
                "issue_url": "https://api.github.com/repos/octo/repo/issues/42",
            }
        }
    )
    got = GitHubProvider(client=gh).call("get-comment", ref=REF, id="9001")
    assert got == {
        "author": "reviewer-a",
        "body": "the-loop quiz-taken",
        "number": "42",
    }


def test_edit_comment_patches_that_comment():
    gh = RestClient()
    GitHubProvider(client=gh).call("edit-comment", ref=REF, id=9001, body="table 2")
    assert gh.calls == [
        ("PATCH", "/repos/octo/repo/issues/comments/9001", {"body": "table 2"})
    ]


@pytest.mark.parametrize("bad", ["../../pulls/1", "9001/../../", "abc", "-4", ""])
def test_a_comment_id_that_is_not_a_number_never_reaches_a_url(bad):
    """The id comes from a webhook payload: it is refused before any request."""
    gh = RestClient()
    with pytest.raises(GitHubApiError):
        gh.get_comment("octo", "repo", bad)
    with pytest.raises(GitHubApiError):
        gh.edit_comment("octo", "repo", bad, "x")
    assert gh.calls == []


def test_jira_refuses_every_pull_request_operation():
    from the_loop.graph.integrations.jira import _PULL_REQUEST_OPERATIONS, JiraProvider

    provider = JiraProvider.__new__(JiraProvider)
    for op in sorted(_PULL_REQUEST_OPERATIONS):
        with pytest.raises(OperationUnsupported):
            provider.call(op, ref="jira:acme/OPS-1")
