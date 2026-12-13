"""Unit + integration tests for the clone-and-worktree workspace (issue-76).

Spec: docs/specs/issue-76/design.md (decision-034).
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from the_loop.control import ControlConfig
from the_loop.workspace import (
    RepoTarget,
    Workspace,
    WorkspaceError,
    repo_target_from_payload,
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


# -- helpers ------------------------------------------------------------------


def _git(args, cwd):
    env_args = [
        "-c",
        "user.email=test@the-loop.dev",
        "-c",
        "user.name=the-loop test",
        "-c",
        "init.defaultBranch=main",
        "-c",
        "commit.gpgsign=false",
    ]
    subprocess.run(
        ["git"] + env_args + args, cwd=str(cwd), check=True, capture_output=True
    )


def make_origin(tmp_path: Path, name="repo") -> Path:
    """A bare origin repo with one commit on ``main`` — a stand-in for GitHub."""
    seed = tmp_path / f"{name}-seed"
    seed.mkdir()
    _git(["init"], seed)
    (seed / "README.md").write_text("# seed\n")
    _git(["add", "-A"], seed)
    _git(["commit", "-m", "initial"], seed)
    bare = tmp_path / f"{name}.git"
    _git(["clone", "--bare", str(seed), str(bare)], tmp_path)
    return bare


def target_for(
    bare: Path, *, host="github.com", owner="octo", repo="repo"
) -> RepoTarget:
    return RepoTarget(host=host, owner=owner, repo=repo, clone_url=str(bare))


# -- repo_target_from_payload -------------------------------------------------


def test_target_from_full_webhook_payload_uses_clone_url_and_html_host():
    payload = {
        "repository": {
            "full_name": "octo/hello",
            "html_url": "https://github.example.com/octo/hello",
            "clone_url": "https://github.example.com/octo/hello.git",
            "ssh_url": "git@github.example.com:octo/hello.git",
        }
    }
    target = repo_target_from_payload(payload)
    assert target is not None
    assert target.host == "github.example.com"
    assert target.owner == "octo" and target.repo == "hello"
    assert target.clone_url == "https://github.example.com/octo/hello.git"
    assert target.rel_path == Path("github.example.com/octo/hello")


def test_target_ssh_protocol_prefers_ssh_url():
    payload = {
        "repository": {
            "full_name": "octo/hello",
            "html_url": "https://github.com/octo/hello",
            "ssh_url": "git@github.com:octo/hello.git",
        }
    }
    target = repo_target_from_payload(payload, protocol="ssh")
    assert target is not None
    assert target.clone_url == "git@github.com:octo/hello.git"


def test_target_from_lean_poller_payload_reconstructs_url_and_default_host():
    # The poller synthesises payloads carrying only repository.full_name.
    payload = {"repository": {"full_name": "octo/hello"}}
    target = repo_target_from_payload(payload, default_host="ghe.corp")
    assert target is not None
    assert target.host == "ghe.corp"
    assert target.clone_url == "https://ghe.corp/octo/hello.git"
    ssh = repo_target_from_payload(payload, protocol="ssh", default_host="ghe.corp")
    assert ssh is not None
    assert ssh.clone_url == "git@ghe.corp:octo/hello.git"


def test_target_none_when_no_repository():
    assert repo_target_from_payload({}) is None
    assert repo_target_from_payload({"repository": {"full_name": "no-slash"}}) is None


@pytest.mark.parametrize(
    "full_name",
    ["../evil/repo", "octo/..", "octo/../../etc", ".ssh/repo"],
)
def test_target_rejects_path_traversal_components(full_name):
    with pytest.raises(WorkspaceError):
        repo_target_from_payload({"repository": {"full_name": full_name}})


# -- layout -------------------------------------------------------------------


def test_layout_follows_host_owner_repo(tmp_path):
    ws = Workspace(tmp_path / "root")
    target = target_for(tmp_path / "x.git", host="github.com", owner="octo", repo="r")
    assert ws.repo_dir(target) == tmp_path / "root" / "github.com" / "octo" / "r"
    assert ws.worktree_dir(target, "s-1") == (
        tmp_path / "root" / ".worktrees" / "github.com" / "octo" / "r" / "s-1"
    )


# -- clone / worktree lifecycle ----------------------------------------------


def test_ensure_clone_creates_layout_then_reuses(tmp_path):
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    repo_dir = ws.ensure_clone(target)
    assert repo_dir == ws.repo_dir(target)
    assert (repo_dir / ".git").is_dir()
    assert (repo_dir / "README.md").is_file()
    # A second call reuses (fetches) the existing clone, same dir.
    assert ws.ensure_clone(target) == repo_dir


def test_ensure_worktree_detached_at_default_branch(tmp_path):
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    wt = ws.ensure_worktree(target, "github-octo-repo-15")
    assert wt == ws.worktree_dir(target, "github-octo-repo-15")
    assert (wt / "README.md").is_file()
    head = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(wt),
        capture_output=True,
        text=True,
    )
    assert head.stdout.strip() == "HEAD"  # detached, so the harness owns branching


def test_ensure_worktree_on_pr_branch_checks_it_out(tmp_path):
    bare = make_origin(tmp_path)
    # Push a feature branch to the origin, as a PR head would be.
    work = tmp_path / "pusher"
    _git(["clone", str(bare), str(work)], tmp_path)
    _git(["checkout", "-b", "feature/x"], work)
    (work / "f.txt").write_text("feature\n")
    _git(["add", "-A"], work)
    _git(["commit", "-m", "feature"], work)
    _git(["push", "origin", "feature/x"], work)

    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    wt = ws.ensure_worktree(target, "github-octo-repo-7", branch="feature/x")
    assert (wt / "f.txt").is_file()
    head = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(wt),
        capture_output=True,
        text=True,
    )
    assert head.stdout.strip() == "feature/x"


def test_ensure_worktree_unknown_branch_falls_back_to_detached(tmp_path):
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    # branch origin doesn't have — must not raise; falls back to default branch.
    wt = ws.ensure_worktree(target, "s-1", branch="nope/missing")
    assert (wt / "README.md").is_file()


# -- require_branch: a checkout that is not on the branch is no checkout (issue-258) --


def push_branch(tmp_path: Path, bare: Path, name: str, filename: str) -> None:
    """Push ``name`` to ``bare`` carrying ``filename`` — a stand-in for a PR head."""
    work = tmp_path / f"pusher-{name.replace('/', '-')}"
    _git(["clone", str(bare), str(work)], tmp_path)
    _git(["checkout", "-b", name], work)
    (work / filename).write_text("feature\n")
    _git(["add", "-A"], work)
    _git(["commit", "-m", name], work)
    _git(["push", "origin", name], work)


def test_require_branch_refuses_a_worktree_that_is_not_on_the_branch(tmp_path):
    """The default still degrades; ``require_branch`` raises instead.

    Both halves matter. Cross-repository endpoints (issue-183) rely on the
    degradation — a head ref origin has not seen yet must not fail the spawn —
    so making the raise unconditional would change behaviour nobody reported.
    """
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    assert (
        ws.prepare(target, "lenient", branch="nope/missing") / "README.md"
    ).is_file()
    with pytest.raises(WorkspaceError):
        ws.prepare(target, "strict", branch="nope/missing", require_branch=True)


def test_require_branch_refuses_when_a_sibling_worktree_already_holds_the_branch(
    tmp_path,
):
    """The exact hazard `sessionPerPr: always` creates under `strategy: worktree`.

    Two worktrees of one clone cannot both check out one branch — that is git,
    not policy. Without ``require_branch`` the second worktree lands on the
    default branch at a *different path*, so `_endpoint_cwd`'s shared-tree guard
    passes and the-loop would announce a session for pull request #N that is not
    on pull request #N's code.
    """
    bare = make_origin(tmp_path)
    push_branch(tmp_path, bare, "feature/x", "f.txt")
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)

    held = ws.ensure_worktree(target, "github-octo-repo-15", branch="feature/x")
    assert (held / "f.txt").is_file()

    degraded = ws.ensure_worktree(target, "github-octo-repo-16", branch="feature/x")
    assert degraded != held and not (degraded / "f.txt").is_file()  # silently on main

    with pytest.raises(WorkspaceError):
        ws.ensure_worktree(
            target, "github-octo-repo-17", branch="feature/x", require_branch=True
        )


def test_clone_strategy_require_branch_refuses_to_stay_on_the_default_branch(tmp_path):
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root", strategy="clone")
    target = target_for(bare)
    assert (
        ws.prepare(target, "lenient", branch="nope/missing") / "README.md"
    ).is_file()
    with pytest.raises(WorkspaceError):
        ws.prepare(target, "strict", branch="nope/missing", require_branch=True)


def test_clone_strategy_can_hold_a_branch_a_sibling_worktree_already_has(tmp_path):
    """Why `always` is served by `strategy: clone`: an independent clone has no
    sibling worktree to conflict with, so the endpoint really is on the PR's code."""
    bare = make_origin(tmp_path)
    push_branch(tmp_path, bare, "feature/y", "y.txt")
    target = target_for(bare)
    Workspace(tmp_path / "root").ensure_worktree(
        target, "github-octo-repo-15", branch="feature/y"
    )
    dest = Workspace(tmp_path / "root", strategy="clone").prepare(
        target, "github-octo-repo-16", branch="feature/y", require_branch=True
    )
    assert (dest / "y.txt").is_file()


def test_git_is_invoked_without_a_shell(tmp_path):
    """Abuse case 1: a hostile head ref is an argument, never a command.

    `_git` builds an argv list and `subprocess.run` is called without
    ``shell=True``, so metacharacters in a payload-supplied ref cannot reach a
    shell. With ``require_branch`` the failed fetch declines the session instead
    of degrading onto a tree that is not the pull request's.
    """
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    calls = []
    real = subprocess.run

    def recording(cmd, *args, **kwargs):
        calls.append((cmd, kwargs))
        return real(cmd, *args, **kwargs)

    hostile = "main; touch pwned"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(subprocess, "run", recording)
        with pytest.raises(WorkspaceError):
            ws.prepare(target, "hostile", branch=hostile, require_branch=True)
    assert calls, "no git call was recorded"
    assert all(isinstance(cmd, list) for cmd, _ in calls)
    assert not any(kwargs.get("shell") for _, kwargs in calls)
    assert any(hostile in cmd for cmd, _ in calls)  # passed through as one argument
    assert not (tmp_path / "pwned").exists()


def test_ensure_worktree_idempotent(tmp_path):
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    first = ws.ensure_worktree(target, "s-1")
    again = ws.ensure_worktree(target, "s-1")
    assert first == again and (again / "README.md").is_file()


def test_remove_worktree_deletes_and_reports(tmp_path):
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    wt = ws.ensure_worktree(target, "s-1")
    assert wt.exists()
    assert ws.remove_worktree(target, "s-1") is True
    assert not wt.exists()
    # The primary clone survives cleanup; a second removal is a no-op.
    assert (ws.repo_dir(target) / ".git").is_dir()
    assert ws.remove_worktree(target, "s-1") is False


def test_ensure_clone_raises_on_bad_url(tmp_path):
    ws = Workspace(tmp_path / "root")
    target = RepoTarget(
        host="github.com",
        owner="octo",
        repo="nope",
        clone_url=str(tmp_path / "does-not-exist.git"),
    )
    with pytest.raises(WorkspaceError):
        ws.ensure_clone(target)


def test_is_available_reflects_git_binary(tmp_path):
    assert Workspace(tmp_path).is_available() is True
    assert Workspace(tmp_path, git_binary="definitely-not-git").is_available() is False


# -- clone strategy (folder per work item) ------------------------------------


def test_clone_strategy_layout_is_work_item_centric(tmp_path):
    ws = Workspace(tmp_path / "root", strategy="clone")
    target = target_for(tmp_path / "x.git", host="github.com", owner="octo", repo="r")
    assert ws.workitem_dir("s-1") == tmp_path / "root" / ".work-items" / "s-1"
    assert ws.clone_dir(target, "s-1") == (
        tmp_path / "root" / ".work-items" / "s-1" / "github.com" / "octo" / "r"
    )


def test_clone_strategy_prepare_full_clone_on_default_branch(tmp_path):
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root", strategy="clone")
    target = target_for(bare)
    dest = ws.prepare(target, "github-octo-repo-15")
    assert dest == ws.clone_dir(target, "github-octo-repo-15")
    assert (dest / ".git").is_dir() and (dest / "README.md").is_file()
    # Independent clone → default branch checked out in place (not detached).
    head = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(dest),
        capture_output=True,
        text=True,
    )
    assert head.stdout.strip() == "main"
    # No shared per-repo clone is created in clone strategy.
    assert not ws.repo_dir(target).exists()


def test_clone_strategy_prepare_checks_out_pr_branch(tmp_path):
    bare = make_origin(tmp_path)
    work = tmp_path / "pusher"
    _git(["clone", str(bare), str(work)], tmp_path)
    _git(["checkout", "-b", "feature/y"], work)
    (work / "y.txt").write_text("y\n")
    _git(["add", "-A"], work)
    _git(["commit", "-m", "y"], work)
    _git(["push", "origin", "feature/y"], work)

    ws = Workspace(tmp_path / "root", strategy="clone")
    target = target_for(bare)
    dest = ws.prepare(target, "s-7", branch="feature/y")
    assert (dest / "y.txt").is_file()
    head = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(dest),
        capture_output=True,
        text=True,
    )
    assert head.stdout.strip() == "feature/y"


def test_clone_strategy_prepare_is_idempotent(tmp_path):
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root", strategy="clone")
    target = target_for(bare)
    first = ws.prepare(target, "s-1")
    again = ws.prepare(target, "s-1")
    assert first == again and (again / "README.md").is_file()


def test_clone_strategy_cleanup_removes_whole_work_item_folder(tmp_path):
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root", strategy="clone")
    # Two repos cloned into the same work item's folder (multi-repo work item).
    t1 = target_for(bare, repo="repo")
    t2 = target_for(make_origin(tmp_path, name="other"), owner="octo", repo="other")
    ws.prepare(t1, "s-1")
    ws.prepare(t2, "s-1")
    folder = ws.workitem_dir("s-1")
    assert (folder / "github.com" / "octo" / "repo" / ".git").is_dir()
    assert (folder / "github.com" / "octo" / "other" / ".git").is_dir()
    # cleanup drops the entire folder (every repo) in one shot.
    assert ws.cleanup(t1, "s-1") is True
    assert not folder.exists()
    assert ws.cleanup(t1, "s-1") is False


def test_unknown_strategy_falls_back_to_worktree(tmp_path):
    ws = Workspace(tmp_path / "root", strategy="bogus")
    assert ws.strategy == "worktree"


# -- config parsing -----------------------------------------------------------


def test_workspace_config_defaults_disabled():
    from the_loop.webhook.dispatcher import RoutingConfig

    ws = RoutingConfig.from_mapping({}).workspace
    assert ws.root == "" and ws.enabled is False
    assert ws.strategy == "worktree"
    assert ws.clone_protocol == "https" and ws.default_host == "github.com"
    assert ws.keep_checkout_on_close is False and ws.git_binary == "git"


def test_workspace_config_parses_overrides():
    from the_loop.webhook.dispatcher import RoutingConfig

    ws = RoutingConfig.from_mapping(
        {
            "workspace": {
                "root": "~/loop-workspace",
                "strategy": "clone",
                "cloneProtocol": "ssh",
                "defaultHost": "ghe.corp",
                "keepCheckoutOnClose": True,
                "gitBinary": "/usr/bin/git",
            }
        }
    ).workspace
    assert ws.enabled is True and ws.root == "~/loop-workspace"
    assert ws.strategy == "clone"
    assert ws.clone_protocol == "ssh" and ws.default_host == "ghe.corp"
    assert ws.keep_checkout_on_close is True and ws.git_binary == "/usr/bin/git"


# -- dispatcher integration (clone + worktree wired into spawn/close) ----------

import time  # noqa: E402

from conftest import FakeTmux, StubInteractiveAdapter  # noqa: E402
from the_loop.sessions import Session, SessionRegistry, WorkItemRef  # noqa: E402
from the_loop.webhook.dispatcher import (  # noqa: E402
    Dispatcher,
    RoutingConfig,
    TmuxConfig,
    WorkspaceConfig,
)
from the_loop.webhook.router import RoutedEvent, extract_work_items  # noqa: E402


def _wait(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def _make_dispatcher(registry, config, tmux):
    # The observable seam is the injected FakeTmux (issue-156): every spawn is
    # a tmux spawn, and its recorded (ref, prompt, cwd, resume) tuples carry
    # the cwd these tests assert on.
    return Dispatcher(
        registry=registry,
        adapters={"claude": StubInteractiveAdapter()},
        config=config,
        tmux_runner=tmux,
    )


def _dispatcher(tmp_path, bare, **ws_over):
    registry = SessionRegistry(tmp_path / "sessions")
    config = RoutingConfig(
        spawn_on_unmatched="always",
        workspace=WorkspaceConfig(root=str(tmp_path / "root"), **ws_over),
        # Pre-issue-106 spawn behaviour (the start gate has its own tests).
        control=ControlConfig(require_start_command=False),
        # A close stamps the portable record (issue-329); keep it out of the
        # checkout these tests run from.
        portable_dir=str(tmp_path / "portable"),
    )
    tmux = FakeTmux()
    return registry, _make_dispatcher(registry, config, tmux), tmux


def _issue_event(bare, number=15, delivery="d-1"):
    payload = {
        "action": "opened",
        "repository": {
            "full_name": "octo/repo",
            "html_url": "https://github.com/octo/repo",
            "clone_url": str(bare),
        },
        "issue": {"number": number},
        "sender": {"login": "octo"},
    }
    return RoutedEvent(
        event="issues",
        action="opened",
        delivery_id=delivery,
        work_items=extract_work_items("issues", payload),
        payload=payload,
    )


def _pr_close_event(bare, number=16, branch="claude/github-issue-15-x", delivery="c-1"):
    payload = {
        "action": "closed",
        "repository": {
            "full_name": "octo/repo",
            "html_url": "https://github.com/octo/repo",
            "clone_url": str(bare),
        },
        "pull_request": {
            "number": number,
            "head": {"ref": branch},
            "body": "Closes #15",
            "merged": True,
        },
    }
    return RoutedEvent(
        event="pull_request",
        action="closed",
        delivery_id=delivery,
        work_items=extract_work_items("pull_request", payload),
        payload=payload,
    )


def test_dispatcher_spawns_into_a_worktree_cwd(tmp_path):
    bare = make_origin(tmp_path)
    registry, dispatcher, tmux = _dispatcher(tmp_path, bare)
    dispatcher.handle(_issue_event(bare))
    assert _wait(lambda: len(tmux.spawns) == 1)
    dispatcher.stop()
    _, _, cwd, _ = tmux.spawns[0]
    item = WorkItemRef.parse("github:octo/repo#15")
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    assert Path(cwd) == ws.worktree_dir(target, item.slug)
    assert (Path(cwd) / "README.md").is_file()  # the worktree is a real checkout
    # The session records the worktree as its cwd, and the primary clone exists.
    session = registry.find_by_work_item(item)
    assert session is not None and session.cwd == cwd
    assert (ws.repo_dir(target) / ".git").is_dir()


def test_dispatcher_pr_close_removes_worktree(tmp_path):
    bare = make_origin(tmp_path)
    registry, dispatcher, _ = _dispatcher(tmp_path, bare)
    item = WorkItemRef.parse("github:octo/repo#16")  # the PR is the work item
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    # Pre-create a session + its worktree, as a prior spawn would have.
    worktree = ws.ensure_worktree(target, item.slug)
    registry.register(
        Session(
            work_item=item,
            harness="claude",
            harness_session_id="s-1",
            cwd=str(worktree),
        )
    )
    assert worktree.exists()
    dispatcher.handle(_pr_close_event(bare))
    dispatcher.stop()
    assert registry.find_by_work_item(item) is None  # auto-closed
    assert not worktree.exists()  # ...and its worktree cleaned up
    assert (ws.repo_dir(target) / ".git").is_dir()  # primary clone kept


def test_dispatcher_pr_close_keeps_the_linked_work_items_worktree(tmp_path):
    # issue-101: the work item may have further PRs, so its checkout must
    # outlive any one of them closing.
    bare = make_origin(tmp_path)
    registry, dispatcher, _ = _dispatcher(tmp_path, bare)
    item = WorkItemRef.parse("github:octo/repo#15")  # the issue PR #16 links
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    worktree = ws.ensure_worktree(target, item.slug)
    registry.register(
        Session(
            work_item=item,
            harness="claude",
            harness_session_id="s-1",
            cwd=str(worktree),
        )
    )
    dispatcher.handle(_pr_close_event(bare))
    dispatcher.stop()
    session = registry.find_by_work_item(item)
    assert session is not None and session.status == "active"
    assert worktree.exists()  # the next PR is written from this checkout


def test_dispatcher_pr_close_keeps_worktree_when_configured(tmp_path):
    bare = make_origin(tmp_path)
    registry, dispatcher, _ = _dispatcher(tmp_path, bare, keep_checkout_on_close=True)
    item = WorkItemRef.parse("github:octo/repo#16")
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    worktree = ws.ensure_worktree(target, item.slug)
    registry.register(
        Session(
            work_item=item,
            harness="claude",
            harness_session_id="s-1",
            cwd=str(worktree),
        )
    )
    dispatcher.handle(_pr_close_event(bare))
    dispatcher.stop()
    assert worktree.exists()  # kept for post-mortem when configured


def test_dispatcher_clone_strategy_spawns_into_work_item_folder(tmp_path):
    bare = make_origin(tmp_path)
    registry, dispatcher, tmux = _dispatcher(tmp_path, bare, strategy="clone")
    dispatcher.handle(_issue_event(bare))
    assert _wait(lambda: len(tmux.spawns) == 1)
    dispatcher.stop()
    _, _, cwd, _ = tmux.spawns[0]
    item = WorkItemRef.parse("github:octo/repo#15")
    ws = Workspace(tmp_path / "root", strategy="clone")
    target = target_for(bare)
    assert Path(cwd) == ws.clone_dir(target, item.slug)
    assert (Path(cwd) / "README.md").is_file()
    # clone strategy makes no shared per-repo clone.
    assert not ws.repo_dir(target).exists()


def test_dispatcher_clone_strategy_pr_close_removes_work_item_folder(tmp_path):
    bare = make_origin(tmp_path)
    registry, dispatcher, _ = _dispatcher(tmp_path, bare, strategy="clone")
    item = WorkItemRef.parse("github:octo/repo#16")  # the PR is the work item
    ws = Workspace(tmp_path / "root", strategy="clone")
    target = target_for(bare)
    checkout = ws.prepare(target, item.slug)
    registry.register(
        Session(
            work_item=item,
            harness="claude",
            harness_session_id="s-1",
            cwd=str(checkout),
        )
    )
    assert ws.workitem_dir(item.slug).exists()
    dispatcher.handle(_pr_close_event(bare))
    dispatcher.stop()
    assert registry.find_by_work_item(item) is None
    assert not ws.workitem_dir(item.slug).exists()  # whole folder removed


def test_close_session_reports_that_it_removed_the_checkout(tmp_path):
    """issue-137: the one fact about a close its caller cannot observe.

    `sessions reset` prints "removed workspace" only when a checkout really
    went, so the answer has to come back from the close path itself.
    """
    bare = make_origin(tmp_path)
    registry, dispatcher, _ = _dispatcher(tmp_path, bare)
    item = WorkItemRef.parse("github:octo/repo#16")
    ws = Workspace(tmp_path / "root")
    worktree = ws.ensure_worktree(target_for(bare), item.slug)
    session = registry.register(
        Session(
            work_item=item,
            harness="claude",
            harness_session_id="s-1",
            cwd=str(worktree),
        )
    )
    try:
        assert dispatcher.close_session(session, reason="reset") is True
    finally:
        dispatcher.stop()
    assert not worktree.exists()


def test_close_session_reports_no_removal_when_the_checkout_is_kept(tmp_path):
    bare = make_origin(tmp_path)
    registry, dispatcher, _ = _dispatcher(tmp_path, bare, keep_checkout_on_close=True)
    item = WorkItemRef.parse("github:octo/repo#16")
    ws = Workspace(tmp_path / "root")
    worktree = ws.ensure_worktree(target_for(bare), item.slug)
    session = registry.register(
        Session(
            work_item=item,
            harness="claude",
            harness_session_id="s-1",
            cwd=str(worktree),
        )
    )
    try:
        assert dispatcher.close_session(session, reason="reset") is False
    finally:
        dispatcher.stop()
    assert worktree.exists()


def test_dispatcher_without_workspace_uses_spawn_workdir(tmp_path):
    # Legacy behaviour preserved: no workspace.root => static spawnWorkdir.
    registry = SessionRegistry(tmp_path / "sessions")
    config = RoutingConfig(
        spawn_on_unmatched="always",
        spawn_workdir=str(tmp_path),
        portable_dir=str(
            tmp_path / "portable"
        ),  # the spawn marks the record (issue-344)
        control=ControlConfig(require_start_command=False),
    )
    tmux = FakeTmux()
    dispatcher = _make_dispatcher(registry, config, tmux)
    assert dispatcher.workspace is None
    dispatcher.handle(_issue_event(tmp_path / "unused.git"))
    assert _wait(lambda: len(tmux.spawns) == 1)
    dispatcher.stop()
    _, _, cwd, _ = tmux.spawns[0]
    assert cwd == str(tmp_path)


# -- a PR endpoint's own checkout (issue-253) ---------------------------------


def _cross_repo_pr_event(other_bare: Path, number=16, delivery="x-1"):
    """A PR in `octo/other` delivering the work item `octo/repo#15` (issue-183)."""
    payload = {
        "action": "synchronize",
        "repository": {
            "full_name": "octo/other",
            "html_url": "https://github.com/octo/other",
            "clone_url": str(other_bare),
        },
        "pull_request": {
            "number": number,
            "head": {"ref": "main"},
            "body": "Closes octo/repo#15",
            "merged": False,
        },
    }
    return RoutedEvent(
        event="pull_request",
        action="synchronize",
        delivery_id=delivery,
        work_items=extract_work_items("pull_request", payload),
        payload=payload,
    )


def test_a_cross_repo_pr_endpoint_spawns_in_its_own_checkout(tmp_path):
    """The inner loop survives issue-253, and gains the thing it was missing.

    A pull request in ANOTHER repository still gets its own session — and now
    that session runs in a checkout of **that** repository, keyed on the PR's own
    slug, instead of sharing the work item's tree with the work item's session.
    """
    bare = make_origin(tmp_path)
    other = make_origin(tmp_path, name="other")
    registry, dispatcher, tmux = _dispatcher(tmp_path, bare)
    item = WorkItemRef.parse("github:octo/repo#15")
    ws = Workspace(tmp_path / "root")
    record_cwd = ws.ensure_worktree(target_for(bare), item.slug)
    registry.register(
        Session(
            work_item=item,
            harness="claude",
            harness_session_id="s-1",
            cwd=str(record_cwd),
        )
    )
    dispatcher.handle(_cross_repo_pr_event(other))
    assert _wait(lambda: len(tmux.spawns) == 1)
    dispatcher.stop()
    spawn_ref, _, cwd, _ = tmux.spawns[0]
    assert spawn_ref == "github:octo/other#16"
    pr = WorkItemRef.parse(spawn_ref)
    assert Path(cwd) == ws.worktree_dir(target_for(other, repo="other"), pr.slug)
    assert Path(cwd) != record_cwd  # the whole point: two sessions, two trees
    record = registry.find_by_work_item(item)
    assert record is not None
    ((endpoint,),) = (record.pull_requests,)
    assert endpoint.cwd == cwd  # recorded, so resume and cleanup find it


# -- sessionPerPr: always, end to end (issue-258) ------------------------------


def _same_repo_pr_event(bare, number=16, branch="feature/x", delivery="sr-1"):
    """A PR in the work item's OWN repository, delivering `octo/repo#15`."""
    payload = {
        "action": "synchronize",
        "repository": {
            "full_name": "octo/repo",
            "html_url": "https://github.com/octo/repo",
            "clone_url": str(bare),
        },
        "pull_request": {
            "number": number,
            "head": {"ref": branch},
            "body": "Closes #15",
            "merged": False,
        },
    }
    return RoutedEvent(
        event="pull_request",
        action="synchronize",
        delivery_id=delivery,
        work_items=extract_work_items("pull_request", payload),
        payload=payload,
    )


def _always_dispatcher(tmp_path, strategy):
    registry = SessionRegistry(tmp_path / "sessions")
    config = RoutingConfig(
        spawn_on_unmatched="always",
        workspace=WorkspaceConfig(root=str(tmp_path / "root"), strategy=strategy),
        control=ControlConfig(require_start_command=False),
        tmux=TmuxConfig(session_per_pr="always"),
        portable_dir=str(tmp_path / "portable"),
    )
    tmux = FakeTmux()
    return registry, _make_dispatcher(registry, config, tmux), tmux


def test_always_gives_a_same_repository_pull_request_its_own_clone_and_session(
    tmp_path,
):
    """
    Feature: the operator chooses how many sessions a work item's pull requests get
      Scenario: an operator who chose `always` gets a session per pull request in
                their own repository
        Given routing.tmux.sessionPerPr is `always` and workspace.strategy is `clone`
        And a work item session for github:octo/repo#15 in its own checkout
        When a pull request in that same repository is synchronized
        Then a second tmux session is spawned for the pull request
        And it runs in a checkout keyed on the pull request, holding its head branch
        And the work item's own checkout is untouched

    Requirement: docs/specs/issue-258/requirements.md R1.3, R2.1
    """
    bare = make_origin(tmp_path)
    push_branch(tmp_path, bare, "feature/x", "f.txt")
    registry, dispatcher, tmux = _always_dispatcher(tmp_path, "clone")
    item = WorkItemRef.parse("github:octo/repo#15")
    ws = Workspace(tmp_path / "root", strategy="clone")
    target = target_for(bare)
    record_cwd = ws.prepare(target, item.slug)
    registry.register(
        Session(
            work_item=item,
            harness="claude",
            harness_session_id="s-1",
            cwd=str(record_cwd),
        )
    )
    dispatcher.handle(_same_repo_pr_event(bare))
    assert _wait(lambda: len(tmux.spawns) == 1)
    dispatcher.stop()
    spawn_ref, _, cwd, _ = tmux.spawns[0]
    assert spawn_ref == "github:octo/repo#16"
    pr = WorkItemRef.parse(spawn_ref)
    assert Path(cwd) == ws.clone_dir(target, pr.slug)
    assert Path(cwd) != record_cwd  # two sessions, two trees — decision-088 D2 holds
    assert (Path(cwd) / "f.txt").is_file()  # and it is on the pull request's branch


def test_always_declines_to_one_session_when_the_branch_cannot_be_held_twice(tmp_path):
    """
    Feature: the operator chooses how many sessions a work item's pull requests get
      Scenario: `always` declines when the pull request cannot have its own branch
        Given routing.tmux.sessionPerPr is `always` and workspace.strategy is `worktree`
        And the work item's own worktree already has the pull request's branch
        When a pull request in that same repository is synchronized
        Then no second session is spawned
        And the event is delivered into the work item's session instead

    Requirement: docs/specs/issue-258/requirements.md R2.2, R2.3
    """
    bare = make_origin(tmp_path)
    push_branch(tmp_path, bare, "feature/x", "f.txt")
    registry, dispatcher, tmux = _always_dispatcher(tmp_path, "worktree")
    item = WorkItemRef.parse("github:octo/repo#15")
    ws = Workspace(tmp_path / "root")
    record_cwd = ws.ensure_worktree(target_for(bare), item.slug, branch="feature/x")
    registry.register(
        Session(
            work_item=item,
            harness="claude",
            harness_session_id="s-1",
            cwd=str(record_cwd),
        )
    )
    dispatcher.handle(_same_repo_pr_event(bare, delivery="sr-2"))
    assert _wait(lambda: len(tmux.delivers) == 1)
    dispatcher.stop()
    assert tmux.spawns == []
    assert tmux.delivers[0][0] == "github:octo/repo#15"


# -- the guarded clone path (issue-569) ----------------------------------------


def _count_clones(ws, monkeypatch):
    """Record every ``git clone`` the workspace runs; returns the list."""
    clones = []
    real = ws._git

    def counting(args, **kwargs):
        if args[0] == "clone":
            clones.append(args)
        return real(args, **kwargs)

    monkeypatch.setattr(ws, "_git", counting)
    return clones


def _head_resolves(repo_dir: Path) -> bool:
    return (
        subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", "HEAD^{commit}"],
            cwd=str(repo_dir),
            capture_output=True,
        ).returncode
        == 0
    )


def test_concurrent_ensure_clone_clones_once(tmp_path, monkeypatch):
    """Requirement: issue-569 R1.1, R1.2, R1.5 — one clone, every caller served."""
    import threading

    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    clones = _count_clones(ws, monkeypatch)
    callers = 4
    barrier = threading.Barrier(callers)
    results, errors = [], []

    def call():
        barrier.wait()
        try:
            results.append(ws.ensure_clone(target, timeout=60))
        except Exception as exc:  # collected, asserted below
            errors.append(exc)

    threads = [threading.Thread(target=call) for _ in range(callers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert results == [ws.repo_dir(target)] * callers
    assert len(clones) == 1
    assert _head_resolves(ws.repo_dir(target))


def test_clone_lock_timeout_raises_and_runs_no_git(tmp_path, monkeypatch):
    """Requirement: issue-569 R1.4, abuse case 3 — a held lock bounds the wait."""
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    clones = _count_clones(ws, monkeypatch)
    with ws._locked(ws.repo_dir(target), timeout=5):
        other = Workspace(tmp_path / "root")
        with pytest.raises(WorkspaceError, match="lock"):
            other.ensure_clone(target, timeout=0.2)
    assert clones == []
    # Abuse case 3: the lock file a finished holder left behind blocks nobody.
    assert ws.ensure_clone(target, timeout=5) == ws.repo_dir(target)


def test_clone_lock_is_per_repository(tmp_path):
    """Requirement: issue-569 R1.3 — repository A's lock does not delay B."""
    ws = Workspace(tmp_path / "root")
    a = target_for(make_origin(tmp_path, "a"), repo="a")
    b = target_for(make_origin(tmp_path, "b"), repo="b")
    with ws._locked(ws.repo_dir(a), timeout=5):
        assert ws.ensure_clone(b, timeout=0.5) == ws.repo_dir(b)


def test_failed_clone_leaves_no_destination_and_no_staging(tmp_path):
    """Requirement: issue-569 R2.1, R2.2, abuse case 2 — only our staging is removed."""
    ws = Workspace(tmp_path / "root")
    good = target_for(make_origin(tmp_path), repo="good")
    ws.ensure_clone(good)
    bad = target_for(tmp_path / "does-not-exist.git", repo="nope")
    with pytest.raises(WorkspaceError):
        ws.ensure_clone(bad)
    assert not ws.repo_dir(bad).exists()
    assert not (ws.root / ".clone-staging" / bad.rel_path).exists()
    assert _head_resolves(ws.repo_dir(good))  # the sibling clone is untouched


def test_stale_staging_does_not_stop_the_next_clone(tmp_path):
    """Requirement: issue-569 R2.3 — a dead process's staging is cleared."""
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    stale = ws.root / ".clone-staging" / target.rel_path / ".git"
    stale.mkdir(parents=True)
    (stale / "HEAD").write_text("ref: refs/heads/.invalid\n")
    repo_dir = ws.ensure_clone(target)
    assert _head_resolves(repo_dir)
    assert not stale.exists()


def test_clone_destination_outside_root_is_refused(tmp_path):
    """Requirement: issue-569 abuse case 1 — nothing is written outside the root."""
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = RepoTarget(host="..", owner="..", repo="escape", clone_url=str(bare))
    with pytest.raises(WorkspaceError, match="outside"):
        ws.ensure_clone(target)
    assert not (tmp_path.parent / "escape").exists()


def test_clone_lock_excludes_another_holder_of_the_lock_file(tmp_path):
    """Requirement: issue-569 R1.2 — the file lock itself excludes, not only the thread lock."""
    fcntl = pytest.importorskip("fcntl")  # no flock on this platform: thread lock only
    import os

    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    lock = ws.root / ".locks" / "github.com" / "octo" / "repo.lock"
    lock.parent.mkdir(parents=True)
    fd = os.open(str(lock), os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # what another process would hold
        with pytest.raises(WorkspaceError, match="lock"):
            ws.ensure_clone(target, timeout=0.2)
    finally:
        os.close(fd)
    assert not ws.repo_dir(target).exists()


def _break_clone(ws, target):
    """Put the shared clone in issue-569's reported state, one worktree attached.

    HEAD at ``refs/heads/.invalid``, no local branch for the clone, nothing
    checked out. The worktree holds a branch, a commit and an uncommitted file.
    """
    repo_dir = ws.ensure_clone(target)
    wt = ws.ensure_worktree(target, "s-1")
    _git(["checkout", "-b", "feat"], wt)
    (wt / "work.txt").write_text("committed\n")
    _git(["add", "work.txt"], wt)
    _git(["commit", "-m", "work"], wt)
    (wt / "draft.txt").write_text("uncommitted\n")
    _git(["update-ref", "-d", "refs/heads/main"], repo_dir)
    (repo_dir / ".git" / "HEAD").write_text("ref: refs/heads/.invalid\n")
    (repo_dir / ".git" / "index").unlink()
    (repo_dir / "README.md").unlink()
    assert not _head_resolves(repo_dir)
    return repo_dir, wt


def _rev(repo_dir, ref="HEAD"):
    return subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", ref]
        if ref == "BRANCH"
        else ["git", "rev-parse", ref],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_broken_clone_is_repaired_and_its_worktree_kept(tmp_path, caplog):
    """Requirement: issue-569 R3.1, R3.2, R3.3, R3.5 — repair in place, delete nothing."""
    ws = Workspace(tmp_path / "root")
    target = target_for(make_origin(tmp_path))
    repo_dir, wt = _break_clone(ws, target)
    commit = _rev(wt)
    with caplog.at_level("WARNING", logger="the-loop.workspace"):
        assert ws.ensure_clone(target) == repo_dir
    assert _head_resolves(repo_dir)
    assert (repo_dir / "README.md").is_file()
    assert [r for r in caplog.records if "repaired" in r.getMessage()]
    assert _rev(wt) == commit
    assert (
        subprocess.run(
            ["git", "symbolic-ref", "--short", "HEAD"],
            cwd=str(wt),
            capture_output=True,
            text=True,
        ).stdout.strip()
        == "feat"
    )
    assert (wt / "draft.txt").read_text() == "uncommitted\n"
    # A healthy clone is not repaired again.
    caplog.clear()
    with caplog.at_level("WARNING", logger="the-loop.workspace"):
        ws.ensure_clone(target)
    assert not [r for r in caplog.records if "repaired" in r.getMessage()]
    # New worktrees still come off the repaired clone.
    assert (ws.ensure_worktree(target, "s-2") / "README.md").is_file()


def test_repair_that_fails_raises_and_leaves_the_clone_alone(tmp_path):
    """Requirement: issue-569 R3.4, abuse case 2 — fail closed, worktree intact."""
    ws = Workspace(tmp_path / "root")
    target = target_for(make_origin(tmp_path))
    repo_dir, wt = _break_clone(ws, target)
    _git(["remote", "set-url", "origin", str(tmp_path / "gone.git")], repo_dir)
    with pytest.raises(WorkspaceError):
        ws.ensure_clone(target)
    assert (repo_dir / ".git" / "HEAD").read_text() == "ref: refs/heads/.invalid\n"
    assert (wt / "draft.txt").read_text() == "uncommitted\n"
    assert (wt / "work.txt").is_file()


def test_empty_origin_clone_is_accepted(tmp_path):
    """Requirement: issue-569 design — an origin with no commits is not a broken clone."""
    bare = tmp_path / "empty.git"
    _git(["init", "--bare", str(bare)], tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare, repo="empty")
    repo_dir = ws.ensure_clone(target)
    assert ws.ensure_clone(target) == repo_dir


def test_workitem_clone_failure_leaves_no_destination_and_no_staging(tmp_path):
    """Requirement: issue-569 R2.4 — the clone strategy stages its clone too."""
    ws = Workspace(tmp_path / "root", strategy="clone")
    bad = target_for(tmp_path / "does-not-exist.git", repo="nope")
    with pytest.raises(WorkspaceError):
        ws.prepare(bad, "s-1")
    dest = ws.clone_dir(bad, "s-1")
    assert not dest.exists()
    assert not (ws.root / ".clone-staging" / dest.relative_to(ws.root)).exists()


def test_workitem_clone_survives_stale_staging_and_keeps_an_unborn_branch(tmp_path):
    """Requirement: issue-569 R2.4 — staged like the shared clone, never repaired.

    A session works in this clone, so a HEAD that does not resolve may be its
    own unborn branch.
    """
    ws = Workspace(tmp_path / "root", strategy="clone")
    target = target_for(make_origin(tmp_path))
    dest = ws.clone_dir(target, "s-1")
    stale = ws.root / ".clone-staging" / dest.relative_to(ws.root) / ".git"
    stale.mkdir(parents=True)
    assert ws.prepare(target, "s-1") == dest
    assert _head_resolves(dest) and not stale.exists()
    _git(["checkout", "--orphan", "wip"], dest)
    _git(["rm", "-rf", "--cached", "."], dest)
    assert not _head_resolves(dest)
    assert ws.prepare(target, "s-1") == dest
    assert (dest / ".git" / "HEAD").read_text() == "ref: refs/heads/wip\n"


def test_each_clone_attempt_stages_in_its_own_directory(tmp_path, monkeypatch):
    """Requirement: issue-569 R2.3 — an orphaned git cannot share the next attempt's directory."""
    ws = Workspace(tmp_path / "root")
    bad = target_for(tmp_path / "does-not-exist.git", repo="nope")
    clones = _count_clones(ws, monkeypatch)
    for _ in range(2):
        with pytest.raises(WorkspaceError):
            ws.ensure_clone(bad)
    first, second = (Path(args[-1]) for args in clones)
    assert first != second
    assert first.parent == second.parent == ws.root / ".clone-staging" / bad.rel_path


def test_symlinked_staging_parent_outside_root_is_refused(tmp_path):
    """Requirement: issue-569 abuse cases 1, 2 — a symlink cannot aim the staging removal outside."""
    bare = make_origin(tmp_path)
    ws = Workspace(tmp_path / "root")
    target = target_for(bare)
    victim = tmp_path / "elsewhere" / "octo" / "repo"
    victim.mkdir(parents=True)
    (victim / "keep.txt").write_text("not ours\n")
    (ws.root / ".clone-staging").mkdir(parents=True)
    (ws.root / ".clone-staging" / "github.com").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(WorkspaceError, match="outside"):
        ws.ensure_clone(target)
    assert (victim / "keep.txt").is_file()
    assert not ws.repo_dir(target).exists()
