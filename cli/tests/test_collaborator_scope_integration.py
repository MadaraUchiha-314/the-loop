"""A collaborator grant reaches the pull requests its work item delivers (issue-560).

A real :class:`Dispatcher` — so a real roster, session registry and graph
coupling — over a checkout under ``tmp_path`` that holds a real
``work-item-state.json``. The checkout is a ``git init`` with the work item's own
``origin``, because the coupling refuses a foreign checkout (issue-113 A6). The
dispatcher's ``handle`` is replaced by a recorder where a test is about what the
poller hands on, so nothing is spawned.

Requirement: docs/specs/issue-560/bugfix.md
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from conftest import FakeTmux
from test_poller import LABEL, FakeProvider, _comment, make_poller
from test_routing import make_dispatcher
from the_loop.poller import PollState, WorkItem
from the_loop.sessions import Session, WorkItemRef
from the_loop.workitem import WorkItemStore

W = "github:acme/hub#764"
PR_ELSEWHERE = "github:acme/service#281"


def _checkout(root: Path, item: str = "issue-764", slug: str = "acme/hub") -> Path:
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "remote",
            "add",
            "origin",
            f"https://github.com/{slug}.git",
        ],
        check=True,
    )
    (root / "docs" / "specs" / item).mkdir(parents=True)
    return root


def _running_work_item(tmp_path, ref: str = W, name: str = "hub"):
    """A dispatcher with one live work item whose checkout is under ``tmp_path``."""
    registry, dispatcher = make_dispatcher(
        tmp_path, FakeTmux(), authorized_users=["octocat"]
    )
    item = WorkItemRef.parse(ref)
    cwd = _checkout(
        tmp_path / name, f"issue-{item.number}", f"{item.owner}/{item.repo}"
    )
    registry.register(Session(item, "claude", "sess-1", str(cwd)))
    handed_on = []
    dispatcher.handle = handed_on.append
    return registry, dispatcher, handed_on


def _link(dispatcher, registry, pr: str, work_item: str = W) -> None:
    """What `the-loop sessions link-pr` does: the registry binding and the state row."""
    owner, pull = WorkItemRef.parse(work_item), WorkItemRef.parse(pr)
    registry.link_pull_request(owner, pull)
    record = registry.find_by_work_item(owner)
    dispatcher.graphlink.on_pr_linked(owner, pull, record.cwd)


def _pull_request(ref: str) -> WorkItem:
    parsed = WorkItemRef.parse(ref)
    return WorkItem(
        "github",
        parsed.owner,
        parsed.repo,
        parsed.number,
        "pull-request",
        author="octocat",
        labels=[LABEL],
    )


def _poll(tmp_path, registry, dispatcher, provider, baseline=()):
    state = PollState(WorkItemStore(tmp_path / "portable"))
    for ref in baseline:
        owner = registry.record_owning(ref)
        if owner is not None and owner.work_item.ref != ref:
            state.own(ref, owner.work_item.ref)
        state.baseline_comments(ref, [], "t")
    poller = make_poller(provider, registry, dispatcher, state, authorized=("octocat",))
    return poller, state


def test_a_collaborators_comment_on_a_cross_repository_pull_request_is_forwarded(
    tmp_path,
):
    """
    Feature: a collaborator grant reaches the pull requests its work item delivers
      Scenario: a collaborator's comment on a cross-repository pull request is forwarded
        Given work item acme/hub#764 is running and dana is a collaborator on it
        And the-loop linked acme/service#281, whose head branch is loop/issue-764-service
        And the pull request carries no closing reference
        When dana comments on acme/service#281
        Then the comment is forwarded

    Requirement: docs/specs/issue-560/bugfix.md R1.1, R1.5
    """
    registry, dispatcher, handed_on = _running_work_item(tmp_path)
    _link(dispatcher, registry, PR_ELSEWHERE)
    dispatcher.collaborator_store.add(W, "dana", actor="octocat")
    provider = FakeProvider(
        items=[_pull_request(PR_ELSEWHERE)],
        comments={281: [_comment("IC_dana", "the retry is per host", author="dana")]},
        # What the router derives from this pull request's own metadata: the
        # `issue-764` branch convention, resolved in the PR's own repository.
        linked={PR_ELSEWHERE: ["github:acme/service#764"]},
    )
    poller, _ = _poll(tmp_path, registry, dispatcher, provider, [PR_ELSEWHERE])

    summary = poller.poll_once()

    assert [e.delivery_id for e in handed_on] == ["comment-IC_dana"]
    assert summary.comments_forwarded == 1
