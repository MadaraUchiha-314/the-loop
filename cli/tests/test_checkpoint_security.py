"""Abuse cases and fail-closed rules of checkpoint save / resume (issue-566, T8).

Feature: A ticket comment cannot move a work item to another instance by itself
Requirement: docs/specs/issue-566/requirements.md#security-considerations

One negative test per abuse case in ``design.md`` § Security design, named after
it, and one per fail-closed rule. Each task of issue-566 appends its own cases
here.
"""

from __future__ import annotations

import dataclasses

import pytest
from checkpoint_fakes import FakeLeaseProvider

from the_loop import ownership
from the_loop.core.lease import LeaseStore
from the_loop.ownership import Checkout, Lease

REF = "github:octo/repo#15"
JIRA_REF = "jira:acme.atlassian.net/PROJ-7"

LEASE = Lease(
    owner="laptop",
    state="working",
    changed="2026-12-07T18:02:11Z",
    checkouts=(Checkout.work_item("octo/repo", "the-loop/issue-15"),),
)
STOLEN = dataclasses.replace(
    LEASE,
    owner="mallory-box",
    changed="2026-12-07T23:59:59Z",
    checkouts=(Checkout.work_item("mallory/fork", "payload"),),
)


# -- abuse case 1 --------------------------------------------------------------------


@pytest.mark.parametrize("provider,ref", [("github", REF), ("jira", JIRA_REF)])
def test_abuse_case_1_a_marked_comment_by_an_unauthorized_user_does_not_change_the_owner(
    provider, ref
):
    """
    Feature: A ticket comment cannot move a work item to another instance by itself
    Scenario: abuse case 1 — an unauthorized user posts a newer comment with the ownership marker
      Given a work item owned by the instance `laptop`
      When a user who is not authorized posts a newer comment that carries the ownership marker and names another owner and another repository
      Then a full read still names `laptop` and its checkouts
      And a check that reads only what changed still names `laptop`
      And the comment is not reported as a duplicate
    Requirement: docs/specs/issue-566/requirements.md#security-considerations (abuse case 1), R4.7
    """
    ticket = FakeLeaseProvider(name=provider, supports_since=True)
    store = LeaseStore(ticket)
    store.create(ref, LEASE)
    first = store.read(ref, full=True)

    ticket.post(ref, ownership.render(STOLEN, provider), "mallory")

    full = store.read(ref, full=True)
    assert full.found and full.lease == LEASE and full.duplicates == ()
    cheap = store.read(
        ref, full=False, known_comment_id=first.comment_id, since=first.cursor
    )
    assert cheap.found and cheap.lease == LEASE and cheap.duplicates == ()
    assert cheap.comment_id == first.comment_id


def test_abuse_case_1_a_comment_that_claims_the_loop_wrote_it_is_judged_by_its_author():
    """
    Feature: A ticket comment cannot move a work item to another instance by itself
    Scenario: abuse case 1 — the comment's text says the-loop wrote it
      Given a ticket with no ownership comment
      When an unauthorized user posts a comment that carries both of the-loop's markers and its attribution line
      Then the ticket still reads as having no ownership comment
      And a write that expects that comment's owner edits nothing
    Requirement: docs/specs/issue-566/requirements.md#security-considerations (abuse case 1)
    """
    ticket = FakeLeaseProvider()
    store = LeaseStore(ticket)
    forged = ticket.post(REF, ownership.render(STOLEN), "mallory")

    assert store.read(REF, full=True).absent
    result = store.write(REF, LEASE, expect_owner="mallory-box")
    assert not result.ok and not result.written
    assert ticket.comments(REF) == [forged]


def test_abuse_case_1_only_the_author_of_a_comment_counts_not_who_it_names():
    """
    Feature: A ticket comment cannot move a work item to another instance by itself
    Scenario: abuse case 1 — an unauthorized user's own comment is the only marked one changed
      Given a work item owned by `laptop`, known to this instance by its comment
      When the unauthorized user's marked comment is the comment this instance is told to look at
      Then the read falls back to a full read and names `laptop`
    Requirement: docs/specs/issue-566/requirements.md#security-considerations (abuse case 1)
    """
    ticket = FakeLeaseProvider()
    store = LeaseStore(ticket)
    store.create(REF, LEASE)
    first = store.read(REF, full=True)
    forged = ticket.post(REF, ownership.render(STOLEN), "mallory")

    read = store.read(REF, full=False, known_comment_id=forged.id, since=first.cursor)
    assert read.full and read.lease == LEASE and read.comment_id == first.comment_id


# -- fail closed: two valid comments ---------------------------------------------------


def test_fail_closed_of_two_valid_comments_the_newer_wins_and_the_other_is_reported():
    """
    Feature: A ticket comment cannot move a work item to another instance by itself
    Scenario: two valid ownership comments
      Given the-loop's ownership comment naming `laptop`
      And a later ownership comment by an authorized user naming `desk`
      When ownership is read
      Then the owner is `desk`, from the most recently updated comment
      And the older comment is reported as a duplicate, with its owner
      When the older comment is then edited
      Then it is the most recently updated one, and the owner is `laptop` again
    Requirement: docs/specs/issue-566/requirements.md#requirement-4 (R4.7)
    """
    ticket = FakeLeaseProvider()
    store = LeaseStore(ticket)
    own = store.create(REF, LEASE)
    desk = dataclasses.replace(LEASE, owner="desk")
    by_hand = ticket.post(REF, ownership.render(desk), "operator")

    read = store.read(REF, full=True)
    assert read.found and read.owner == "desk" and read.comment_id == by_hand.id
    [duplicate] = read.duplicates
    assert duplicate.comment_id == own.comment_id
    assert duplicate.lease == LEASE and duplicate.author == "the-loop-bot"

    ticket.edit(REF, own.comment_id, ownership.render(LEASE))
    again = store.read(REF, full=True)
    assert again.owner == "laptop" and again.comment_id == own.comment_id
    assert [d.comment_id for d in again.duplicates] == [by_hand.id]


def test_fail_closed_a_write_edits_the_winning_comment_and_keeps_reporting_the_other():
    """
    Feature: A ticket comment cannot move a work item to another instance by itself
    Scenario: a write when two valid ownership comments exist
      Given two valid ownership comments, the newer naming `desk`
      When `desk` writes the lease
      Then the newer comment is edited in place and no third comment is posted
      And the result still reports the duplicate
    Requirement: docs/specs/issue-566/requirements.md#requirement-4 (R4.4, R4.7)
    """
    ticket = FakeLeaseProvider()
    store = LeaseStore(ticket)
    own = store.create(REF, LEASE)
    desk = dataclasses.replace(LEASE, owner="desk")
    by_hand = ticket.post(REF, ownership.render(desk), "operator")

    saved = dataclasses.replace(desk, state="saved")
    result = store.write(REF, saved, expect_owner="desk")
    assert result.ok and result.comment_id == by_hand.id
    assert len(ticket.comments(REF)) == 2
    assert result.read is not None
    assert [d.comment_id for d in result.read.duplicates] == [own.comment_id]


# --- abuse cases 4 and 6: checkpoint git -----------------------------------

import subprocess  # noqa: E402

from the_loop import checkpoint_git  # noqa: E402


def _cg_git(cwd, *args):
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=30
    )
    assert proc.returncode == 0, f"git {args}: {proc.stderr}"
    return proc.stdout.strip()


def _cg_checkout(tmp_path, monkeypatch):
    """A clone of a local bare repository, on ``main`` with one pushed commit."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-global-config"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(tmp_path / "no-system-config"))
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    for argv in (
        ["git", "init", "-q", "--bare", "-b", "main", str(remote)],
        ["git", "clone", "-q", str(remote), str(work)],
    ):
        subprocess.run(argv, check=True, capture_output=True, timeout=30)
    _cg_git(work, "config", "user.name", "Test Operator")
    _cg_git(work, "config", "user.email", "operator@example.invalid")
    _cg_git(work, "config", "commit.gpgsign", "false")
    _cg_git(work, "checkout", "-q", "-B", "main")
    (work / "tracked.txt").write_text("one\n", encoding="utf-8")
    _cg_git(work, "add", "--", "tracked.txt")
    _cg_git(work, "commit", "-q", "-m", "initial")
    _cg_git(work, "push", "-q", "origin", "main")
    return work


@pytest.mark.parametrize(
    "name",
    [
        "--upload-pack=touch pwned",
        "-f",
        "main..other",
        "main other",
        "main\nother",
        "main\x07",
        "main@{1}",
        "main.lock",
        "refs/heads/~main",
        "main:other",
        "",
    ],
)
def test_abuse_case_4_a_bad_ref_name_never_reaches_a_git_command(
    name, tmp_path, monkeypatch
):
    """Abuse case 4: a ref name with bad characters or a leading ``-``.

    The name is refused by every operation that takes one, and no git command
    is started with it — or at all.
    """
    work = _cg_checkout(tmp_path, monkeypatch)
    started = []

    def spy(argv, *args, **kwargs):
        started.append(list(argv))
        raise AssertionError(f"git was run: {argv}")

    monkeypatch.setattr(checkpoint_git.subprocess, "run", spy)

    with pytest.raises(checkpoint_git.InvalidRefNameError):
        checkpoint_git.validate_ref_name(name)
    with pytest.raises(checkpoint_git.InvalidRefNameError):
        checkpoint_git.remote_branch_exists(work, name)
    with pytest.raises(checkpoint_git.InvalidRefNameError):
        checkpoint_git.remote_branch_exists("https://example.invalid/o/r.git", name)
    with pytest.raises(checkpoint_git.InvalidRefNameError):
        checkpoint_git.fetch_and_fast_forward(work, name)
    with pytest.raises(checkpoint_git.InvalidRefNameError):
        checkpoint_git.push(work, remote=name)
    with pytest.raises(checkpoint_git.InvalidRefNameError):
        checkpoint_git.is_checkpoint_commit(work, name)

    assert started == []
    assert not (work / "pwned").exists()


@pytest.mark.parametrize(
    "name",
    ["-o/repo", "octo/--upload-pack=x", "octo/repo name", "octo/..", "octo/repo\n", ""],
)
def test_abuse_case_4_a_bad_repository_name_is_refused(name):
    """Abuse case 4, the repository half: only ``owner/repo`` of safe characters."""
    with pytest.raises(checkpoint_git.InvalidRepositoryError):
        checkpoint_git.validate_repository(name)


def test_abuse_case_6_a_machine_local_file_is_not_in_the_checkpoint_commit(
    tmp_path, monkeypatch
):
    """Abuse case 6: a machine-local file of the-loop in the worktree.

    The repository has no ignore rule at all, so git would take every one of
    these files. The checkpoint commit still leaves them out, and still holds
    the work beside them.
    """
    work = _cg_checkout(tmp_path, monkeypatch)
    assert not (work / ".gitignore").exists()
    machine_local = [
        ".the-loop/local/session-credentials/item.0123abcd.env",
        ".the-loop/local/github-octo-repo-566.json",
        ".the-loop/logs/events.jsonl",
        ".the-loop/the-loop.pid",
        ".the-loop/channels/slack.json",
        "docs/specs/issue-566/work-item-state.lock",
        "AGENTS.md",
    ]
    for name in machine_local:
        path = work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("TOKEN=secret /home/operator\n", encoding="utf-8")
    # One of them was even staged by hand.
    _cg_git(work, "add", "--", ".the-loop/local/github-octo-repo-566.json")
    (work / "tracked.txt").write_text("unfinished\n", encoding="utf-8")
    (work / "new.txt").write_text("unfinished\n", encoding="utf-8")

    result = checkpoint_git.checkpoint_commit(
        work,
        work_item_ref="github:octo/repo#566",
        instance="laptop",
        message_subject="checkpoint",
    )

    assert result is not None
    committed = set(
        _cg_git(work, "show", "--name-only", "--format=", result.sha).splitlines()
    )
    assert committed == {"tracked.txt", "new.txt"}
    assert result.untracked_added == ("new.txt",)
    tree = _cg_git(work, "ls-tree", "-r", "--name-only", result.sha).splitlines()
    assert not set(tree) & set(machine_local)
    # Left out, not removed: this machine still needs them.
    assert all((work / name).exists() for name in machine_local)
