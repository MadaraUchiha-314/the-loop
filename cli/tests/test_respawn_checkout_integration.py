"""Integration tests: a respawn whose checkout is gone (issue-564).

Feature: A respawn re-prepares a missing checkout instead of stalling at the trust prompt
Requirement: docs/specs/issue-564/bugfix.md

`the-loop sessions cleanup` deletes a work item's checkout. A later event that
finds the session dead respawns it from the record, and the record still names
the deleted directory. Before the fix, tmux fell back to ``$HOME`` and the
harness stopped at its folder-trust prompt while the log said all was well.

Each scenario drives the real ``Dispatcher`` worker. The tmux double records
whether the directory it was asked to start in exists at that moment — the
fact the bug was about. The first scenario uses a real ``Workspace`` cloning a
local bare repository (git's ``insteadOf`` maps the repository's https URL to
it); the rest use a workspace stub, since the git work is issue-76's and has
its own tests.
"""

import subprocess
import time
from pathlib import Path

import pytest

from conftest import FakeTmux
from the_loop import eventlog
from the_loop.control import ControlConfig
from the_loop.harness.claude_code import ClaudeCodeAdapter
from the_loop.runner import TmuxResult
from the_loop.sessions import Session, SessionRegistry, WorkItemRef
from the_loop.trust import TrustConfig
from the_loop.webhook import dispatcher as dispatcher_module
from the_loop.webhook.dispatcher import Dispatcher, RoutingConfig
from the_loop.webhook.router import RoutedEvent
from the_loop.workspace import Workspace, WorkspaceError

REF = "github:octo/repo#15"
PR_REF = "github:octo/repo#16"


def wait_until(predicate, timeout=5.0, interval=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class AvailableClaudeAdapter(ClaudeCodeAdapter):
    """Real adapter, faked availability: the binary is never executed."""

    def is_available(self):
        return True


class DeadTmux(FakeTmux):
    """Every session is gone (the respawn path), and every spawn records
    whether its working directory existed when the harness was started."""

    def __init__(self):
        super().__init__()
        self.cwd_existed = []

    def deliver(self, session, prompt, timeout=None):
        return TmuxResult(ok=False, session_missing=True, error="gone")

    def spawn(
        self, work_item, adapter, prompt, cwd, session_id, timeout=None, resume=False
    ):
        self.cwd_existed.append(Path(cwd).is_dir())
        return super().spawn(
            work_item, adapter, prompt, cwd, session_id, timeout=timeout, resume=resume
        )


class RecordingWorkspace(Workspace):
    """A real root; ``prepare`` records its call and makes ``checkout`` (or raises)."""

    def __init__(self, root, checkout=None, error=None):
        super().__init__(root, strategy="clone")
        self.checkout = checkout
        self.error = error
        self.calls = []
        self.required = []

    def prepare(self, target, slug, *, branch=None, require_branch=False, timeout=None):
        self.calls.append((f"{target.owner}/{target.repo}", slug, branch))
        self.required.append(require_branch)
        if isinstance(self.error, BaseException):
            raise self.error
        if self.error is not None:
            raise WorkspaceError(self.error)
        path = self.checkout or self.clone_dir(target, slug)
        Path(path).mkdir(parents=True, exist_ok=True)
        return Path(path)


@pytest.fixture
def events(monkeypatch):
    """Every event the dispatcher emits, as (type, fields), in order."""
    seen = []
    real = eventlog.emit

    def record(event_type, *args, **fields):
        seen.append((event_type, fields))
        return real(event_type, *args, **fields)

    monkeypatch.setattr(eventlog, "emit", record)
    return seen


@pytest.fixture
def comments(monkeypatch):
    """Comments the dispatcher posts on a work item, as (ref, body)."""
    posted = []

    def post(item, body, api=None):
        posted.append((item.ref, body))
        return True, ""

    monkeypatch.setattr(dispatcher_module, "post_issue_comment", post)
    return posted


def make_dispatcher(tmp_path, tmux, workspace=None):
    return Dispatcher(
        registry=SessionRegistry(tmp_path / "sessions"),
        adapters={"claude": AvailableClaudeAdapter()},
        config=RoutingConfig(
            control=ControlConfig(require_start_command=False),
            portable_dir=str(tmp_path / "portable"),
            # The trust step is under test only where a scenario says so.
            harness_trust=TrustConfig(enabled=False),
        ),
        tmux_runner=tmux,
        workspace=workspace,
    )


def register(dispatcher, cwd, ref=REF):
    dispatcher.registry.register(
        Session(
            work_item=WorkItemRef.parse(ref),
            harness="claude",
            harness_session_id="5f0c9a8e-0d6c-4b8e-9a51-6d1c3c1e2f10",
            cwd=str(cwd),
            tmux_target=f"loop-{WorkItemRef.parse(ref).slug}",
        )
    )


def comment_event(delivery="c-1", ref=REF, repository="octo/repo"):
    number = WorkItemRef.parse(ref).number
    payload = {
        "action": "created",
        "repository": {"full_name": repository},
        "issue": {"number": number},
        "comment": {"id": 1, "body": "please look again", "user": {"login": "octo"}},
        "sender": {"login": "octo"},
    }
    return RoutedEvent(
        event="issue_comment",
        action="created",
        delivery_id=delivery,
        work_items=[WorkItemRef.parse(ref)],
        payload=payload,
    )


def pull_request_event(ref, repository, head, delivery="p-1"):
    payload = {
        "action": "synchronize",
        "repository": {"full_name": repository},
        "pull_request": {
            "number": WorkItemRef.parse(ref).number,
            "head": {"ref": head},
        },
        "sender": {"login": "octo"},
    }
    return RoutedEvent(
        event="pull_request",
        action="synchronize",
        delivery_id=delivery,
        work_items=[WorkItemRef.parse(ref)],
        payload=payload,
    )


def types(events):
    return [name for name, _ in events]


def _git(*args, cwd=None):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def origin(tmp_path, monkeypatch):
    """A local bare repository that git reaches as https://github.com/octo/repo.git."""
    seed = tmp_path / "seed"
    seed.mkdir()
    _git("init", "-q", "-b", "main", cwd=seed)
    (seed / "README.md").write_text("hello\n")
    _git("add", "README.md", cwd=seed)
    _git(
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-qm",
        "seed",
        cwd=seed,
    )
    bare = tmp_path / "origin.git"
    _git("clone", "-q", "--bare", str(seed), str(bare))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{bare.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://github.com/octo/repo.git")
    return bare


def test_a_respawn_after_cleanup_prepares_the_checkout_again(
    tmp_path, origin, events, comments
):
    """
    Feature: A respawn re-prepares a missing checkout
    Scenario: A respawn after cleanup prepares the checkout again before the harness starts
      Given a work item whose session record names a checkout that cleanup deleted
      And its tmux session is gone
      When a comment on the work item reaches the dispatcher
      Then the checkout is cloned again at the recorded path
      And `workspace.prepared` is emitted before the harness starts
      And the harness is started in a directory that exists
      And no comment about a failure is posted
    Requirement: docs/specs/issue-564/bugfix.md#requirement-1
    """
    workspace = Workspace(tmp_path / "ws", strategy="clone")
    ref = WorkItemRef.parse(REF)
    target = dispatcher_module.repo_target_from_payload(
        {"repository": {"full_name": "octo/repo"}}
    )
    assert target is not None
    recorded = workspace.clone_dir(target, ref.slug)
    assert not recorded.exists()  # cleanup deleted it
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux, workspace=workspace)
    register(dispatcher, recorded)

    dispatcher.handle(comment_event())
    assert wait_until(lambda: len(tmux.spawns) >= 1)
    dispatcher.stop()

    assert (recorded / "README.md").is_file()
    assert tmux.cwd_existed and all(tmux.cwd_existed)
    assert {cwd for _, _, cwd, _ in tmux.spawns} == {str(recorded)}
    names = types(events)
    assert "workspace.prepared" in names
    assert names.index("workspace.prepared") < names.index("session.respawned")
    prepared = dict(events[names.index("workspace.prepared")][1])
    assert prepared["respawn"] is True
    assert prepared["checkout"] == str(recorded)
    assert comments == []


def test_a_pull_request_event_in_the_same_repository_checks_out_its_head(
    tmp_path, events, comments
):
    """
    Feature: A respawn re-prepares a missing checkout
    Scenario: A pull request event in the session's own repository checks out its head branch
      Given a pull request that is its own work item, whose checkout is gone
      When a pull_request event for it, in the same repository, finds the session dead
      Then the checkout is prepared for that repository on the event's head branch
    Requirement: docs/specs/issue-564/bugfix.md#requirement-1
    """
    workspace = RecordingWorkspace(tmp_path / "ws")
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux, workspace=workspace)
    register(dispatcher, tmp_path / "gone", ref=PR_REF)

    dispatcher.handle(pull_request_event(PR_REF, "octo/repo", "feature/x"))
    assert wait_until(lambda: len(tmux.spawns) >= 1)
    dispatcher.stop()

    assert workspace.calls == [
        ("octo/repo", WorkItemRef.parse(PR_REF).slug, "feature/x")
    ]
    assert all(tmux.cwd_existed)


def test_a_payload_naming_another_repository_does_not_change_the_checkout(
    tmp_path, events, comments
):
    """
    Feature: A respawn re-prepares a missing checkout
    Scenario: A payload naming another repository does not change the checkout
      Given a work item in octo/repo whose checkout is gone
      When an event whose payload names evil/other, with a head branch, finds the session dead
      Then the checkout is prepared for octo/repo
      And no branch from the other repository is used
    Requirement: docs/specs/issue-564/bugfix.md#requirement-1
    """
    workspace = RecordingWorkspace(tmp_path / "ws")
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux, workspace=workspace)
    register(dispatcher, tmp_path / "gone")
    session = dispatcher.registry.find_by_work_item(WorkItemRef.parse(REF))
    assert session is not None
    # Driven at the respawn itself: the router would make this event another
    # work item's, but a payload reaching this session can still name anything.
    routed = pull_request_event(REF, "evil/other", "evil-branch")

    assert dispatcher._respawn_tmux(session, routed, "prompt") is True
    dispatcher.stop()

    assert workspace.calls == [("octo/repo", WorkItemRef.parse(REF).slug, None)]
    assert all(tmux.cwd_existed)


def test_a_prepared_directory_that_differs_is_used_and_recorded(
    tmp_path, events, comments
):
    """
    Feature: A respawn re-prepares a missing checkout
    Scenario: A prepared directory that differs from the record is used and recorded
      Given a work item whose recorded checkout is gone
      And the workspace now prepares it at another path
      When an event finds the session dead
      Then the harness starts in the prepared path
      And the session record names the prepared path
    Requirement: docs/specs/issue-564/bugfix.md#requirement-1
    """
    elsewhere = tmp_path / "elsewhere"
    workspace = RecordingWorkspace(tmp_path / "ws", checkout=elsewhere)
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux, workspace=workspace)
    register(dispatcher, tmp_path / "gone")

    dispatcher.handle(comment_event())
    assert wait_until(lambda: len(tmux.spawns) >= 1)
    dispatcher.stop()

    assert {cwd for _, _, cwd, _ in tmux.spawns} == {str(elsewhere)}
    record = dispatcher.registry.find_by_work_item(WorkItemRef.parse(REF))
    assert record is not None and record.cwd == str(elsewhere)


def test_a_respawn_whose_checkout_exists_runs_as_before(tmp_path, events, comments):
    """
    Feature: A respawn re-prepares a missing checkout
    Scenario: A respawn whose checkout exists runs exactly as before
      Given a work item whose recorded checkout exists
      When an event finds the session dead
      Then the workspace is not asked to prepare anything
      And the harness starts in the recorded checkout
    Requirement: docs/specs/issue-564/bugfix.md#requirement-1
    """
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    workspace = RecordingWorkspace(tmp_path / "ws")
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux, workspace=workspace)
    register(dispatcher, checkout)

    dispatcher.handle(comment_event())
    assert wait_until(lambda: len(tmux.spawns) >= 1)
    dispatcher.stop()

    assert workspace.calls == []
    assert {cwd for _, _, cwd, _ in tmux.spawns} == {str(checkout)}
    assert "workspace.prepared" not in types(events)
    assert "session.respawn_failed" not in types(events)


def _assert_failed_visibly(tmux, events, comments, reason, missing):
    assert tmux.spawns == []
    failed = [fields for name, fields in events if name == "session.respawn_failed"]
    assert len(failed) == 1
    assert failed[0]["reason"] == reason
    assert failed[0]["cwd"] == str(missing)
    assert failed[0]["will_retry"] is False
    assert "session.respawned" not in types(events)
    assert len(comments) == 1
    ref, body = comments[0]
    assert ref == REF
    assert str(missing) in body
    assert "<!-- the-loop:agent-comment -->" in body


def test_without_a_workspace_root_a_respawn_with_no_checkout_fails_visibly(
    tmp_path, events, comments
):
    """
    Feature: A respawn that cannot get a checkout fails visibly
    Scenario: Without a workspace root a respawn with no checkout fails visibly
      Given no routing.workspace.root
      And a work item whose recorded checkout is gone
      When an event finds the session dead
      Then no harness is started
      And `session.respawn_failed` names the directory and reason `no-workspace`
      And one marked comment on the work item says the checkout is gone
    Requirement: docs/specs/issue-564/bugfix.md#requirement-2
    """
    missing = tmp_path / "gone"
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux)
    register(dispatcher, missing)

    dispatcher.handle(comment_event())
    assert wait_until(lambda: comments)
    dispatcher.stop()

    _assert_failed_visibly(tmux, events, comments, "no-workspace", missing)


def test_a_workspace_failure_fails_the_respawn_visibly(tmp_path, events, comments):
    """
    Feature: A respawn that cannot get a checkout fails visibly
    Scenario: A workspace failure fails the respawn visibly
      Given a workspace whose prepare step fails
      And a work item whose recorded checkout is gone
      When an event finds the session dead
      Then no harness is started
      And `session.respawn_failed` carries reason `workspace-failed` and the git error
      And one marked comment on the work item says the checkout is gone
    Requirement: docs/specs/issue-564/bugfix.md#requirement-2
    """
    missing = tmp_path / "gone"
    workspace = RecordingWorkspace(tmp_path / "ws", error="git clone exited 128")
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux, workspace=workspace)
    register(dispatcher, missing)

    dispatcher.handle(comment_event())
    assert wait_until(lambda: comments)
    dispatcher.stop()

    _assert_failed_visibly(tmux, events, comments, "workspace-failed", missing)
    failed = [fields for name, fields in events if name == "session.respawn_failed"]
    assert "git clone exited 128" in failed[0]["error"]


def test_a_session_whose_repository_cannot_be_named_fails_visibly(
    tmp_path, events, comments, monkeypatch
):
    """
    Feature: A respawn that cannot get a checkout fails visibly
    Scenario: A session whose repository cannot be named fails visibly
      Given a work item whose repository cannot be resolved
      And its recorded checkout is gone
      When an event finds the session dead
      Then no harness is started and the workspace is not asked
      And `session.respawn_failed` carries reason `no-repository`
    Requirement: docs/specs/issue-564/bugfix.md#requirement-2
    """
    missing = tmp_path / "gone"
    workspace = RecordingWorkspace(tmp_path / "ws")
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux, workspace=workspace)
    register(dispatcher, missing)
    monkeypatch.setattr(dispatcher_module, "_repo_payload", lambda item, cfg=None: {})

    dispatcher.handle(comment_event())
    assert wait_until(lambda: comments)
    dispatcher.stop()

    assert workspace.calls == []
    _assert_failed_visibly(tmux, events, comments, "no-repository", missing)


def test_a_failed_respawn_is_not_retried_and_each_event_posts_one_comment(
    tmp_path, events, comments
):
    """
    Feature: A respawn that cannot get a checkout fails visibly
    Scenario: A failed respawn is not retried and each event posts one comment
      Given a work item whose checkout is gone and cannot be prepared
      When the same delivery arrives twice
      Then it is handled once, with one comment
      When a new event arrives
      Then the respawn is tried again, with one more comment
    Requirement: docs/specs/issue-564/bugfix.md#requirement-2
    """
    missing = tmp_path / "gone"
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux)
    register(dispatcher, missing)

    dispatcher.handle(comment_event(delivery="c-1"))
    assert wait_until(lambda: len(comments) == 1)
    dispatcher.handle(comment_event(delivery="c-1"))
    dispatcher.handle(comment_event(delivery="c-2"))
    assert wait_until(lambda: len(comments) == 2)
    dispatcher.stop()

    assert len(comments) == 2
    assert types(events).count("session.respawn_failed") == 2
    assert tmux.spawns == []


def test_a_pull_request_session_that_cannot_respawn_tells_the_work_item(
    tmp_path, events, comments, monkeypatch
):
    """
    Feature: A respawn that cannot get a checkout fails visibly
    Scenario: A pull request's own session that cannot respawn tells the work item's session
      Given a pull request endpoint of work item #15 whose checkout is gone
      And no workspace root
      When its respawn is attempted
      Then nothing is spawned
      And the work item's own session is told `respawn-failed`
      And the comment is posted on the work item
    Requirement: docs/specs/issue-564/bugfix.md#requirement-2
    """
    missing = tmp_path / "gone"
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux)
    notices = []
    monkeypatch.setattr(
        dispatcher,
        "_notify_owner",
        lambda owner, pr, transition, **facts: notices.append(
            (owner.ref, pr.ref, transition)
        ),
    )
    endpoint = Session(
        work_item=WorkItemRef.parse(PR_REF),
        harness="claude",
        harness_session_id="5f0c9a8e-0d6c-4b8e-9a51-6d1c3c1e2f10",
        cwd=str(missing),
        tmux_target="loop-pr",
    )

    ok = dispatcher._respawn_tmux(
        endpoint, comment_event(ref=PR_REF), "prompt", owner=WorkItemRef.parse(REF)
    )
    dispatcher.stop()

    assert ok is False
    assert tmux.spawns == []
    assert notices == [(REF, PR_REF, "respawn-failed")]
    assert [ref for ref, _ in comments] == [REF]


def test_a_pull_request_session_in_its_work_items_repository_requires_its_branch(
    tmp_path, events, comments
):
    """
    Feature: A respawn re-prepares a missing checkout
    Scenario: A pull request's own session in its work item's repository requires its branch
      Given pull request #16 of work item #15, both in octo/repo, with a session of its own
      And its checkout is gone
      When a pull_request event for it finds that session dead
      Then the checkout is prepared on the pull request's head branch
      And the workspace is told a default-branch fallback is not acceptable
      And a work item's own session never requires a branch
    Requirement: docs/specs/issue-564/bugfix.md#requirement-1
    """
    workspace = RecordingWorkspace(tmp_path / "ws")
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux, workspace=workspace)
    endpoint = Session(
        work_item=WorkItemRef.parse(PR_REF),
        harness="claude",
        harness_session_id="5f0c9a8e-0d6c-4b8e-9a51-6d1c3c1e2f10",
        cwd=str(tmp_path / "gone-pr"),
        tmux_target="loop-pr",
    )
    own = Session(
        work_item=WorkItemRef.parse(REF),
        harness="claude",
        harness_session_id="5f0c9a8e-0d6c-4b8e-9a51-6d1c3c1e2f10",
        cwd=str(tmp_path / "gone-own"),
        tmux_target="loop-own",
    )
    routed = pull_request_event(PR_REF, "octo/repo", "feature/x")

    dispatcher._respawn_tmux(endpoint, routed, "prompt", owner=WorkItemRef.parse(REF))
    dispatcher._respawn_tmux(own, comment_event(), "prompt")
    dispatcher.stop()

    assert workspace.calls[0] == (
        "octo/repo",
        WorkItemRef.parse(PR_REF).slug,
        "feature/x",
    )
    assert workspace.required == [True, False]


def test_a_filesystem_error_fails_the_respawn_visibly(tmp_path, events, comments):
    """
    Feature: A respawn that cannot get a checkout fails visibly
    Scenario: A filesystem error while preparing the checkout fails the respawn visibly
      Given a workspace whose prepare step raises PermissionError (a read-only or full disk)
      And a work item whose recorded checkout is gone
      When an event finds the session dead
      Then no harness is started
      And `session.respawn_failed` carries reason `workspace-failed`
      And one marked comment on the work item says the checkout is gone
    Requirement: docs/specs/issue-564/bugfix.md#requirement-2
    """
    missing = tmp_path / "gone"
    workspace = RecordingWorkspace(
        tmp_path / "ws", error=PermissionError(13, "Permission denied")
    )
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux, workspace=workspace)
    register(dispatcher, missing)

    dispatcher.handle(comment_event())
    assert wait_until(lambda: comments)
    dispatcher.stop()

    _assert_failed_visibly(tmux, events, comments, "workspace-failed", missing)


def test_the_error_in_the_comment_is_fenced(tmp_path, events, comments):
    """
    Feature: A respawn that cannot get a checkout fails visibly
    Scenario: Text from git in the comment cannot render as a mention or a link
      Given a workspace failure whose message repeats a branch name chosen by a fork's author
      When the respawn fails and the comment is posted
      Then the error sits inside one fenced code block
      And a triple backtick in it cannot close that block early
    Requirement: docs/specs/issue-564/bugfix.md#requirement-2
    """
    hostile = "no clone on branch '@octo/team-```-[x](https://evil.example)'"
    workspace = RecordingWorkspace(tmp_path / "ws", error=hostile)
    tmux = DeadTmux()
    dispatcher = make_dispatcher(tmp_path, tmux, workspace=workspace)
    register(dispatcher, tmp_path / "gone")

    dispatcher.handle(comment_event())
    assert wait_until(lambda: comments)
    dispatcher.stop()

    _, body = comments[0]
    before, fence_open, rest = body.partition("```text\n")
    assert fence_open, body
    inside, fence_close, after = rest.partition("\n```")
    assert fence_close, body
    assert "@octo/team" in inside and "evil.example" in inside
    assert "@octo" not in before + after and "evil.example" not in before + after
    assert "```" not in inside
