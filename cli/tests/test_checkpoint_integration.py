"""Integration tests: ``checkpoint save``, ``resume`` and ``show`` (issue-566).

Feature: A work item moves between instances through its ticket and its git remote
Requirement: docs/specs/issue-566/requirements.md

Each scenario builds its "machines" with :func:`checkpoint_instances.make_instance`:
a state root with a session registry, real git checkouts cloned from one bare
remote in ``tmp_path``, and a tmux double. The instances share one in-memory
ticket (:class:`checkpoint_fakes.FakeLeaseProvider`). Nothing reaches the network.
"""

import json
import os

import pytest

from checkpoint_fakes import FakeLeaseProvider
from checkpoint_instances import (
    commit_file,
    git,
    isolate_git,
    make_instance,
    make_remote,
    tree_bytes,
)
from the_loop import checkpoint_git, ownership, ownership_local
from the_loop.core import checkpoint
from the_loop.ownership import STATE_SAVED, STATE_WORKING, Checkout, Lease
from the_loop.runner import SESSION_DEAD

REF = "github:octo/repo#15"
PR_REF = "github:octo/repo#17"
BRANCH = "the-loop/issue-15"
PR_BRANCH = "the-loop/issue-15-impl"
CHANGED = "2026-12-07T18:02:11Z"


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch, tmp_path):
    isolate_git(monkeypatch, tmp_path)


@pytest.fixture
def provider():
    return FakeLeaseProvider()


@pytest.fixture
def remote(tmp_path):
    return make_remote(tmp_path)


def lease_body(owner, state, *checkouts):
    return ownership.render(Lease(owner, state, CHANGED, tuple(checkouts)))


def git_facts(checkout):
    """What "no branch changed" compares: every ref, the head and the worktree."""
    return (
        git(checkout, "for-each-ref", "--format=%(refname) %(objectname)"),
        git(checkout, "rev-parse", "HEAD"),
        git(checkout, "status", "--porcelain=v1", "--untracked-files=all"),
    )


def test_show_reports_the_lease_and_the_local_state_and_changes_nothing(
    tmp_path, provider, remote
):
    """
    Scenario: show reports the lease and the local state and changes nothing
      Given instance "laptop" owns the work item and its ownership comment names
        the work item's checkout and the checkout of one pull request
      And "laptop" holds a running session on a checkout whose head is a pushed
        checkpoint commit, with one file changed since
      And "laptop" holds a pull request session whose process is gone, on a
        checkout with one commit that is not pushed
      And a second, older ownership comment by an authorized user names "desktop"
      When `checkpoint show` runs on "laptop"
      Then it reports the owner, the state, the time of the last change and each
        checkout's repository and branch as the comment holds them
      And it reports the duplicate ownership comment
      And it reports each session and whether it is running
      And it reports for each local checkout whether it has changes that are not
        pushed and whether its branch head is a checkpoint commit
      And it says that `resume` would proceed here
      And the same facts are one JSON document
      And no comment, no file, no session and no branch has changed

    Requirement: R8.1, R8.2, R8.3, R8.4, R8.5, R3.8, and the fail-closed rule for
    two valid ownership comments.
    """
    laptop = make_instance(tmp_path, "laptop", remote, provider)

    # Given: the work item's checkout, saved once and written to since.
    work = laptop.checkout(BRANCH)
    (work / "notes.txt").write_text("unfinished\n", encoding="utf-8")
    checkpoint_git.checkpoint_commit(
        work,
        work_item_ref=REF,
        instance="laptop",
        message_subject=f"the-loop checkpoint: unfinished work on {REF}",
    )
    git(work, "push", "-q", "origin", BRANCH)
    (work / "notes.txt").write_text("unfinished, and more\n", encoding="utf-8")
    laptop.start(REF, work)

    # Given: the pull request's checkout, one ordinary commit ahead of the remote.
    pr_work = laptop.checkout(PR_BRANCH)
    commit_file(pr_work, "impl.py", "print('hi')\n", "implement")
    pr_session = laptop.start_pull_request(REF, PR_REF, pr_work)
    laptop.runner.states[pr_session.tmux_target] = SESSION_DEAD

    # Given: the ticket — an older comment naming "desktop", and the newest one.
    stale = provider.post(
        REF, lease_body("desktop", STATE_SAVED), "operator", at="2026-12-07T17:00:00Z"
    )
    current = provider.post(
        REF,
        lease_body(
            "laptop",
            STATE_WORKING,
            Checkout.work_item("octo/repo", BRANCH),
            Checkout.pull_request(17, "octo/repo", PR_BRANCH),
        ),
        provider.viewer,
        at="2026-12-07T18:02:11Z",
    )
    ownership_local.mark_owner(
        laptop.config,
        REF,
        owner="laptop",
        lease_state=STATE_WORKING,
        comment_id=current.id,
    )

    comments_before = provider.comments(REF)
    git_before = (git_facts(work), git_facts(pr_work))
    # A tracked file whose time changed and whose content did not: a plain
    # `git status` would now rewrite the index to note it, and that is a file.
    os.utime(work / "README.md", (1_700_000_000, 1_700_000_000))
    files_before = tree_bytes(laptop.root)
    remote_before = tree_bytes(remote)
    state_file_before = laptop.state_file(REF).read_bytes()

    # When
    report = checkpoint.show(
        REF, config=laptop.config, store=laptop.store, runner=laptop.runner
    )
    document = report.to_dict()
    text = checkpoint.render_show(report)

    # Then: the lease, as the comment holds it (R8.1).
    assert document["workItem"] == REF
    assert document["instance"] == "laptop"
    assert document["lease"] == {
        "status": "found",
        "owner": "laptop",
        "state": "working",
        "changed": CHANGED,
        "checkouts": [
            {"label": "work item", "repository": "octo/repo", "branch": BRANCH},
            {"label": "PR #17", "repository": "octo/repo", "branch": PR_BRANCH},
        ],
        "commentId": current.id,
        "commentUrl": current.url,
        "reason": "",
        "duplicates": [
            {
                "commentId": stale.id,
                "commentUrl": stale.url,
                "author": "operator",
                "updated": "2026-12-07T17:00:00Z",
                "readable": True,
                "owner": "desktop",
                "state": "saved",
                "changed": CHANGED,
            }
        ],
    }

    # Then: this instance's standing, sessions and checkouts (R8.2, R3.8).
    local = document["local"]
    assert local["standing"] == "owner"
    assert [
        (s["ref"], s["label"], s["status"], s["process"], s["running"])
        for s in local["sessions"]
    ] == [
        (REF, "work item", "active", "live", True),
        (PR_REF, "PR #17", "active", "dead", False),
    ]
    assert [
        (
            c["label"],
            c["path"],
            c["repository"],
            c["branch"],
            c["dirty"],
            c["ahead"],
            c["unpushed"],
            c["headIsCheckpoint"],
        )
        for c in local["checkouts"]
    ] == [
        ("work item", str(work), "octo/repo", BRANCH, True, 0, True, True),
        ("PR #17", str(pr_work), "octo/repo", PR_BRANCH, False, 1, True, False),
    ]

    # Then: what resume would do here (R8.3).
    assert document["resume"]["decision"] == "proceed"
    assert document["resume"]["alreadyOwner"] is True
    assert document["resume"]["takeOver"] is False

    # Then: one JSON document (R8.5), and a text that states the same facts.
    assert json.loads(json.dumps(document)) == document
    for fact in ("laptop", "working", CHANGED, BRANCH, PR_BRANCH, stale.id, "desktop"):
        assert fact in text

    # Then: nothing changed (R8.4) — no comment, no file, no session, no branch.
    assert provider.writes == 0
    assert provider.comments(REF) == comments_before
    assert laptop.state_file(REF).read_bytes() == state_file_before
    files_after = tree_bytes(laptop.root)
    assert sorted(files_after) == sorted(files_before)
    assert [n for n in files_before if files_after[n] != files_before[n]] == []
    assert tree_bytes(remote) == remote_before
    assert (git_facts(work), git_facts(pr_work)) == git_before


def test_show_on_an_instance_that_has_never_seen_the_item(tmp_path, provider, remote):
    """
    Scenario: show on another instance says whether resume needs a take-over
      Given the ownership comment names "laptop" in the state "working"
      And instance "desktop" holds nothing for the work item
      When `checkpoint show` runs on "desktop"
      Then it reports no session and no checkout there
      And it says that `resume` requires a take-over
      And it creates no state file on "desktop"

    Requirement: R8.2, R8.3, R8.4
    """
    desktop = make_instance(tmp_path, "desktop", remote, provider)
    provider.post(
        REF,
        lease_body("laptop", STATE_WORKING, Checkout.work_item("octo/repo", BRANCH)),
        provider.viewer,
    )

    report = checkpoint.show(
        REF, config=desktop.config, store=desktop.store, runner=desktop.runner
    )
    document = report.to_dict()

    assert document["local"] == {
        "standing": "unknown",
        "owner": "",
        "leaseState": "",
        "commentId": "",
        "checkedAt": "",
        "changedAt": "",
        "sessions": [],
        "checkouts": [],
    }
    assert document["resume"]["decision"] == "needs-take-over"
    assert document["resume"]["previousOwner"] == "laptop"
    assert document["resume"]["previousOwnerWorking"] is True
    assert "--take-over" in checkpoint.render_show(report)
    assert provider.writes == 0
    assert tree_bytes(desktop.root) == {}
    assert desktop.runner.probes == []


def test_show_with_a_ticket_that_cannot_be_read(tmp_path, provider, remote):
    """
    Scenario: show reports a lease it cannot read and still reports the local state
      Given instance "laptop" holds a session for the work item
      And the ticket system does not answer
      When `checkpoint show` runs on "laptop"
      Then it reports the lease as unreadable, with the reason
      And it says that `resume` would fail
      And it still reports the local session and checkout

    Requirement: R4.9, R8.2, R8.3
    """
    laptop = make_instance(tmp_path, "laptop", remote, provider)
    work = laptop.checkout(BRANCH)
    laptop.start(REF, work)
    provider.fail = RuntimeError("503 from the tracker")

    report = checkpoint.show(
        REF, config=laptop.config, store=laptop.store, runner=laptop.runner
    )
    document = report.to_dict()

    assert document["lease"]["status"] == "unreadable"
    assert "503 from the tracker" in document["lease"]["reason"]
    assert document["resume"]["decision"] == "unreadable"
    assert [s["running"] for s in document["local"]["sessions"]] == [True]
    assert [c["unpushed"] for c in document["local"]["checkouts"]] == [False]
    assert "503 from the tracker" in checkpoint.render_show(report)


def test_local_checkouts_are_the_item_and_each_pull_request_with_a_session(
    tmp_path, provider, remote
):
    """
    Scenario: the item's local checkouts come from this instance's session records
      Given instance "laptop" holds a session for the work item
      And a session for one of its pull requests on a checkout of its own
      And a second pull request that shares the work item's checkout
      When the item's local checkouts are resolved
      Then there is one for the work item and one for the first pull request
      And a checkout whose directory is gone is listed with no branch

    Requirement: R2.4, R8.2
    """
    laptop = make_instance(tmp_path, "laptop", remote, provider)
    work = laptop.checkout(BRANCH)
    pr_work = laptop.checkout(PR_BRANCH)
    laptop.start(REF, work)
    laptop.start_pull_request(REF, PR_REF, pr_work)
    laptop.start_pull_request(REF, "github:octo/repo#18", work)

    found = checkpoint.local_checkouts(REF, config=laptop.config)

    assert found == [
        checkpoint.LocalCheckout("work item", str(work), "octo/repo", BRANCH),
        checkpoint.LocalCheckout("PR #17", str(pr_work), "octo/repo", PR_BRANCH),
    ]
    assert tuple(found[0]) == ("work item", str(work), "octo/repo", BRANCH)

    gone = make_instance(tmp_path, "desktop", remote, provider)
    gone.start(REF, tmp_path / "no-such-checkout")
    assert checkpoint.local_checkouts(REF, config=gone.config) == [
        checkpoint.LocalCheckout(
            "work item", str(tmp_path / "no-such-checkout"), "octo/repo", ""
        )
    ]
    assert checkpoint.local_checkouts("github:octo/repo#99", config=gone.config) == []
