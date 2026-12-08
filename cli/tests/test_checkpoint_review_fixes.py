"""Regression tests for the code-review findings on checkpoint save / resume (issue-566).

Feature: A work item moves between instances through its ticket and its git remote
Requirement: docs/specs/issue-566/requirements.md

One test, or a small group, per finding. Each builds its machines with
:func:`checkpoint_machines.make_machine`: real git checkouts cloned from one bare
remote in ``tmp_path``, one in-memory ticket, and a tmux double. Nothing reaches
the network and nothing starts tmux or a harness.
"""

from __future__ import annotations

import inspect
import subprocess as _subprocess
import threading

import pytest
from checkpoint_fakes import FakeLeaseProvider
from checkpoint_instances import (
    FakeRunner,
    commit_file,
    git,
    isolate_git,
    make_remote,
)
from checkpoint_machines import ModelAdapter, make_machine, map_origin, write_state

from the_loop import checkpoint_git, ownership, ownership_local, strings
from the_loop.core import checkpoint
from the_loop.harness.base import HarnessAdapter
from the_loop.harness.claude_code import ClaudeCodeAdapter
from the_loop.harness.codex_agent import CodexAdapter
from the_loop.codex_support import conversation_marker
from the_loop.ownership import STATE_SAVED, Checkout, Lease
from the_loop.sessions import Session, SessionRegistry, WorkItemRef
from the_loop.workspace import Workspace

REF = "github:octo/repo#15"
PR_REF = "github:octo/repo#17"
BRANCH = "the-loop/issue-15"
PR_BRANCH = "the-loop/issue-15-impl"
CHANGED = "2026-12-07T18:02:11Z"
LAUNCH_ID = "11111111-2222-4333-8444-555555555555"


@pytest.fixture
def move(tmp_path, monkeypatch):
    """Two machines on one ticket and one bare remote, which git also reaches
    as the work item's GitHub repository. ``move.git`` lists every git command
    run since it was last cleared."""
    isolate_git(monkeypatch, tmp_path)
    remote = make_remote(tmp_path)
    map_origin(monkeypatch, remote)
    ticket = FakeLeaseProvider()

    class Move:
        provider = ticket
        origin = remote
        git: list = []

        @staticmethod
        def machine(name, **kwargs):
            return make_machine(tmp_path, name, remote, ticket, **kwargs)

        @staticmethod
        def saved_by(owner, *checkouts, state="saved"):
            body = ownership.render(Lease(owner, state, CHANGED, tuple(checkouts)))
            return ticket.post(REF, body, "the-loop-bot")

    run = _subprocess.run

    def spy(argv, *args, **kwargs):
        if isinstance(argv, (list, tuple)) and argv and argv[0] == "git":
            Move.git.append([str(word) for word in argv])
        return run(argv, *args, **kwargs)

    monkeypatch.setattr(_subprocess, "run", spy)
    return Move


def lease_of(machine, ref=REF):
    return machine.store.read(ref, full=True)


def saved_item(laptop, state=None):
    """The item saved by ``laptop``; ``state`` is its pushed state file."""
    work = laptop.checkout(BRANCH)
    if state is not None:
        write_state(work, "issue-15", state)
    laptop.start(REF, work)
    assert laptop.save(REF).ok
    return work


# -- A1: no harness starts a turn before the lease names this instance ----------------


def test_a1_codex_is_started_idle_and_the_first_prompt_carries_the_marker():
    """An empty prompt adds no word to the Codex argv: the TUI starts idle. The
    conversation marker travels in the first prompt typed into it instead."""
    adapter = CodexAdapter(extra_args=["--sandbox", "workspace-write"])

    assert adapter.interactive_argv("", LAUNCH_ID) == [
        "--sandbox",
        "workspace-write",
    ]
    marker = conversation_marker(LAUNCH_ID)
    assert adapter.first_prompt("do the loop", LAUNCH_ID) == (
        "do the loop\n\n" + marker
    )
    # A start with a prompt is what it was: the marker is in that prompt.
    assert adapter.interactive_argv("do the loop", LAUNCH_ID)[-1] == (
        "do the loop\n\n" + marker
    )


def test_a1_a_harness_with_a_preassigned_id_types_the_prompt_unchanged():
    assert HarnessAdapter().first_prompt("go", LAUNCH_ID) == "go"
    assert ClaudeCodeAdapter().first_prompt("go", LAUNCH_ID) == "go"


class MarkerAdapter(ModelAdapter):
    """A harness that mints its own conversation id, as Codex does: the id is
    found from a marker in the first prompt, and not before one was typed."""

    def __init__(self, tmux):
        super().__init__()
        self._tmux = tmux

    def interactive_argv(self, prompt, session_id):
        return [prompt] if prompt else []

    def first_prompt(self, prompt, session_id):
        return f"{prompt}\n\n[marker {session_id}]"

    def resolve_session_id(self, cwd, session_id):
        marked = any(f"[marker {session_id}]" in text for _, text in self._tmux.pastes)
        return "native-conversation" if marked else ""


def test_a1_a_new_session_of_a_self_naming_harness_is_marked_in_its_first_prompt(
    move,
):
    """
    Scenario: resume starts a harness that names its own conversation
      Given instance "laptop" saved the item
      And the harness on "desktop" finds a conversation by a marker in its first prompt
      When `checkpoint resume` runs on "desktop"
      Then the harness is started with no prompt
      And the first prompt pasted, after the lease names "desktop", carries the marker
      And the conversation id the harness resolves from it is recorded

    Requirement: R6.10, R6.12.
    """
    laptop, desktop = move.machine("laptop"), move.machine("desktop")
    saved_item(laptop)
    desktop.dispatcher.adapters["claude"] = MarkerAdapter(desktop.tmux)

    report = desktop.resume(REF)

    assert report.ok
    [(_, prompt, _, _)] = desktop.tmux.spawns
    assert prompt == ""
    first, _told = desktop.tmux.pasted_into(desktop.target(REF))
    assert "/the-loop:work-on" in first and "[marker " in first
    record = desktop.registry.find_by_work_item(REF)
    assert record.harness_session_id == "native-conversation"


# -- A2: unfinished work is never pushed to the default branch ------------------------


@pytest.mark.parametrize("work", ["a change", "a commit"])
def test_a2_save_refuses_a_checkout_on_the_default_branch_that_has_work(move, work):
    """
    Scenario: save refuses a checkout on the default branch that has work
      Given a checkout of the item that is on the remote's default branch
      And it holds a change, or a commit the remote lacks
      When `checkpoint save` runs
      Then that checkout fails, with the reason that it is on the default branch
      And nothing is committed and nothing is pushed
      And the ownership comment is unchanged

    Requirement: R2.9.
    """
    laptop = move.machine("laptop")
    main = laptop.checkout("main")
    if work == "a change":
        (main / "notes.txt").write_text("half an idea\n", encoding="utf-8")
    else:
        commit_file(main, "done.py", "print('done')\n", "never pushed")
    laptop.start(REF, main)
    head = git(main, "rev-parse", "HEAD")
    on_remote = git(move.origin, "rev-parse", "refs/heads/main")
    writes = move.provider.writes
    move.git.clear()

    report = laptop.save(REF)

    assert not report.ok and report.outcome == "failed"
    [row] = report.checkouts
    assert row.reason == "default-branch" and not row.checkpoint_commit
    assert "default branch" in row.error and "create a branch" in row.error
    assert git(main, "rev-parse", "HEAD") == head
    assert git(move.origin, "rev-parse", "refs/heads/main") == on_remote
    commands = {argv[3] if argv[1] == "-C" else argv[1] for argv in move.git}
    assert not commands & {"commit", "push", "add"}
    assert move.provider.writes == writes
    if work == "a change":
        assert (main / "notes.txt").exists()
        assert "notes.txt" in git(main, "status", "--porcelain=v1")


def test_a2_a_clean_checkout_on_the_default_branch_is_listed_and_not_pushed(move):
    """
    Scenario: save lists a clean checkout on the default branch
      Given a checkout of the item on the remote's default branch, with nothing
        to commit and nothing to push
      When `checkpoint save` runs
      Then the item is saved and the checkout is listed
      And no commit is made and no push runs

    Requirement: R2.5.
    """
    laptop = move.machine("laptop")
    main = laptop.checkout("main")
    laptop.start(REF, main)
    head = git(main, "rev-parse", "HEAD")
    move.git.clear()

    report = laptop.save(REF)

    assert report.ok, report
    [row] = report.checkouts
    assert (row.branch, row.pushed_head, row.checkpoint_commit) == ("main", head, False)
    commands = {argv[3] if argv[1] == "-C" else argv[1] for argv in move.git}
    assert not commands & {"commit", "push", "add"}
    assert lease_of(laptop).checkouts == (Checkout.work_item("octo/repo", "main"),)


# -- A3: a pull request from the pushed state file is used only where trusted ---------


@pytest.mark.parametrize(
    "evil", ["github:evil/repo#1", "github:ghe.evil.example/octo/repo#17"]
)
def test_a3_a_pull_request_in_a_repository_this_instance_does_not_know_is_refused(
    move, evil
):
    """
    Scenario: abuse case 2 — the pushed state file names a pull request elsewhere
      Given instance "laptop" saved the item
      And the pushed state file lists a pull request in another owner's
        repository, or on another host
      When `checkpoint resume` runs on "desktop"
      Then that pull request is refused by name and the item is not resumed
      And no git command and no API call names that repository
      And no session is started and the ownership comment is unchanged

    Requirement: docs/specs/issue-566/requirements.md#security-considerations (abuse case 2)
    """
    laptop, desktop = move.machine("laptop"), move.machine("desktop")
    number = WorkItemRef.parse(evil).number
    saved_item(
        laptop,
        {"sessionPerPr": "always", "pullRequests": [{"ref": evil, "number": number}]},
    )
    writes = move.provider.writes
    move.git.clear()

    report = desktop.resume(REF)

    assert not report.ok and report.outcome == "failed"
    refused = [c for c in report.checkouts if not c.ok]
    assert [(c.label, c.reason) for c in refused] == [
        (f"PR #{number}", "repository-not-allowed")
    ]
    assert f"PR #{number}" in checkpoint.render_resume(report)
    assert not any("evil" in word for argv in move.git for word in argv)
    assert [call for call in desktop.github.calls if call[0] == "get_pull"] == []
    assert desktop.tmux.pastes == []
    assert desktop.registry.find_by_work_item(REF) is None
    assert move.provider.writes == writes
    assert lease_of(desktop).owner == "laptop"


def test_a3_a_lease_line_cannot_borrow_a_repository_from_the_pushed_state_file(move):
    """The pushed file is no allow-list: a ``Checkout:`` line of the lease that
    names a repository only the pushed file knows is refused too."""
    laptop, desktop = move.machine("laptop"), move.machine("desktop")
    work = laptop.checkout(BRANCH)
    write_state(
        work,
        "issue-15",
        {
            "sessionPerPr": "always",
            "pullRequests": [{"ref": "github:evil/repo#1", "number": 1}],
        },
    )
    move.saved_by(
        "laptop",
        Checkout.work_item("octo/repo", BRANCH),
        Checkout.pull_request(1, "evil/repo", "payload"),
    )
    move.git.clear()

    report = desktop.resume(REF)

    assert not report.ok
    assert "repository-not-allowed" in [c.reason for c in report.checkouts]
    assert not any("evil" in word for argv in move.git for word in argv)
    assert desktop.github.calls == [] and desktop.tmux.spawns == []


def test_a3_a_repository_this_instance_declares_may_hold_a_pull_request(move):
    """A repository in this instance's own ``repositories`` list is one it is
    configured to work with: a pull request there is looked up."""
    declared = {"repositories": ["octo/other"]}
    laptop = move.machine("laptop")
    desktop = move.machine("desktop", cli=declared)
    saved_item(
        laptop,
        {
            "sessionPerPr": "always",
            "pullRequests": [{"ref": "github:octo/other#3", "number": 3}],
        },
    )
    desktop.open_pull_request("github:octo/other#3", "feature", state="closed")

    report = desktop.resume(REF)

    assert report.ok, report
    assert [call[0] for call in desktop.github.calls] == ["get_pull"]
    assert [s.ref for s in report.sessions] == [REF]


# -- A4: every exit before the lease write closes what this run started ---------------


def test_a4_an_interrupt_before_the_lease_write_closes_the_sessions_it_started(
    move, monkeypatch
):
    """
    Scenario: resume is interrupted between the first start and the lease write
      Given instance "laptop" saved the item
      When `checkpoint resume` on "desktop" is interrupted after it started a harness
      Then the harness this run started is closed
      And "desktop" holds no session record of the item and the lease is unchanged

    Requirement: R6.13.
    """
    laptop, desktop = move.machine("laptop"), move.machine("desktop")
    saved_item(laptop)

    def interrupted(self, *args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(checkpoint._Resume, "_write_lease", interrupted)

    with pytest.raises(KeyboardInterrupt):
        desktop.resume(REF)

    assert desktop.tmux.spawns and desktop.tmux.killed == [desktop.target(REF)]
    assert desktop.tmux.pastes == []
    assert desktop.registry.find_by_work_item(REF) is None
    assert (lease_of(desktop).owner, lease_of(desktop).state) == ("laptop", STATE_SAVED)


def test_a4_an_error_while_a_session_is_built_closes_the_ones_already_started(
    move, monkeypatch
):
    laptop, desktop = move.machine("laptop"), move.machine("desktop")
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
    desktop.open_pull_request(PR_REF, PR_BRANCH)
    spawn = desktop.tmux.spawn

    def broken(work_item, *args, **kwargs):
        if work_item.ref == PR_REF:
            raise RuntimeError("tmux went away")
        return spawn(work_item, *args, **kwargs)

    desktop.tmux.spawn = broken

    with pytest.raises(RuntimeError):
        desktop.resume(REF)

    assert desktop.tmux.killed == [desktop.target(REF)]
    assert desktop.registry.find_by_work_item(REF) is None


# -- A5: a pull request whose branch lives in a fork ----------------------------------


@pytest.mark.parametrize("head_repo", [{"full_name": "contributor/repo"}, None])
def test_a5_a_fork_pull_request_gets_no_checkout_and_does_not_fail_the_item(
    move, head_repo
):
    """
    Scenario: resume meets a pull request whose branch lives in a fork
      Given instance "laptop" saved the item, which has a pull request with its
        own session
      And the provider says the pull request's head is in another repository
      When `checkpoint resume` runs on "desktop"
      Then the item is resumed
      And the pull request gets no checkout and no session, and is reported by
        name with the reason that its branch lives in a fork
      And the base repository's branch of the same name is not checked out for it

    Requirement: R6.6.
    """
    laptop, desktop = move.machine("laptop"), move.machine("desktop")
    work = laptop.checkout(BRANCH)
    # The base repository has a branch of the same name as the fork's head.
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
    desktop.open_pull_request(PR_REF, PR_BRANCH)
    pull = desktop.github.pulls[("octo", "repo", 17)]
    pull["head"] = {"ref": PR_BRANCH, "repo": head_repo}
    pull["base"] = {"ref": "main", "repo": {"full_name": "octo/repo"}}

    report = desktop.resume(REF)

    assert report.ok, report
    assert [s.ref for s in report.sessions] == [REF]
    [skipped] = [c for c in report.checkouts if c.label == "PR #17"]
    assert skipped.ok and skipped.skipped == "fork" and not skipped.path
    text = checkpoint.render_resume(report)
    assert "PR #17" in text and "fork" in text
    assert [ref for ref, _, _, _ in desktop.tmux.spawns] == [REF]
    assert lease_of(desktop).checkouts == (Checkout.work_item("octo/repo", BRANCH),)


# -- A6: a local branch with unpushed commits is never reset --------------------------


def test_a6_a_local_branch_with_commits_the_remote_lacks_is_never_reset(move):
    """
    Scenario: resume would build a worktree over a local branch with unpushed commits
      Given instance "laptop" saved the item
      And "desktop" uses worktrees, and its clone holds a local branch of the
        lease's name with a commit the remote branch lacks, and no worktree
      When `checkpoint resume` runs on "desktop"
      Then the checkout is named and refused
      And the local branch still points at its unpushed commit

    Requirement: R6.16.
    """
    laptop, desktop = move.machine("laptop"), move.machine("desktop")
    saved_item(laptop)
    workspace = Workspace(desktop.root / "ws", strategy="worktree")
    desktop.dispatcher.workspace = workspace
    primary = desktop.root / "ws" / "github.com" / "octo" / "repo"
    primary.parent.mkdir(parents=True)
    _subprocess.run(
        ["git", "clone", "-q", "https://github.com/octo/repo.git", str(primary)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    git(primary, "config", "user.name", "Test Operator")
    git(primary, "config", "user.email", "operator@example.invalid")
    git(primary, "checkout", "-q", "-b", BRANCH, f"origin/{BRANCH}")
    unpushed = commit_file(primary, "mine.txt", "mine\n", "never pushed")
    git(primary, "checkout", "-q", "main")

    report = desktop.resume(REF)

    assert git(primary, "rev-parse", f"refs/heads/{BRANCH}") == unpushed
    assert not report.ok and report.outcome == "failed"
    [row] = report.checkouts
    assert row.reason == "local-work" and str(primary) in (row.path + row.error)
    assert desktop.tmux.spawns == []
    assert lease_of(desktop).owner == "laptop"


# -- A7: --all never selects an item this instance stood down from --------------------


def test_a7_resume_all_never_selects_a_stood_down_item(tmp_path):
    """After a reboot no tmux session runs. An item another instance took is
    still that instance's: ``resume --all`` leaves it out."""
    runner = FakeRunner()
    registry = SessionRegistry(tmp_path / "local")
    for number in (1, 2, 3):
        item = WorkItemRef.parse(f"github:octo/repo#{number}")
        registry.register(
            Session(
                work_item=item,
                harness="claude",
                harness_session_id=f"conv-{number}",
                cwd=str(tmp_path),
                tmux_target=f"loop-{item.slug}",
            )
        )
    ownership_local.mark_owner(registry, "github:octo/repo#1", owner="desktop")
    ownership_local.mark_stood_down(registry, "github:octo/repo#2", owner="laptop")
    ownership_local.mark_saved(registry, "github:octo/repo#3", owner="desktop")

    selected = checkpoint.select_for_resume(registry=registry, runner=runner)

    assert selected == ["github:octo/repo#1", "github:octo/repo#3"]
    assert "stood down" in (inspect.getdoc(checkpoint.select_for_resume) or "")
    assert "stood down" in strings.t("cli.checkpoint.resume.all.help")


# -- A8: a first start that fails leaves nothing running and nothing claimed ----------


@pytest.mark.parametrize("before", ["unknown", "saved"])
def test_a8_a_failed_first_start_closes_its_session_and_restores_the_standing(
    move, monkeypatch, before
):
    """
    Scenario: resume starts the item from its ticket and cannot claim it
      Given a work item with no ownership comment and nothing of it on "desktop"
      When `checkpoint resume` starts it and the ownership comment cannot be claimed
      Then the run fails
      And the session it started is closed
      And this instance's standing for the item is what it was before

    Requirement: R6.4, R6.13.
    """
    desktop = move.machine("desktop", graph=False)
    if before == "saved":
        ownership_local.mark_saved(desktop.registry, REF, owner="desktop")
    monkeypatch.setattr(
        checkpoint._Resume, "_claim_after_start", lambda self: "it was lost"
    )

    report = desktop.resume(REF)

    assert not report.ok and report.outcome == "failed"
    assert [ref for ref, _, _, _ in desktop.tmux.spawns] == [REF]
    assert desktop.tmux.killed == [desktop.target(REF)]
    assert desktop.registry.find_by_work_item(REF) is None
    assert ownership_local.standing(desktop.registry, REF) == before


# -- A9: a hostile pushed state file is a refusal, never an exception ------------------


@pytest.mark.parametrize(
    "content",
    [
        '{"workItem": "issue-15", "nodes": [1]}',
        "[1, 2, 3]",
        "{ this is not json",
        '{"workItem": "issue-15", "padding": "' + "x" * (5 * 1024 * 1024) + '"}',
    ],
    ids=["nodes-is-a-list", "a-list", "not-json", "huge"],
)
def test_a9_a_pushed_state_file_that_cannot_be_read_is_a_clean_refusal(move, content):
    """
    Scenario: the pushed state file cannot be read or interpreted
      Given instance "laptop" pushed a state file that is not a state document,
        or is larger than a state file can be
      When `checkpoint resume` runs on "desktop"
      Then it fails with the reason that the state file could not be read
      And no session is started and the ownership comment is unchanged

    Requirement: R6.13, abuse case 8.
    """
    laptop, desktop = move.machine("laptop"), move.machine("desktop")
    work = laptop.checkout(BRANCH)
    commit_file(work, "docs/specs/issue-15/work-item-state.json", content, "state")
    git(work, "push", "-q", "origin", "HEAD")
    move.saved_by("laptop", Checkout.work_item("octo/repo", BRANCH))
    writes = move.provider.writes

    report = desktop.resume(REF)

    assert not report.ok and report.outcome == "failed"
    assert report.reason == "state-unreadable"
    assert "work-item-state.json" in report.detail
    assert desktop.tmux.spawns == [] and desktop.tmux.pastes == []
    assert move.provider.writes == writes


# -- A11, A13: one implementation, in checkpoint_git -----------------------------------


def test_a11_git_runs_in_one_place_and_a_commit_id_has_one_grammar(move):
    laptop = move.machine("laptop")
    work = laptop.checkout(BRANCH)
    git(work, "remote", "set-url", "origin", "git@github.com:Octo/Repo.git")

    assert checkpoint_git.origin_repository(work) == "Octo/Repo"
    assert checkpoint_git.origin_repository(move.origin.parent / "nowhere") == ""
    assert checkpoint_git.is_commit_id("a" * 40) and checkpoint_git.is_commit_id(
        "b" * 64
    )
    assert not checkpoint_git.is_commit_id("a" * 39)
    assert not checkpoint_git.is_commit_id(None)
    assert not hasattr(checkpoint, "subprocess")
    assert not hasattr(checkpoint, "_COMMIT_ID_RE")
    assert not hasattr(checkpoint, "_origin_repository")


def test_a13_no_caller_can_turn_the_repository_hooks_on():
    for function in (checkpoint_git.checkpoint_commit, checkpoint_git.push):
        assert "run_hooks" not in inspect.signature(function).parameters


# -- A12: a reason is a code; the sentence comes from the catalogue --------------------


@pytest.mark.parametrize(
    "name,code",
    [
        ("-x", "leading-dash"),
        ("a..b", "dot-sequence"),
        ("a b", "forbidden-character"),
        ("", "empty"),
        ("a/", "empty-component"),
        ("a.lock", "bad-component"),
    ],
)
def test_a12_a_refused_name_carries_a_code_and_is_worded_by_the_catalogue(name, code):
    with pytest.raises(checkpoint_git.InvalidRefNameError) as raised:
        checkpoint_git.validate_ref_name(name)

    assert raised.value.code == code
    reason, text = checkpoint._git_failure(raised.value)
    assert reason == "invalid-name"
    assert strings.section("checkpoint.invalid")[code].split("{")[0] in text
    assert strings.section("checkpoint.kind")["ref-name"] in text


def test_a12_a_branch_with_no_commit_is_worded_by_the_catalogue(tmp_path, monkeypatch):
    isolate_git(monkeypatch, tmp_path)
    empty = tmp_path / "empty"
    _subprocess.run(
        ["git", "init", "-q", "-b", "work", str(empty)], check=True, timeout=30
    )

    with pytest.raises(checkpoint_git.GitCommandError) as raised:
        checkpoint_git.push(empty)

    assert raised.value.code == "no-commit"
    _, text = checkpoint._git_failure(raised.value)
    assert text == strings.t("checkpoint.failure.no-commit", branch="work")


@pytest.mark.parametrize("verb", ["save", "resume"])
def test_a12_the_text_of_an_exception_is_not_the_explanation(monkeypatch, verb):
    def broken(ref, **kwargs):
        raise RuntimeError("/home/operator/secret/path went wrong")

    monkeypatch.setattr(checkpoint, verb, broken)
    entry = checkpoint.save_items if verb == "save" else checkpoint.resume_items

    document = entry(REF, config={"instance": {"name": "desktop"}})

    [item] = document["items"]
    assert item["outcome"] == "error" and not document["ok"]
    assert "secret" not in item["detail"] and "RuntimeError" in item["detail"]


# -- the item's lock: save and resume of one item never interleave ---------------------


def test_save_holds_the_items_lock_from_the_pause_to_the_lease_write(move, monkeypatch):
    """
    Scenario: resume of an item runs on a machine while save of it is running
      Given `checkpoint save` of the item is running on "laptop"
      When `checkpoint resume` of the same item runs on "laptop"
      Then it refuses, saying another checkpoint command is running for the item
      And the save completes as if it ran alone

    Requirement: R2.8, R6.13.
    """
    laptop = move.machine("laptop")
    work = laptop.checkout(BRANCH)
    (work / "notes.txt").write_text("half an idea\n", encoding="utf-8")
    laptop.start(REF, work)
    seen = {}
    push = checkpoint_git.push

    def push_while_a_resume_runs(checkout, **kwargs):
        def other():
            seen["resume"] = laptop.resume(REF, lock_seconds=0.05)

        thread = threading.Thread(target=other)
        thread.start()
        thread.join(timeout=30)
        return push(checkout, **kwargs)

    monkeypatch.setattr(checkpoint_git, "push", push_while_a_resume_runs)

    saved = laptop.save(REF)

    assert saved.ok
    refused = seen["resume"]
    assert refused.outcome == "refused" and refused.reason == "lock-timeout"
    assert "another checkpoint command is running" in refused.detail
    assert laptop.tmux.spawns == [] and laptop.tmux.pastes == []
    assert (lease_of(laptop).owner, lease_of(laptop).state) == ("laptop", STATE_SAVED)
    assert laptop.registry.find_by_work_item(REF).is_paused


def test_save_refuses_while_another_checkpoint_command_holds_the_item(move):
    laptop = move.machine("laptop")
    work = laptop.checkout(BRANCH)
    laptop.start(REF, work)
    held, release = threading.Event(), threading.Event()

    def holder():
        with ownership_local.item_lock(laptop.registry, REF, timeout=5):
            held.set()
            release.wait(timeout=30)

    thread = threading.Thread(target=holder)
    thread.start()
    try:
        assert held.wait(timeout=10)
        report = laptop.save(REF, lock_seconds=0.05)
    finally:
        release.set()
        thread.join(timeout=30)

    assert report.outcome == "refused" and report.reason == "lock-timeout"
    assert "another checkpoint command is running" in report.detail
    assert not laptop.registry.find_by_work_item(REF).is_paused
    assert lease_of(laptop).absent
