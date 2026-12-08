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


def test_an_existing_session_verb_refuses_a_saved_item_and_is_unchanged_for_any_other(
    tmp_path, provider, remote
):
    """
    Scenario: an existing session verb refuses a saved item and is unchanged for any other item
      Given instance "laptop" saved work item 15 and its session is paused
      And "laptop" holds a paused session for work item 16, which it did not save
      When the operator runs `sessions resume` for item 15
      Then the verb refuses, names `the-loop checkpoint resume` and the time of the save
      And the session record of item 15 is unchanged and no control command is recorded
      And `sessions list` reports item 15 as saved and adds nothing to item 16
      When the operator runs `sessions resume` for item 16
      Then the session resumes, as it did before this change

    Requirement: R5.4, R5.5, Non-functional (existing verbs keep their meaning)
    """
    from the_loop.core import sessions as core_sessions
    from the_loop.sessions import WorkItemRef

    other = "github:octo/repo#16"
    laptop = make_instance(tmp_path, "laptop", remote, provider)
    work = laptop.checkout(BRANCH)
    laptop.start(REF, work)
    laptop.start(other, work)
    for ref in (REF, other):
        laptop.registry.pause(WorkItemRef.parse(ref))
    ownership_local.mark_saved(laptop.registry, REF, owner="laptop", now=CHANGED)
    before = laptop.state_file(REF).read_bytes()

    with pytest.raises(core_sessions.OwnershipRefusal) as refusal:
        core_sessions.control_session(
            REF, "resume", comment=False, config=laptop.config
        )

    assert f"the-loop checkpoint resume {REF}" in str(refusal.value)
    assert CHANGED in str(refusal.value)
    assert laptop.state_file(REF).read_bytes() == before
    assert (
        core_sessions._control_store(laptop.config).get(WorkItemRef.parse(REF)) is None
    )

    listed = {
        row["ref"]: row for row in core_sessions.list_sessions(config=laptop.config)
    }
    assert listed[REF]["ownership"] == {
        "standing": "saved",
        "owner": "laptop",
        "since": CHANGED,
    }
    assert "ownership" not in listed[other]

    result = core_sessions.control_session(
        other, "resume", comment=False, config=laptop.config
    )

    assert (result["effect"], result["exitCode"]) == ("resumed", 0)
    paused = {
        session.work_item.ref: session.is_paused
        for session in laptop.registry.list_sessions()
    }
    assert paused == {REF: True, other: False}


# -- save and resume (tasks 8 and 9) ------------------------------------------------

from pathlib import Path  # noqa: E402

from checkpoint_machines import make_machine, map_origin, write_state  # noqa: E402
from the_loop import eventlog  # noqa: E402
from the_loop.runner import SESSION_LIVE  # noqa: E402
from the_loop.sessions import WorkItemRef  # noqa: E402

OLD_PR_REF = "github:octo/repo#18"
OLD_PR_BRANCH = "the-loop/issue-15-old"


@pytest.fixture
def mapped(monkeypatch, remote):
    """The shared remote, also reachable as the work item's GitHub repository."""
    map_origin(monkeypatch, remote)
    return remote


@pytest.fixture
def logged(monkeypatch):
    """Every event emitted, as ``(type, fields)``, in order."""
    seen = []
    real = eventlog.emit

    def record(event_type, *args, **fields):
        seen.append((event_type, fields))
        return real(event_type, *args, **fields)

    monkeypatch.setattr(eventlog, "emit", record)
    return seen


def lease_of(machine, ref=REF):
    return machine.store.read(ref, full=True)


def files_of(checkout):
    """The tracked files and the untracked files git does not ignore, with their
    bytes: what R6.15 says a resumed checkout holds."""
    names = git(checkout, "ls-files", "--cached", "--others", "--exclude-standard")
    return {
        name: (checkout / name).read_bytes()
        for name in sorted(set(names.splitlines()))
        if (checkout / name).is_file()
    }


def unfinished_work(work):
    """Leave ``work`` as an interrupted agent does: a commit it never pushed, a
    tracked change, an untracked file, an ignored file and a machine-local one."""
    commit_file(work, "done.py", "print('done')\n", "a commit the agent never pushed")
    (work / "README.md").write_text("seed, changed\n", encoding="utf-8")
    (work / "notes").mkdir()
    (work / "notes" / "new.txt").write_text("half an idea\n", encoding="utf-8")
    (work / "debug.log").write_text("ignored\n", encoding="utf-8")
    (work / ".the-loop" / "local").mkdir(parents=True)
    (work / ".the-loop" / "local" / "session.json").write_text("{}", encoding="utf-8")


def test_save_then_resume_on_a_machine_that_has_never_seen_the_item(
    tmp_path, provider, mapped, logged
):
    """
    Scenario: save then resume on a machine that has never seen the item
      Given instance "laptop" works the item in a checkout with a commit that is
        not pushed, a changed tracked file, an untracked file and an ignored file
      And its session is running
      When `checkpoint save` runs on "laptop"
      Then the session is paused and its tmux session still runs
      And one checkpoint commit holds the tracked change and the untracked file,
        names the work item and the instance, and carries the checkpoint trailer
      And the branch is pushed with the agent's own commit, without force
      And the ownership comment says the item is saved by "laptop"
      And the report names the repository, the branch, the pushed head, the
        checkpoint commit and the untracked path that was added
      When `checkpoint resume` runs on "desktop", which has never seen the item
      Then a checkout is prepared on that branch at the pushed head, holding
        exactly the tracked and the untracked, non-ignored files of the saved one
      And a harness is started with a new conversation and no prompt
      And the ownership comment names "desktop" as working before anything is
        pasted
      And the session receives the normal start prompt, then the resumed message,
        which names the instance, says the conversation is new and names the
        checkpoint commit by its id

    Requirement: R2.1, R2.2, R2.4, R2.6, R2.8, R2.14, R3.1-R3.3, R3.5-R3.7, R6.3,
    R6.5, R6.10, R6.11, R6.12, R6.15.
    """
    laptop = make_machine(tmp_path, "laptop", mapped, provider)
    desktop = make_machine(tmp_path, "desktop", mapped, provider)
    work = laptop.checkout(BRANCH)
    unfinished_work(work)
    session = laptop.start(REF, work)

    # When: save on the laptop.
    saved = laptop.save(REF)

    assert saved.ok and saved.outcome == "saved"
    assert laptop.registry.find_by_work_item(REF).is_paused
    assert laptop.tmux.session_state(session.tmux_target) == SESSION_LIVE
    assert laptop.tmux.killed == []
    head = git(work, "rev-parse", "HEAD")
    assert git(mapped, "rev-parse", f"refs/heads/{BRANCH}") == head
    message = git(work, "log", "-1", "--format=%B", head)
    assert "the-loop checkpoint" in message.splitlines()[0]
    assert REF in message.splitlines()[0]
    assert f"The-Loop-Checkpoint: {REF}" in message
    assert "The-Loop-Instance: laptop" in message
    assert checkpoint_git.is_checkpoint_commit(work, head)
    assert "done.py" in git(work, "ls-tree", "-r", "--name-only", head).splitlines()
    committed = git(work, "show", "--name-only", "--format=", head).splitlines()
    assert sorted(committed) == ["README.md", "notes/new.txt"]
    [row] = saved.checkouts
    assert (row.repository, row.branch, row.pushed_head) == ("octo/repo", BRANCH, head)
    assert row.checkpoint_commit and row.untracked_added == ("notes/new.txt",)
    assert saved.to_dict()["checkouts"][0]["pushedHead"] == head
    read = lease_of(laptop)
    assert (read.owner, read.state) == ("laptop", STATE_SAVED)
    assert read.checkouts == (Checkout.work_item("octo/repo", BRANCH),)
    assert ownership_local.standing(laptop.registry, REF) == ownership_local.SAVED
    assert ("checkpoint.saved", {"work_item": REF, "instance": "laptop"}) in [
        (name, {k: fields[k] for k in ("work_item", "instance")})
        for name, fields in logged
        if name == "checkpoint.saved"
    ]

    # When: resume on the desktop, which holds nothing of the item.
    owners_at_paste = []
    paste = desktop.tmux.deliver_to

    def watched(target, prompt, timeout=None):
        now = lease_of(desktop)
        owners_at_paste.append((now.owner, now.state))
        return paste(target, prompt, timeout)

    desktop.tmux.deliver_to = watched
    resumed = desktop.resume(REF)

    assert resumed.ok and resumed.outcome == "resumed"
    [checkout] = resumed.checkouts
    there = Path(checkout.path)
    assert there != work and git(there, "rev-parse", "HEAD") == head
    assert git(there, "rev-parse", "--abbrev-ref", "HEAD") == BRANCH
    # Every tracked and every untracked, non-ignored file of the saved
    # checkout — less the one file the-loop itself keeps there for this machine.
    expected = files_of(work)
    assert expected.pop(".the-loop/local/session.json") == b"{}"
    assert files_of(there) == expected
    assert set(expected) >= {"README.md", "done.py", "notes/new.txt"}
    assert not (there / "debug.log").exists()
    assert not (there / ".the-loop" / "local").exists()
    assert checkout.head_is_checkpoint
    target = desktop.target(REF)
    assert desktop.tmux.spawns == [(REF, "", str(there), False)]
    assert owners_at_paste == [("desktop", STATE_WORKING)] * 2
    start, told = desktop.tmux.pasted_into(target)
    assert "/the-loop:work-on" in start and REF in start
    assert "desktop" in told and head in told
    assert "new conversation" in told and "read" in told.lower()
    [started] = resumed.sessions
    assert started.new_conversation and started.head_is_checkpoint
    assert started.action == "new" and started.ref == REF
    read = lease_of(desktop)
    assert (read.owner, read.state) == ("desktop", STATE_WORKING)
    assert read.checkouts == (Checkout.work_item("octo/repo", BRANCH),)
    assert len(provider.comments(REF)) == 1
    assert ownership_local.standing(desktop.registry, REF) == ownership_local.OWNER
    record = desktop.registry.find_by_work_item(REF)
    assert record.status == "active" and record.cwd == str(there)
    assert record.tmux_target == target
    assert "checkpoint.resumed" in [name for name, _ in logged]
    assert "checkpoint.taken_over" not in [name for name, _ in logged]


def test_save_is_repeated_after_a_rejected_push(tmp_path, provider, remote, logged):
    """
    Scenario: save is repeated after a rejected push
      Given instance "laptop" owns the item and its session is running
      And the remote branch has a commit the checkout lacks
      When `checkpoint save` runs on "laptop"
      Then the save fails, names the checkout and says the push was rejected
      And the ownership comment still says "laptop" is working
      And the item stays paused and saved on "laptop"
      And the report says to run `save` again or `resume`
      When the operator brings the checkout up to date and runs `save` again
      Then only the push is repeated: no second checkpoint commit is made
      And the ownership comment says the item is saved by "laptop"
      And a third `save` changes nothing and reports the item as saved

    Requirement: R2.7, R2.9, R2.10, R2.11, R4.9 (fail closed: an item with a
    checkout that could not be saved is not reported as saved).
    """
    laptop = make_machine(tmp_path, "laptop", remote, provider)
    other = make_instance(tmp_path, "elsewhere", remote, provider)
    work = laptop.checkout(BRANCH)
    laptop.start(REF, work)
    laptop.store.create(
        REF,
        Lease(
            "laptop", STATE_WORKING, CHANGED, (Checkout.work_item("octo/repo", BRANCH),)
        ),
    )
    commit_file(other.checkout(BRANCH), "theirs.txt", "pushed first\n", "theirs")
    git(other.workspace / BRANCH.replace("/", "-"), "push", "-q", "origin", BRANCH)
    (work / "notes.txt").write_text("unfinished\n", encoding="utf-8")
    remote_head = git(remote, "rev-parse", f"refs/heads/{BRANCH}")

    failed = laptop.save(REF)

    assert not failed.ok and failed.outcome == "failed"
    [row] = failed.checkouts
    assert not row.ok and row.reason == "push-rejected"
    assert row.path == str(work) and row.branch == BRANCH
    assert str(work) in checkpoint.render_save(failed)
    assert "save" in failed.next_step and "resume" in failed.next_step
    assert git(remote, "rev-parse", f"refs/heads/{BRANCH}") == remote_head
    assert (lease_of(laptop).owner, lease_of(laptop).state) == ("laptop", STATE_WORKING)
    assert ownership_local.standing(laptop.registry, REF) == ownership_local.SAVED
    assert laptop.registry.find_by_work_item(REF).is_paused
    assert "checkpoint.saved" not in [name for name, _ in logged]
    first_commit = git(work, "rev-parse", "HEAD")
    assert checkpoint_git.is_checkpoint_commit(work, first_commit)

    # When: the operator rebases onto the remote and saves again.
    git(work, "pull", "-q", "--rebase", "origin", BRANCH)
    count = git(work, "rev-list", "--count", "HEAD")
    again = laptop.save(REF)

    assert again.ok and again.outcome == "saved"
    assert git(work, "rev-list", "--count", "HEAD") == count
    assert not again.checkouts[0].checkpoint_commit
    assert again.checkouts[0].head_is_checkpoint
    assert git(remote, "rev-parse", f"refs/heads/{BRANCH}") == git(
        work, "rev-parse", "HEAD"
    )
    assert (lease_of(laptop).owner, lease_of(laptop).state) == ("laptop", STATE_SAVED)

    writes = provider.writes
    third = laptop.save(REF)
    assert third.ok and third.already_saved and provider.writes == writes


def test_save_refuses_a_checkout_that_is_not_on_a_branch(tmp_path, provider, remote):
    """
    Scenario: save names a checkout that is not on a branch
      Given instance "laptop" owns the item, and its checkout is on a detached HEAD
      When `checkpoint save` runs on "laptop"
      Then the save fails and names the checkout and the reason
      And nothing is committed and the ownership comment is unchanged

    Requirement: R2.9.
    """
    laptop = make_machine(tmp_path, "laptop", remote, provider)
    work = laptop.checkout(BRANCH)
    git(work, "checkout", "-q", "--detach")
    (work / "notes.txt").write_text("unfinished\n", encoding="utf-8")
    laptop.start(REF, work)
    head = git(work, "rev-parse", "HEAD")

    report = laptop.save(REF)

    assert not report.ok
    assert report.checkouts[0].reason == "not-on-branch"
    assert git(work, "rev-parse", "HEAD") == head
    assert lease_of(laptop).absent


@pytest.mark.parametrize("case", ["no-session", "other-owner", "unreadable", "unnamed"])
def test_save_refuses_and_changes_nothing(tmp_path, provider, remote, case):
    """
    Scenario: save refuses an item it may not save, and changes nothing
      Given an item this instance has no session for, or that the ownership
        comment gives to another instance, or whose ownership cannot be read,
        or an instance with no configured name
      When `checkpoint save` runs
      Then it refuses, and no session, no file, no branch and no comment changes

    Requirement: R2.12, R2.13, R4.9, and the lead's rule for an unnamed instance.
    """
    laptop = make_machine(tmp_path, "laptop", remote, provider)
    work = laptop.checkout(BRANCH)
    (work / "notes.txt").write_text("unfinished\n", encoding="utf-8")
    if case != "no-session":
        laptop.start(REF, work)
    if case == "other-owner":
        provider.post(REF, lease_body("desktop", STATE_WORKING), "the-loop-bot")
    if case == "unreadable":
        provider.fail = RuntimeError("the provider did not answer")
    if case == "unnamed":
        laptop.config["instance"] = {}
    facts, state = git_facts(work), tree_bytes(laptop.local_dir)
    writes = provider.writes

    report = laptop.save(REF)

    assert not report.ok and report.outcome == "refused" and report.reason == case
    assert git_facts(work) == facts and tree_bytes(laptop.local_dir) == state
    assert provider.writes == writes and report.checkouts == ()


def test_the_harness_writes_after_the_turn_wait_ran_out_and_save_reports_the_checkout(
    tmp_path, provider, remote, monkeypatch
):
    """
    Scenario: the harness writes after the turn wait ran out, and save reports the checkout
      Given instance "laptop" owns the item and its session is in the middle of a turn
      When `checkpoint save` runs with a short wait
      Then the wait reaches its bound, and the save says so and proceeds
      And the harness writes a file after the branch was pushed
      Then the save reports that checkout as still being written, and fails
      And the ownership comment still says "laptop" is working, and the item stays paused
      When the turn has ended and `save` runs again
      Then the rest is committed and pushed, and the item is saved

    Requirement: R2.3, R2.10, R2.11.
    """
    laptop = make_machine(tmp_path, "laptop", remote, provider)
    work = laptop.checkout(BRANCH)
    (work / "notes.txt").write_text("unfinished\n", encoding="utf-8")
    laptop.start(REF, work)
    laptop.store.create(REF, Lease("laptop", STATE_WORKING, CHANGED, ()))
    push = checkpoint_git.push

    def push_then_the_harness_writes(checkout, **kwargs):
        result = push(checkout, **kwargs)
        (Path(checkout) / "late.txt").write_text("still typing\n", encoding="utf-8")
        return result

    monkeypatch.setattr(checkpoint_git, "push", push_then_the_harness_writes)
    asked = []

    def in_a_turn(ref):
        asked.append(ref)
        return True

    report = laptop.save(
        REF, wait_seconds=0.05, poll_seconds=0.01, turn_running=in_a_turn
    )

    assert asked and set(asked) == {REF}
    assert report.wait_limit_reached and not report.ok
    assert "0.05" in checkpoint.render_save(
        report
    ) or "limit" in checkpoint.render_save(report)
    assert report.checkouts[0].reason == "still-being-written"
    assert (lease_of(laptop).owner, lease_of(laptop).state) == ("laptop", STATE_WORKING)
    assert laptop.registry.find_by_work_item(REF).is_paused
    assert ownership_local.standing(laptop.registry, REF) == ownership_local.SAVED

    monkeypatch.setattr(checkpoint_git, "push", push)
    again = laptop.save(REF)

    assert again.ok and not again.wait_limit_reached
    assert again.checkouts[0].checkpoint_commit
    assert again.checkouts[0].untracked_added == ("late.txt",)
    assert lease_of(laptop).state == STATE_SAVED


def test_a_running_turn_is_read_from_the_event_log(tmp_path, provider, remote):
    """
    Scenario: save reads a running turn from the event log
      Given the event log's last turn record for the item is a turn that started
      When `checkpoint save` asks whether a turn is running
      Then the answer is yes, and it is no once the log records that the turn ended

    Requirement: R2.3 (design § save: nothing queries the harness).
    """
    laptop = make_machine(tmp_path, "laptop", remote, provider)
    log = tmp_path / "events.jsonl"
    laptop.config["eventLog"] = {"path": str(log)}

    def record(event, at):
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(
                json.dumps({"ts": at, "event": event, "work_item": REF, "node": "x"})
                + "\n"
            )

    assert not checkpoint.turn_running(REF, laptop.config)
    record("session.turn_started", "2026-12-07T18:00:00.000Z")
    assert checkpoint.turn_running(REF, laptop.config)
    record("session.turn_ended", "2026-12-07T18:00:05.000Z")
    assert not checkpoint.turn_running(REF, laptop.config)


def test_resume_on_the_same_machine_continues_the_conversations(
    tmp_path, provider, mapped, logged
):
    """
    Scenario: resume on the same machine continues the conversations
      Given instance "laptop" saved the item, which has a session for the work
        item that still runs and a session for a pull request whose process is gone
      When `checkpoint resume` runs on "laptop"
      Then the running session is un-paused and no second session is started for
        its checkout
      And the pull request's session is started again with its conversation,
        with no prompt
      And each session receives the resumed message, which says the conversation
        is not new, after the ownership comment says "laptop" is working
      And the saved state has ended on "laptop"

    Requirement: R6.8, R6.9, R6.11, R6.12, R5.5.
    """
    laptop = make_machine(tmp_path, "laptop", mapped, provider)
    work = laptop.checkout(BRANCH)
    pr_work = laptop.checkout(PR_BRANCH)
    running = laptop.start(REF, work)
    gone = laptop.start_pull_request(REF, PR_REF, pr_work, running=False)
    laptop.open_pull_request(PR_REF, PR_BRANCH)
    (work / "notes.txt").write_text("unfinished\n", encoding="utf-8")
    assert laptop.save(REF).ok
    assert ownership_local.standing(laptop.registry, REF) == ownership_local.SAVED

    report = laptop.resume(REF)

    assert report.ok and report.outcome == "resumed"
    assert laptop.tmux.spawns == [(PR_REF, "", str(pr_work), True)]
    assert [(s.ref, s.action, s.new_conversation) for s in report.sessions] == [
        (REF, "kept", False),
        (PR_REF, "continued", False),
    ]
    [told] = laptop.tmux.pasted_into(running.tmux_target)
    [told_pr] = laptop.tmux.pasted_into(laptop.target(PR_REF))
    head = git(work, "rev-parse", "HEAD")
    assert "laptop" in told and head in told and "new conversation" not in told
    assert git(pr_work, "rev-parse", "HEAD") not in told_pr
    record = laptop.registry.find_by_work_item(REF)
    assert record.status == "active"
    assert record.harness_session_id == running.harness_session_id
    endpoint = record.endpoint_for(PR_REF)
    assert endpoint.harness_session_id == gone.harness_session_id
    assert endpoint.tmux_target == laptop.target(PR_REF)
    assert ownership_local.standing(laptop.registry, REF) == ownership_local.OWNER
    read = lease_of(laptop)
    assert (read.owner, read.state) == ("laptop", STATE_WORKING)
    assert set(read.checkouts) == {
        Checkout.work_item("octo/repo", BRANCH),
        Checkout.pull_request(17, "octo/repo", PR_BRANCH),
    }
    assert len(provider.comments(REF)) == 1
    assert "checkpoint.resumed" in [name for name, _ in logged]


def test_a_conversation_that_cannot_be_resumed_is_replaced_by_a_new_one(
    tmp_path, provider, mapped
):
    """
    Scenario: a conversation that cannot be resumed is replaced by a new one
      Given instance "laptop" saved the item, and its session's process is gone
      And the harness cannot resume the recorded conversation
      When `checkpoint resume` runs on "laptop"
      Then a session with a new conversation is started
      And it receives the start prompt, then the resumed message

    Requirement: R6.10.
    """
    laptop = make_machine(tmp_path, "laptop", mapped, provider)
    work = laptop.checkout(BRANCH)
    before = laptop.start(REF, work, running=False)
    assert laptop.save(REF).ok
    laptop.tmux.unresumable.add(REF)

    report = laptop.resume(REF)

    assert report.ok
    assert [prompt for _, prompt, _, _ in laptop.tmux.spawns] == ["", ""]
    assert [resume for _, _, _, resume in laptop.tmux.spawns] == [True, False]
    assert report.sessions[0].action == "new" and report.sessions[0].new_conversation
    record = laptop.registry.find_by_work_item(REF)
    assert record.harness_session_id != before.harness_session_id
    start, told = laptop.tmux.pasted_into(laptop.target(REF))
    assert "/the-loop:work-on" in start and "new conversation" in told


def test_resume_refuses_an_item_another_instance_is_working(
    tmp_path, provider, mapped, logged
):
    """
    Scenario: resume refuses an item another instance is working
      Given the ownership comment says instance "laptop" is working the item
      When `checkpoint resume` runs on "desktop" without `--take-over`
      Then it refuses and names "laptop"
      And no checkout, no session, no local record and no comment has changed
      When `checkpoint resume` runs on "laptop", whose session is running
      Then nothing changes and the item is reported as already working

    Requirement: R6.2, R6.14.
    """
    laptop = make_machine(tmp_path, "laptop", mapped, provider)
    desktop = make_machine(tmp_path, "desktop", mapped, provider)
    work = laptop.checkout(BRANCH)
    session = laptop.start(REF, work)
    laptop.store.create(
        REF,
        Lease(
            "laptop", STATE_WORKING, CHANGED, (Checkout.work_item("octo/repo", BRANCH),)
        ),
    )
    ownership_local.mark_owner(laptop.registry, REF, owner="laptop")
    writes = provider.writes

    refused = desktop.resume(REF)

    assert not refused.ok and refused.outcome == "refused"
    assert refused.reason == "needs-take-over" and refused.previous_owner == "laptop"
    assert "laptop" in checkpoint.render_resume(refused)
    assert "--take-over" in checkpoint.render_resume(refused)
    assert provider.writes == writes
    assert desktop.tmux.spawns == [] and desktop.tmux.pastes == []
    assert not (desktop.root / "ws").exists()
    assert desktop.registry.list_sessions() == []
    assert ownership_local.standing(desktop.registry, REF) == ownership_local.UNKNOWN

    state = tree_bytes(laptop.local_dir)
    already = laptop.resume(REF)

    assert already.ok and already.outcome == "already-working"
    assert provider.writes == writes
    assert laptop.tmux.spawns == [] and laptop.tmux.pastes == []
    assert tree_bytes(laptop.local_dir) == state
    assert laptop.tmux.session_state(session.tmux_target) == SESSION_LIVE
    assert "checkpoint.resumed" not in [name for name, _ in logged]


def test_a_take_over_proceeds_from_what_is_pushed_and_says_what_is_lost(
    tmp_path, provider, mapped, logged
):
    """
    Scenario: a take-over proceeds from what is pushed and says what cannot be recovered
      Given the ownership comment says instance "laptop" is working the item
      And "laptop" has work in its checkout that it never pushed
      When `checkpoint resume --take-over` runs on "desktop"
      Then the item is resumed on "desktop" at the head of the pushed branch
      And the report says that work "laptop" never pushed cannot be recovered
      And the take-over is recorded in the event log, naming both instances

    Requirement: R7.1, R7.2, and the observability rule for a take-over.
    """
    laptop = make_machine(tmp_path, "laptop", mapped, provider)
    desktop = make_machine(tmp_path, "desktop", mapped, provider)
    work = laptop.checkout(BRANCH)
    pushed = git(work, "rev-parse", "HEAD")
    (work / "never-pushed.txt").write_text("lost\n", encoding="utf-8")
    laptop.start(REF, work)
    laptop.store.create(
        REF,
        Lease(
            "laptop", STATE_WORKING, CHANGED, (Checkout.work_item("octo/repo", BRANCH),)
        ),
    )

    report = desktop.resume(REF, take_over=True)

    assert report.ok and report.take_over and report.unrecoverable
    assert report.previous_owner == "laptop"
    assert "cannot be recovered" in checkpoint.render_resume(report)
    there = Path(report.checkouts[0].path)
    assert git(there, "rev-parse", "HEAD") == pushed
    assert not (there / "never-pushed.txt").exists()
    assert (lease_of(desktop).owner, lease_of(desktop).state) == (
        "desktop",
        STATE_WORKING,
    )
    taken = [fields for name, fields in logged if name == "checkpoint.taken_over"]
    assert [(f["work_item"], f["instance"], f["previous_owner"]) for f in taken] == [
        (REF, "desktop", "laptop")
    ]
    # The session is told of no checkpoint commit: the head is an ordinary one.
    told = desktop.tmux.pasted_into(desktop.target(REF))[-1]
    assert pushed not in told


def test_resume_starts_one_session_per_open_pull_request_that_has_its_own(
    tmp_path, provider, mapped
):
    """
    Scenario: resume starts one session per open pull request that has its own
      Given instance "laptop" saved the item, whose pushed state file chooses a
        session for every pull request, a model, and lists two pull requests
      And the provider says one pull request is open and the other is merged
      When `checkpoint resume` runs on "desktop"
      Then a checkout is prepared for the work item and one for the open pull
        request, on the head branch the provider names
      And one session is started for each, on the recorded harness and model
      And no checkout and no session exists for the merged pull request
      And the ownership comment lists the two checkouts

    Requirement: R6.6, R6.7.
    """
    models = {"models": ["opus"]}
    laptop = make_machine(tmp_path, "laptop", mapped, provider, cli=models)
    desktop = make_machine(tmp_path, "desktop", mapped, provider, cli=models)
    work = laptop.checkout(BRANCH)
    laptop.checkout(PR_BRANCH)
    laptop.checkout(OLD_PR_BRANCH)
    write_state(
        work,
        "issue-15",
        {
            "sessionPerPr": "always",
            "harness": "claude",
            "model": "opus",
            "pullRequests": [
                {"ref": PR_REF, "repository": "octo/repo", "number": 17},
                {"ref": OLD_PR_REF, "repository": "octo/repo", "number": 18},
            ],
        },
    )
    laptop.start(REF, work)
    assert laptop.save(REF).ok
    desktop.open_pull_request(PR_REF, PR_BRANCH)
    desktop.open_pull_request(OLD_PR_REF, OLD_PR_BRANCH, state="closed")
    desktop.github.pulls[("octo", "repo", 18)]["merged"] = True

    report = desktop.resume(REF)

    assert report.ok
    assert [(s.ref, s.action) for s in report.sessions] == [
        (REF, "new"),
        (PR_REF, "new"),
    ]
    by_label = {c.label: c for c in report.checkouts}
    assert set(by_label) == {"work item", "PR #17"}
    item_dir, pr_dir = by_label["work item"].path, by_label["PR #17"].path
    assert item_dir != pr_dir
    assert git(Path(item_dir), "rev-parse", "--abbrev-ref", "HEAD") == BRANCH
    assert git(Path(pr_dir), "rev-parse", "--abbrev-ref", "HEAD") == PR_BRANCH
    assert [(ref, prompt, cwd) for ref, prompt, cwd, _ in desktop.tmux.spawns] == [
        (REF, "", item_dir),
        (PR_REF, "", pr_dir),
    ]
    record = desktop.registry.find_by_work_item(REF)
    assert (record.harness, record.model) == ("claude", "opus")
    assert record.harness_args == ["--model", "opus"]
    endpoint = record.endpoint_for(PR_REF)
    assert endpoint.is_live and endpoint.cwd == pr_dir
    assert endpoint.tmux_target == desktop.target(PR_REF)
    assert record.endpoint_for(OLD_PR_REF) is None
    assert OLD_PR_REF not in [ref for ref, _, _, _ in desktop.tmux.spawns]
    assert set(lease_of(desktop).checkouts) == {
        Checkout.work_item("octo/repo", BRANCH),
        Checkout.pull_request(17, "octo/repo", PR_BRANCH),
    }
    for target in (desktop.target(REF), desktop.target(PR_REF)):
        first, last = desktop.tmux.pasted_into(target)
        assert "resumed on the instance `desktop`" in last and first != last


def saved_with_a_pull_request(laptop, desktop, head_branch):
    """The item saved by ``laptop`` with one pull request that has its own
    session; ``desktop``'s provider names ``head_branch`` as its head."""
    work = laptop.checkout(BRANCH)
    laptop.checkout(PR_BRANCH)
    write_state(
        work,
        "issue-15",
        {
            "sessionPerPr": "always",
            "pullRequests": [{"ref": PR_REF, "repository": "octo/repo", "number": 17}],
        },
    )
    laptop.start(REF, work)
    assert laptop.save(REF).ok
    desktop.open_pull_request(PR_REF, head_branch)
    return work


def test_resume_fails_at_one_checkout_and_no_session_receives_a_prompt(
    tmp_path, provider, mapped, logged
):
    """
    Scenario: resume fails at one checkout and no session receives a prompt
      Given instance "laptop" saved the item, which has a pull request with its
        own session
      And the pull request's head branch cannot be checked out on "desktop"
      When `checkpoint resume` runs on "desktop"
      Then it fails and names the pull request's checkout and the reason
      And the ownership comment still says the item is saved by "laptop"
      And no session has received a prompt, and none this run started is left
      And "desktop" does not hold the item

    Requirement: R6.13, abuse case 3.
    """
    laptop = make_machine(tmp_path, "laptop", mapped, provider)
    desktop = make_machine(tmp_path, "desktop", mapped, provider)
    saved_with_a_pull_request(laptop, desktop, "the-loop/never-pushed")
    writes = provider.writes

    report = desktop.resume(REF)

    assert not report.ok and report.outcome == "failed"
    failed = [c for c in report.checkouts if not c.ok]
    assert [(c.label, c.reason) for c in failed] == [("PR #17", "branch-missing")]
    assert "PR #17" in checkpoint.render_resume(report)
    assert provider.writes == writes
    assert (lease_of(desktop).owner, lease_of(desktop).state) == ("laptop", STATE_SAVED)
    assert desktop.tmux.pastes == []
    assert all(prompt == "" for _, prompt, _, _ in desktop.tmux.spawns)
    assert sorted(desktop.tmux.killed) == sorted(
        desktop.tmux.target_for(WorkItemRef.parse(ref))
        for ref, _, _, _ in desktop.tmux.spawns
    )
    assert desktop.registry.find_by_work_item(REF) is None
    assert ownership_local.standing(desktop.registry, REF) == ownership_local.UNKNOWN
    assert "the-loop/never-pushed" not in git(mapped, "branch", "--list")
    assert "checkpoint.resumed" not in [name for name, _ in logged]


def test_resume_closes_the_sessions_it_started_when_one_cannot_start(
    tmp_path, provider, mapped
):
    """
    Scenario: resume fails at one session and closes the ones it started
      Given instance "laptop" saved the item, which has a pull request with its
        own session
      And the pull request's harness cannot be started on "desktop"
      When `checkpoint resume` runs on "desktop"
      Then it fails and names the pull request's session
      And the work item's session, which this run started, is closed
      And the ownership comment is unchanged and nothing was pasted

    Requirement: R6.13.
    """
    laptop = make_machine(tmp_path, "laptop", mapped, provider)
    desktop = make_machine(tmp_path, "desktop", mapped, provider)
    saved_with_a_pull_request(laptop, desktop, PR_BRANCH)
    desktop.tmux.fail_spawn.add(PR_REF)

    report = desktop.resume(REF)

    assert not report.ok and report.outcome == "failed"
    assert [(s.ref, s.ok) for s in report.sessions] == [(REF, True), (PR_REF, False)]
    assert report.sessions[1].reason == "start-failed"
    assert desktop.tmux.killed == [desktop.target(REF)]
    assert desktop.tmux.pastes == []
    assert (lease_of(desktop).owner, lease_of(desktop).state) == ("laptop", STATE_SAVED)
    assert desktop.registry.find_by_work_item(REF) is None


@pytest.mark.parametrize("work", ["a commit", "a change"])
def test_resume_refuses_a_local_checkout_with_work_the_remote_lacks(
    tmp_path, provider, mapped, work
):
    """
    Scenario: resume refuses a local checkout with work the remote lacks
      Given instance "laptop" saved the item
      And instance "desktop" holds a checkout of the item's branch with a commit,
        or a change, that the remote branch lacks
      When `checkpoint resume` runs on "desktop"
      Then it names that checkout and refuses the item
      And the checkout keeps its commit and its change
      And the ownership comment is unchanged and no session was started

    Requirement: R6.16.
    """
    laptop = make_machine(tmp_path, "laptop", mapped, provider)
    desktop = make_machine(tmp_path, "desktop", mapped, provider)
    theirs = laptop.checkout(BRANCH)
    laptop.start(REF, theirs)
    (theirs / "notes.txt").write_text("unfinished\n", encoding="utf-8")
    mine = desktop.checkout(BRANCH)
    desktop.start(REF, mine, running=False)
    assert laptop.save(REF).ok
    if work == "a commit":
        commit_file(mine, "mine.txt", "only here\n", "never pushed")
    else:
        (mine / "README.md").write_text("changed here\n", encoding="utf-8")
    facts = git_facts(mine)

    report = desktop.resume(REF)

    assert not report.ok and report.outcome == "failed"
    [row] = report.checkouts
    assert row.reason == "local-work" and row.path == str(mine)
    assert str(mine) in checkpoint.render_resume(report)
    # Only the record of the remote branch may have moved; nothing local did.
    assert git_facts(mine)[1:] == facts[1:]
    assert (lease_of(desktop).owner, lease_of(desktop).state) == ("laptop", STATE_SAVED)
    assert desktop.tmux.spawns == [] and desktop.tmux.pastes == []


def test_resume_with_no_ownership_comment_and_no_local_checkout_starts_from_the_ticket(
    tmp_path, provider, mapped, logged
):
    """
    Scenario: resume with no ownership comment and no local checkout starts from the ticket
      Given a work item with no ownership comment
      And instance "desktop" holds no checkout and no session of it
      When `checkpoint resume` runs on "desktop"
      Then the item is started as a first start does, with the normal start prompt
      And the report says that no saved work was found
      And the ownership comment is created, naming "desktop" as working

    Requirement: R6.4.
    """
    desktop = make_machine(tmp_path, "desktop", mapped, provider, graph=False)

    report = desktop.resume(REF)

    assert report.ok and report.outcome == "resumed" and report.no_saved_work
    assert "no saved work" in checkpoint.render_resume(report)
    [(ref, prompt, cwd, resumed)] = desktop.tmux.spawns
    assert ref == REF and "/the-loop:work-on" in prompt and not resumed
    record = desktop.registry.find_by_work_item(REF)
    assert record is not None and record.cwd == cwd
    read = lease_of(desktop)
    assert (read.owner, read.state) == ("desktop", STATE_WORKING)
    assert len(provider.comments(REF)) == 1
    assert ownership_local.standing(desktop.registry, REF) == ownership_local.OWNER
    assert "checkpoint.resumed" in [name for name, _ in logged]


def test_resume_from_the_ticket_waits_at_the_first_gate_and_still_claims_the_item(
    tmp_path, provider, mapped
):
    """
    Scenario: resume from the ticket parks at the item's first human gate
      Given a work item with no ownership comment, on an instance that drives
        the process graph and holds nothing of the item
      When `checkpoint resume` runs on "desktop"
      Then the item waits at its first gate, as a first start does, with no session
      And the ownership comment is created, naming "desktop" as working

    Requirement: R6.4.
    """
    desktop = make_machine(tmp_path, "desktop", mapped, provider)

    report = desktop.resume(REF)

    assert report.ok and report.no_saved_work and report.sessions == ()
    assert desktop.tmux.spawns == []
    read = lease_of(desktop)
    assert (read.owner, read.state) == ("desktop", STATE_WORKING)
    assert ownership_local.standing(desktop.registry, REF) == ownership_local.OWNER


def test_resume_with_no_ownership_comment_uses_the_local_checkouts(
    tmp_path, provider, mapped
):
    """
    Scenario: resume with no ownership comment uses this instance's checkouts
      Given a work item with no ownership comment
      And instance "desktop" holds a checkout and a session record of it, whose
        process is gone
      When `checkpoint resume` runs on "desktop"
      Then the session is started again with its conversation in that checkout
      And the ownership comment is created, naming "desktop" and that checkout

    Requirement: R6.4, R6.9.
    """
    desktop = make_machine(tmp_path, "desktop", mapped, provider)
    mine = desktop.checkout(BRANCH)
    desktop.start(REF, mine, running=False)

    report = desktop.resume(REF)

    assert report.ok and report.created_comment and not report.no_saved_work
    assert desktop.tmux.spawns == [(REF, "", str(mine), True)]
    read = lease_of(desktop)
    assert (read.owner, read.state) == ("desktop", STATE_WORKING)
    assert read.checkouts == (Checkout.work_item("octo/repo", BRANCH),)


def test_resume_fails_when_the_ownership_comment_cannot_be_read(
    tmp_path, provider, mapped
):
    """
    Scenario: resume fails when ownership cannot be read
      Given the ticket does not answer
      When `checkpoint resume` runs on "desktop"
      Then it fails, says so, and starts nothing

    Requirement: R4.9.
    """
    desktop = make_machine(tmp_path, "desktop", mapped, provider)
    provider.fail = RuntimeError("the provider did not answer")

    report = desktop.resume(REF, take_over=True)

    assert not report.ok and report.reason == "unreadable"
    assert desktop.tmux.spawns == [] and not (desktop.root / "ws").exists()
