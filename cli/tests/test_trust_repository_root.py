"""Unit tests: the trust step also trusts the repository root (issue-570).

Claude Code reads the trust key of a worktree's **repository root** (the main
worktree), so the store has to write it. The root is read from the checkout's
``.git``, never asked of a binary. Every test makes real git repositories
under ``tmp_path`` and drives a fake HOME, like ``test_trust.py``.

Requirement: docs/specs/issue-570/bugfix.md
"""

import json
import logging
import os
import subprocess

import pytest

from the_loop import trust as trust_module
from the_loop.harness.claude_code import ClaudeCodeAdapter
from the_loop.harness_plugins import PluginConfig
from the_loop.trust import ClaudeTrustStore, TrustConfig

TRUST = "hasTrustDialogAccepted"
ONBOARDING = "hasCompletedProjectOnboarding"


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(os.path, "expanduser", lambda p: p.replace("~", str(home)))
    return home


def git(*args, cwd):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        env=env,
    )


def make_repo(path):
    """A repository with one commit and a ``sub/`` directory."""
    path.mkdir(parents=True)
    git("init", "-q", cwd=path)
    (path / "sub").mkdir()
    (path / "sub" / "file").write_text("x")
    git("add", ".", cwd=path)
    git("commit", "-q", "--no-gpg-sign", "-m", "init", cwd=path)
    return path


@pytest.fixture
def layout(tmp_path):
    """The workspace's worktree layout: a shared clone and one linked worktree."""
    root = tmp_path / "workspace"
    clone = make_repo(root / "github.com" / "octo" / "repo")
    worktree = root / ".worktrees" / "github.com" / "octo" / "repo" / "slug"
    worktree.parent.mkdir(parents=True)
    git("worktree", "add", "-q", str(worktree), "-b", "slug", cwd=clone)
    return root, clone, worktree


def store_for(home):
    return ClaudeTrustStore(env={"HOME": str(home)})


def projects_of(home):
    return json.loads((home / ".claude.json").read_text())["projects"]


def adapter(scope):
    return ClaudeCodeAdapter(
        trust=TrustConfig(scope=scope), plugins=PluginConfig(enabled=False)
    )


# -- Requirement 1: the repository root is trusted -----------------------------


def test_a_worktree_spawn_trusts_the_main_clone(layout, fake_home):
    """1.1 / 5.1 — the regression test: red before the fix."""
    _, clone, worktree = layout

    assert store_for(fake_home).trust(str(worktree)).ok

    projects = projects_of(fake_home)
    assert projects[str(clone)][TRUST] is True


def test_a_subdirectory_spawn_trusts_the_repository_root(tmp_path, fake_home):
    """1.2"""
    repo = make_repo(tmp_path / "repo")

    assert store_for(fake_home).trust(str(repo / "sub")).ok

    assert projects_of(fake_home)[str(repo)][TRUST] is True


def test_a_symlinked_path_records_the_root_under_both_names(tmp_path, fake_home):
    """1.3 — the same directory under the name the spawn used, and its realpath."""
    repo = make_repo(tmp_path / "real")
    link = tmp_path / "link"
    link.symlink_to(repo, target_is_directory=True)

    assert store_for(fake_home).trust(str(link / "sub")).ok

    projects = projects_of(fake_home)
    assert projects[str(link)][TRUST] is True
    assert projects[str(repo)][TRUST] is True


@pytest.mark.parametrize("with_root", [False, True])
def test_a_plain_clone_writes_no_extra_key(tmp_path, fake_home, with_root):
    """1.4 / 5.2 — the spawn directory is the repository root."""
    root = tmp_path / "workspace"
    clone = make_repo(root / "item" / "repo")

    result = store_for(fake_home).trust(str(clone), str(root) if with_root else None)

    assert result.ok
    expected = [str(clone)] + ([str(root)] if with_root else [])
    assert sorted(projects_of(fake_home)) == sorted(expected)


def test_a_second_call_for_the_same_worktree_writes_nothing(layout, fake_home):
    """1.6"""
    root, _, worktree = layout
    store = store_for(fake_home)
    assert store.trust(str(worktree), str(root)).applied
    before = (fake_home / ".claude.json").stat().st_mtime_ns

    again = store.trust(str(worktree), str(root))

    assert again.ok and again.applied == []
    assert (fake_home / ".claude.json").stat().st_mtime_ns == before


# -- Requirement 2: for every scope --------------------------------------------


def test_directory_scope_still_trusts_the_repository_root(layout, fake_home):
    """2.1 / 5.3 — and not the workspace root."""
    root, clone, worktree = layout

    assert adapter("directory").prepare_environment(str(worktree), str(root)).ok

    projects = projects_of(fake_home)
    assert projects[str(clone)][TRUST] is True
    assert str(root) not in projects


def test_workspace_root_scope_trusts_both(layout, fake_home):
    """2.2"""
    root, clone, worktree = layout

    assert adapter("workspace-root").prepare_environment(str(worktree), str(root)).ok

    projects = projects_of(fake_home)
    assert projects[str(clone)][TRUST] is True
    assert projects[str(root)][TRUST] is True


# -- Requirement 4: what is written today is still written ---------------------


def test_the_spawn_directory_keeps_both_flags_and_the_root_gets_trust_only(
    layout, fake_home
):
    """4.1"""
    _, clone, worktree = layout

    assert store_for(fake_home).trust(str(worktree)).ok

    projects = projects_of(fake_home)
    assert projects[str(worktree)] == {TRUST: True, ONBOARDING: True}
    assert projects[str(clone)] == {TRUST: True}


def test_the_applied_note_names_the_repository_root(layout, fake_home):
    """4.2"""
    root, clone, worktree = layout

    note = store_for(fake_home).trust(str(worktree), str(root)).applied[0]

    assert str(worktree) in note
    assert f"its repository {clone}" in note
    assert f"{root} (and everything under it)" in note


# -- Requirement 3: guards -----------------------------------------------------


def test_guard_a_worktree_write_holds_exactly_the_allowed_keys(layout, fake_home):
    """3.3 — the repository root only: no parent of the clone, no sibling."""
    root, clone, worktree = layout

    assert store_for(fake_home).trust(str(worktree), str(root)).ok

    projects = projects_of(fake_home)
    assert sorted(projects) == sorted([str(worktree), str(root), str(clone)])
    assert str(clone.parent) not in projects


def test_guard_the_home_directory_as_repository_root_is_refused(fake_home, caplog):
    """3.1 — a home directory under git must not be blanket-trusted."""
    git("init", "-q", cwd=fake_home)
    workdir = fake_home / "project"
    workdir.mkdir()

    with caplog.at_level(logging.WARNING, logger="the-loop.trust"):
        result = store_for(fake_home).trust(str(workdir))

    assert result.ok
    assert list(projects_of(fake_home)) == [str(workdir)]
    assert str(fake_home) in caplog.text


def test_guard_a_directory_outside_any_repository_is_unchanged(tmp_path, fake_home):
    """3.2"""
    workdir = tmp_path / "plain"
    workdir.mkdir()

    assert trust_module.repository_root(str(workdir)) == ""
    assert store_for(fake_home).trust(str(workdir)).ok
    assert list(projects_of(fake_home)) == [str(workdir)]


@pytest.mark.parametrize(
    "content",
    [
        "not a gitdir line\n",
        "gitdir: {tmp}/gone/.git/worktrees/slug\n",
        # a stale entry under a directory that does exist must not trust it
        "gitdir: {tmp}/.git/worktrees/missing\n",
        "gitdir: {clone}/.git/worktrees/missing\n",
        "gitdir: loop/x\n",
        b"\xff\xfe",
    ],
    ids=[
        "malformed",
        "main-worktree-gone",
        "metadata-gone",
        "metadata-gone-in-a-real-repository",
        "symlink-loop",
        "undecodable",
    ],
)
def test_guard_broken_git_metadata_is_unchanged(layout, tmp_path, fake_home, content):
    """3.2 — a `.git` file that names nothing usable trusts nothing extra."""
    _, clone, worktree = layout
    (worktree / "loop").symlink_to("loop")
    if isinstance(content, bytes):
        (worktree / ".git").write_bytes(content)
    else:
        (worktree / ".git").write_text(content.format(tmp=tmp_path, clone=clone))

    assert store_for(fake_home).trust(str(worktree)).ok
    assert list(projects_of(fake_home)) == [str(worktree)]


def test_guard_a_bare_repository_worktree_gets_no_extra_key(tmp_path, fake_home):
    """3.2 — which key the harness reads there is unknown; nothing is guessed."""
    source = make_repo(tmp_path / "source")
    bare = tmp_path / "bare.git"
    git("clone", "-q", "--bare", str(source), str(bare), cwd=tmp_path)
    worktree = tmp_path / "wt"
    git("worktree", "add", "-q", str(worktree), "-b", "wt", cwd=bare)

    assert store_for(fake_home).trust(str(worktree)).ok
    assert list(projects_of(fake_home)) == [str(worktree)]


def test_guard_no_binary_is_run_to_find_the_root(layout, fake_home, monkeypatch):
    """Preparing an environment never runs a binary (the Codex adapter's rule)."""
    import subprocess as sp

    _, clone, worktree = layout

    def refuse(*args, **kwargs):
        raise AssertionError("the trust step ran a subprocess")

    monkeypatch.setattr(sp, "run", refuse)
    monkeypatch.setattr(sp, "Popen", refuse)

    assert trust_module.repository_root(str(worktree)) == str(clone)


def test_guard_an_unreadable_git_file_is_unchanged(layout, fake_home):
    """3.2"""
    _, _, worktree = layout
    (worktree / ".git").chmod(0o000)
    try:
        assert store_for(fake_home).trust(str(worktree)).ok
    finally:
        (worktree / ".git").chmod(0o644)
    assert list(projects_of(fake_home)) == [str(worktree)]


def test_guard_the_filesystem_root_as_repository_root_is_refused(
    tmp_path, fake_home, monkeypatch, caplog
):
    """3.1 — `/` cannot be made a repository here, so the lookup is stubbed."""
    workdir = tmp_path / "work"
    workdir.mkdir()
    monkeypatch.setattr(trust_module, "repository_root", lambda cwd: os.sep)

    with caplog.at_level(logging.WARNING, logger="the-loop.trust"):
        result = store_for(fake_home).trust(str(workdir))

    assert result.ok
    assert list(projects_of(fake_home)) == [str(workdir)]
    assert "too broad" in caplog.text


def test_guard_a_submodule_inside_a_worktree_is_its_own_root(layout):
    """Its gitdir sits under the worktree's metadata; the superproject is not it."""
    _, clone, worktree = layout
    module = worktree / "vendor" / "lib"
    module.mkdir(parents=True)
    gitdir = clone / ".git" / "worktrees" / "slug" / "modules" / "lib"
    gitdir.mkdir(parents=True)
    (module / ".git").write_text(f"gitdir: {gitdir}\n")

    assert trust_module.repository_root(str(module)) == str(module)
    assert trust_module.repository_root(str(module), linked_only=True) == ""


@pytest.mark.parametrize("named", ["/missing", ""], ids=["missing", "empty"])
def test_guard_a_stale_git_file_above_a_subdirectory_is_unchanged(
    tmp_path, fake_home, named
):
    """3.2 — a `.git` file that names no git directory makes no repository root."""
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    (repo / ".git").write_text(f"gitdir: {named}\n")

    assert store_for(fake_home).trust(str(repo / "sub")).ok
    assert list(projects_of(fake_home)) == [str(repo / "sub")]
