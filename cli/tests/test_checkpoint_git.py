"""Unit tests: the git operations of ``checkpoint save`` / ``resume`` (issue-566).

Requirement: docs/specs/issue-566/requirements.md — R2.4–R2.7, R2.9, R3.1–R3.6,
R6.15, R6.16, and the bounded-waits rule.

Every test runs real git in ``tmp_path``: a bare repository is the remote, and
one or two clones of it are the checkouts. Nothing reaches the network.
"""

import subprocess
from pathlib import Path
from typing import Optional

import pytest

from the_loop import checkpoint_git as cg

REF = "github:octo/repo#566"
INSTANCE = "laptop"
SUBJECT = "the-loop checkpoint: unfinished work on github:octo/repo#566"


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=30
    )
    assert proc.returncode == 0, f"git {args}: {proc.stderr}"
    return proc.stdout.strip()


def configure(repo: Path) -> None:
    git(repo, "config", "user.name", "Test Operator")
    git(repo, "config", "user.email", "operator@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")


def clone(remote: Path, dest: Path) -> Path:
    subprocess.run(
        ["git", "clone", "-q", str(remote), str(dest)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    configure(dest)
    return dest


def commit_file(repo: Path, name: str, text: str, message: str = "work") -> str:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git(repo, "add", "--", name)
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def files_in(repo: Path, rev: str = "HEAD") -> set:
    out = git(repo, "show", "--name-only", "--format=", rev)
    return set(out.splitlines())


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch, tmp_path):
    """Keep the operator's own git configuration and any hook-exported
    repository pointers out of the temporary repositories."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-global-config"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(tmp_path / "no-system-config"))


@pytest.fixture
def remote(tmp_path) -> Path:
    path = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(path)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return path


@pytest.fixture
def checkout(tmp_path, remote) -> Path:
    """A clone on ``main`` with one pushed commit and a ``.gitignore``."""
    work = clone(remote, tmp_path / "work")
    git(work, "checkout", "-q", "-B", "main")
    (work / ".gitignore").write_text("*.log\nbuild/\n", encoding="utf-8")
    (work / "tracked.txt").write_text("one\n", encoding="utf-8")
    git(work, "add", "--", ".gitignore", "tracked.txt")
    git(work, "commit", "-q", "-m", "initial")
    git(work, "push", "-q", "origin", "main")
    return work


@pytest.fixture
def other(tmp_path, remote, checkout) -> Path:
    """A second clone: the machine that moves the remote branch."""
    return clone(remote, tmp_path / "other")


def try_save(checkout: Path, **overrides: str) -> Optional[cg.CommitResult]:
    values = dict(work_item_ref=REF, instance=INSTANCE, message_subject=SUBJECT)
    values.update(overrides)
    return cg.checkpoint_commit(
        checkout,
        work_item_ref=values["work_item_ref"],
        instance=values["instance"],
        message_subject=values["message_subject"],
    )


def save(checkout: Path, **overrides: str) -> cg.CommitResult:
    result = try_save(checkout, **overrides)
    assert result is not None, "expected a checkpoint commit"
    return result


class GitSpy:
    """Stands in for ``subprocess.run`` and records every argv it is given."""

    def __init__(self):
        self.calls = []

    def __call__(self, argv, *args, **kwargs):
        self.calls.append(list(argv))
        raise AssertionError(f"git was run: {argv}")


@pytest.fixture
def spy(monkeypatch) -> GitSpy:
    instance = GitSpy()
    monkeypatch.setattr(cg.subprocess, "run", instance)
    return instance


# --- names -----------------------------------------------------------------

BAD_REF_NAMES = [
    "",
    "-",
    "-f",
    "--force",
    "--upload-pack=touch x",
    "a..b",
    "a b",
    " leading",
    "trailing ",
    "tab\tname",
    "new\nline",
    "nul\x00name",
    "bell\x07",
    "del\x7f",
    "a@{b",
    "@",
    "name.lock",
    "dir.lock/name",
    "a~b",
    "a^b",
    "a:b",
    "a?b",
    "a*b",
    "a[b",
    "a\\b",
    "/leading",
    "trailing/",
    "double//slash",
    ".hidden",
    "dir/.hidden",
    "ends.",
    "x" * 300,
]

GOOD_REF_NAMES = [
    "main",
    "the-loop/issue-566-checkpoint-save-resume",
    "feature/a.b_c-1",
    "release/1.0",
    "user@host",
    "refs/heads/main",
]


@pytest.mark.parametrize("name", BAD_REF_NAMES)
def test_bad_ref_name_is_refused(name):
    with pytest.raises(cg.InvalidRefNameError):
        cg.validate_ref_name(name)


@pytest.mark.parametrize("name", GOOD_REF_NAMES)
def test_good_ref_name_is_returned(name):
    assert cg.validate_ref_name(name) == name


@pytest.mark.parametrize("name", GOOD_REF_NAMES)
def test_ref_name_rules_agree_with_git(name, tmp_path):
    proc = subprocess.run(
        ["git", "check-ref-format", "--allow-onelevel", name],
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 0


@pytest.mark.parametrize("name", [n for n in BAD_REF_NAMES if n and "\x00" not in n])
def test_everything_git_refuses_is_refused(name):
    """The rules may be stricter than git's, never looser."""
    proc = subprocess.run(
        # Prefixed, so a name that begins with '-' is not read as an option.
        ["git", "check-ref-format", "refs/x/" + name],
        capture_output=True,
        timeout=30,
    )
    if proc.returncode != 0:
        with pytest.raises(cg.InvalidRefNameError):
            cg.validate_ref_name(name)


@pytest.mark.parametrize("name", ["", None, 7, "x" * 300])
def test_ref_name_must_be_a_bounded_string(name):
    with pytest.raises(cg.InvalidRefNameError):
        cg.validate_ref_name(name)


@pytest.mark.parametrize(
    "name",
    ["octo/repo", "MadaraUchiha-314/the-loop", "octo/.github", "o/repo.name_1"],
)
def test_good_repository_is_returned(name):
    assert cg.validate_repository(name) == name


@pytest.mark.parametrize(
    "name",
    [
        "",
        "repo",
        "-octo/repo",
        "octo/-repo",
        "octo/repo/extra",
        "octo/..",
        "octo/.",
        "../repo",
        "octo/re po",
        "octo/repo\n",
        "octo/repo;rm",
        "octo/$(x)",
        "https://github.com/octo/repo",
        "octo/" + "r" * 300,
        None,
    ],
)
def test_bad_repository_is_refused(name):
    with pytest.raises(cg.InvalidRepositoryError):
        cg.validate_repository(name)


@pytest.mark.parametrize("name", ["--force", "a..b", "a b", "x\x07", "a@{1}", "b.lock"])
def test_refused_ref_name_runs_no_git_command(name, spy, tmp_path):
    with pytest.raises(cg.InvalidRefNameError):
        cg.remote_branch_exists(tmp_path, name)
    with pytest.raises(cg.InvalidRefNameError):
        cg.remote_branch_exists("https://example.invalid/octo/repo.git", name)
    with pytest.raises(cg.InvalidRefNameError):
        cg.fetch_and_fast_forward(tmp_path, name)
    with pytest.raises(cg.InvalidRefNameError):
        cg.push(tmp_path, remote=name)
    with pytest.raises(cg.InvalidRefNameError):
        cg.status(tmp_path, remote=name)
    with pytest.raises(cg.InvalidRefNameError):
        cg.is_checkpoint_commit(tmp_path, name)
    assert spy.calls == []


@pytest.mark.parametrize(
    "url", ["-oProxyCommand=x", "--upload-pack=x", "ext::sh -c x", ""]
)
def test_refused_remote_url_runs_no_git_command(url, spy):
    with pytest.raises(cg.InvalidValueError):
        cg.remote_branch_exists(url, "main")
    assert spy.calls == []


def test_names_reach_git_only_after_end_of_options_or_fully_qualified(
    checkout, monkeypatch
):
    seen = []
    real = subprocess.run

    def record(argv, *args, **kwargs):
        seen.append(list(argv))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(cg.subprocess, "run", record)
    cg.remote_branch_exists(checkout, "main")
    cg.fetch_and_fast_forward(checkout, "main")
    cg.push(checkout)
    for argv in seen:
        assert isinstance(argv, list) and argv[0] == "git"
        for index, word in enumerate(argv):
            if word in ("main", "origin"):
                assert "--" in argv[:index], argv
    assert not any(
        "--force" in a or "-f" in a or "--force-with-lease" in a for a in seen
    )


# --- status ------------------------------------------------------------------


def test_status_of_a_clean_pushed_checkout(checkout):
    state = cg.status(checkout)
    assert state.branch == "main"
    assert state.head == git(checkout, "rev-parse", "HEAD")
    assert state.tracked_changes is False
    assert state.untracked == ()
    assert state.dirty is False
    assert state.remote_head == state.head
    assert (state.ahead, state.behind) == (0, 0)
    assert state.head_is_checkpoint is False


def test_status_reports_changes_untracked_and_ahead(checkout):
    commit_file(checkout, "new.txt", "x\n")
    (checkout / "tracked.txt").write_text("two\n", encoding="utf-8")
    (checkout / "notes.md").write_text("n\n", encoding="utf-8")
    (checkout / "sub").mkdir()
    (checkout / "sub" / "deep.txt").write_text("d\n", encoding="utf-8")
    (checkout / "debug.log").write_text("ignored\n", encoding="utf-8")
    state = cg.status(checkout)
    assert state.tracked_changes is True
    assert state.untracked == ("notes.md", "sub/deep.txt")
    assert state.dirty is True
    assert (state.ahead, state.behind) == (1, 0)


def test_status_of_a_detached_head(checkout):
    git(checkout, "checkout", "-q", "--detach")
    state = cg.status(checkout)
    assert state.branch is None
    assert state.remote_head is None
    assert (state.ahead, state.behind) == (None, None)


def test_status_without_a_remote_branch(checkout):
    git(checkout, "checkout", "-q", "-b", "local-only")
    state = cg.status(checkout)
    assert state.branch == "local-only"
    assert state.remote_head is None
    assert (state.ahead, state.behind) == (None, None)


def test_status_counts_commits_behind_after_a_fetch(checkout, other):
    commit_file(other, "theirs.txt", "t\n")
    git(other, "push", "-q", "origin", "main")
    git(checkout, "fetch", "-q", "origin")
    state = cg.status(checkout)
    assert (state.ahead, state.behind) == (0, 1)


def test_status_of_a_directory_that_is_no_checkout(tmp_path):
    with pytest.raises(cg.GitCommandError) as caught:
        cg.status(tmp_path)
    assert caught.value.checkout == tmp_path


# --- the checkpoint commit ---------------------------------------------------


def test_trailer_is_written_and_recognised(checkout):
    (checkout / "tracked.txt").write_text("two\n", encoding="utf-8")
    result = save(checkout)
    assert result.sha == git(checkout, "rev-parse", "HEAD")
    assert result.branch == "main"
    body = git(checkout, "log", "-1", "--format=%B")
    assert body.splitlines()[0] == SUBJECT
    trailers = git(checkout, "log", "-1", "--format=%(trailers:only,unfold)")
    assert trailers.splitlines() == [
        f"The-Loop-Checkpoint: {REF}",
        f"The-Loop-Instance: {INSTANCE}",
    ]
    assert cg.is_checkpoint_commit(checkout) is True
    assert cg.is_checkpoint_commit(checkout, result.sha) is True
    assert cg.status(checkout).head_is_checkpoint is True


def test_same_wording_without_the_trailer_is_not_a_checkpoint_commit(checkout):
    commit_file(checkout, "a.txt", "a\n", message=SUBJECT)
    assert cg.is_checkpoint_commit(checkout) is False


def test_trailer_text_outside_the_trailer_block_is_not_a_checkpoint_commit(checkout):
    message = f"{SUBJECT}\n\nThe-Loop-Checkpoint: {REF}\n\nA closing paragraph."
    commit_file(checkout, "a.txt", "a\n", message=message)
    assert cg.is_checkpoint_commit(checkout) is False


def test_trailer_alone_makes_a_checkpoint_commit_whatever_the_subject(checkout):
    message = f"an unrelated subject\n\nThe-Loop-Checkpoint: {REF}"
    commit_file(checkout, "a.txt", "a\n", message=message)
    assert cg.is_checkpoint_commit(checkout) is True
    assert cg.is_checkpoint_commit(checkout, "HEAD~1") is False


def test_commit_uses_the_operators_identity(checkout):
    (checkout / "tracked.txt").write_text("two\n", encoding="utf-8")
    save(checkout)
    assert git(checkout, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
        "Test Operator <operator@example.invalid>|"
        "Test Operator <operator@example.invalid>"
    )


def test_untracked_files_are_included_and_listed_and_ignored_files_are_absent(
    checkout,
):
    (checkout / "tracked.txt").write_text("two\n", encoding="utf-8")
    (checkout / "notes.md").write_text("n\n", encoding="utf-8")
    (checkout / "sub").mkdir()
    (checkout / "sub" / "deep file.txt").write_text("d\n", encoding="utf-8")
    (checkout / "debug.log").write_text("ignored\n", encoding="utf-8")
    (checkout / "build").mkdir()
    (checkout / "build" / "out.bin").write_text("ignored\n", encoding="utf-8")
    before = git(checkout, "rev-parse", "HEAD")

    result = save(checkout)

    assert result.untracked_added == ("notes.md", "sub/deep file.txt")
    assert files_in(checkout) == {"tracked.txt", "notes.md", "sub/deep file.txt"}
    assert git(checkout, "rev-parse", "HEAD~1") == before  # exactly one commit
    assert (checkout / "debug.log").exists() and (checkout / "build/out.bin").exists()
    assert cg.status(checkout).dirty is False


def test_deletions_and_renames_are_recorded(checkout):
    commit_file(checkout, "old.txt", "a long enough body to be seen as a rename\n")
    (checkout / "old.txt").rename(checkout / "renamed.txt")
    (checkout / "tracked.txt").unlink()
    result = save(checkout)
    tree = set(git(checkout, "ls-tree", "-r", "--name-only", "HEAD").splitlines())
    assert tree == {".gitignore", "renamed.txt"}
    assert result.untracked_added == ("renamed.txt",)


def test_nothing_to_commit_creates_no_commit(checkout):
    (checkout / "debug.log").write_text("ignored\n", encoding="utf-8")
    before = git(checkout, "rev-parse", "HEAD")
    assert try_save(checkout) is None
    assert git(checkout, "rev-parse", "HEAD") == before


def test_detached_head_is_refused(checkout):
    git(checkout, "checkout", "-q", "--detach")
    (checkout / "tracked.txt").write_text("two\n", encoding="utf-8")
    before = git(checkout, "rev-parse", "HEAD")
    with pytest.raises(cg.NotOnBranchError) as caught:
        save(checkout)
    assert caught.value.checkout == checkout
    assert str(checkout) in str(caught.value)
    assert git(checkout, "rev-parse", "HEAD") == before
    assert git(checkout, "status", "--porcelain") == "M tracked.txt"


def test_machine_local_files_are_left_out_even_when_git_does_not_ignore_them(
    checkout,
):
    local = checkout / ".the-loop" / "local" / "session-credentials"
    local.mkdir(parents=True)
    (local / "s.env").write_text("TOKEN=secret\n", encoding="utf-8")
    (checkout / ".the-loop" / "portable").mkdir()
    (checkout / ".the-loop" / "portable" / "item.json").write_text("{}\n")
    (checkout / "AGENTS.md").write_text("managed block\n", encoding="utf-8")
    (checkout / "docs").mkdir()
    (checkout / "docs" / "work-item-state.lock").write_text("", encoding="utf-8")

    result = save(checkout)

    assert result.untracked_added == (".the-loop/portable/item.json",)
    assert files_in(checkout) == {".the-loop/portable/item.json"}
    # Left out, not deleted, and not counted as unsaved work afterwards.
    assert (local / "s.env").exists() and (checkout / "AGENTS.md").exists()
    assert cg.status(checkout).dirty is False
    assert cg.changed_since_push(checkout, result.sha) is False


def test_only_machine_local_files_means_nothing_to_commit(checkout):
    (checkout / ".the-loop" / "local").mkdir(parents=True)
    (checkout / ".the-loop" / "local" / "x.json").write_text("{}\n")
    assert try_save(checkout) is None


def test_a_staged_machine_local_file_is_still_left_out(checkout):
    (checkout / ".the-loop" / "local").mkdir(parents=True)
    (checkout / ".the-loop" / "local" / "x.json").write_text("{}\n")
    git(checkout, "add", "-f", "--", ".the-loop/local/x.json")
    (checkout / "tracked.txt").write_text("two\n", encoding="utf-8")
    save(checkout)
    assert files_in(checkout) == {"tracked.txt"}


def test_a_tracked_instructions_file_is_committed(checkout):
    """The project's own AGENTS.md is work; only an untracked one is the-loop's."""
    commit_file(checkout, "AGENTS.md", "project rules\n")
    (checkout / "AGENTS.md").write_text("project rules, edited\n", encoding="utf-8")
    save(checkout)
    assert files_in(checkout) == {"AGENTS.md"}


def test_every_exclusion_names_its_writer():
    assert cg.MACHINE_LOCAL_PATHS
    for entry in cg.MACHINE_LOCAL_PATHS:
        assert entry.pattern and not entry.pattern.startswith(("-", ":", "/"))
        assert entry.writer


@pytest.mark.parametrize(
    "overrides",
    [
        {"message_subject": ""},
        {"message_subject": "two\nlines"},
        {"message_subject": "s\n\nThe-Loop-Instance: other"},
        {"work_item_ref": ""},
        {"work_item_ref": "ref\nThe-Loop-Instance: other"},
        {"work_item_ref": "ref with\x07bell"},
        {"instance": "Not A Name"},
        {"instance": "x\ny"},
        {"instance": "laptop\n"},
    ],
)
def test_message_values_of_an_open_form_are_refused(checkout, overrides):
    (checkout / "tracked.txt").write_text("two\n", encoding="utf-8")
    before = git(checkout, "rev-parse", "HEAD")
    with pytest.raises(cg.InvalidValueError):
        save(checkout, **overrides)
    assert git(checkout, "rev-parse", "HEAD") == before


# --- push ----------------------------------------------------------------------


def test_push_includes_earlier_unpushed_commits(checkout, remote):
    first = commit_file(checkout, "agent.txt", "the agent's own commit\n")
    (checkout / "tracked.txt").write_text("two\n", encoding="utf-8")
    saved = save(checkout)

    result = cg.push(checkout)

    assert result.branch == "main" and result.remote == "origin"
    assert result.sha == saved.sha
    assert git(remote, "rev-parse", "refs/heads/main") == saved.sha
    assert first in git(remote, "rev-list", "refs/heads/main").splitlines()
    state = cg.status(checkout)
    assert state.remote_head == saved.sha and state.ahead == 0


def test_push_creates_the_same_named_branch(checkout, remote):
    git(checkout, "checkout", "-q", "-b", "the-loop/issue-566")
    sha = commit_file(checkout, "a.txt", "a\n")
    cg.push(checkout)
    assert git(remote, "rev-parse", "refs/heads/the-loop/issue-566") == sha
    assert git(remote, "rev-parse", "refs/heads/main") != sha


def test_rejected_push_raises_and_nothing_is_forced(checkout, other, remote):
    theirs = commit_file(other, "theirs.txt", "t\n")
    git(other, "push", "-q", "origin", "main")
    mine = commit_file(checkout, "mine.txt", "m\n")

    with pytest.raises(cg.PushRejectedError) as caught:
        cg.push(checkout)

    assert caught.value.checkout == checkout
    assert caught.value.reason
    assert str(checkout) in str(caught.value)
    assert git(remote, "rev-parse", "refs/heads/main") == theirs
    assert git(checkout, "rev-parse", "HEAD") == mine  # nothing rewritten locally


def test_push_of_a_detached_head_is_refused(checkout):
    git(checkout, "checkout", "-q", "--detach")
    with pytest.raises(cg.NotOnBranchError):
        cg.push(checkout)


def test_push_to_a_remote_that_is_gone_is_a_command_error(checkout, remote, tmp_path):
    remote.rename(tmp_path / "moved.git")
    commit_file(checkout, "a.txt", "a\n")
    with pytest.raises(cg.GitCommandError) as caught:
        cg.push(checkout)
    assert caught.value.checkout == checkout


# --- the comparison after the push -------------------------------------------


def test_changed_since_push(checkout):
    pushed = cg.push(checkout).sha
    assert cg.changed_since_push(checkout, pushed) is False

    (checkout / "debug.log").write_text("ignored\n", encoding="utf-8")
    assert cg.changed_since_push(checkout, pushed) is False

    (checkout / "late.txt").write_text("the harness wrote late\n", encoding="utf-8")
    assert cg.changed_since_push(checkout, pushed) is True
    (checkout / "late.txt").unlink()

    (checkout / "tracked.txt").write_text("late edit\n", encoding="utf-8")
    assert cg.changed_since_push(checkout, pushed) is True
    git(checkout, "checkout", "-q", "--", "tracked.txt")

    commit_file(checkout, "late-commit.txt", "c\n")
    assert cg.changed_since_push(checkout, pushed) is True


@pytest.mark.parametrize("sha", ["", "HEAD", "--all", "zzzz", "abc", "a" * 40 + "\n"])
def test_changed_since_push_needs_a_commit_id(checkout, sha):
    with pytest.raises(cg.InvalidValueError):
        cg.changed_since_push(checkout, sha)


# --- the remote branch -------------------------------------------------------


def test_remote_branch_exists_by_checkout_and_by_url(checkout, remote):
    assert cg.remote_branch_exists(checkout, "main") is True
    assert cg.remote_branch_exists(str(remote), "main") is True
    assert cg.remote_branch_exists(checkout, "absent") is False
    assert cg.remote_branch_exists(str(remote), "absent") is False
    # A branch whose name ends with the asked one is another branch.
    assert cg.remote_branch_exists(checkout, "ain") is False
    # Asking created nothing, on either side.
    assert git(remote, "for-each-ref", "--format=%(refname)") == "refs/heads/main"
    assert "absent" not in git(checkout, "for-each-ref", "--format=%(refname)")


def test_remote_branch_exists_fails_closed_when_the_remote_is_unreachable(tmp_path):
    with pytest.raises(cg.GitCommandError):
        cg.remote_branch_exists(str(tmp_path / "no-such-repository.git"), "main")


# --- fetch and fast-forward --------------------------------------------------


def test_fast_forward_when_behind(checkout, other):
    theirs = commit_file(other, "theirs.txt", "t\n")
    git(other, "push", "-q", "origin", "main")
    before = git(checkout, "rev-parse", "HEAD")

    result = cg.fetch_and_fast_forward(checkout, "main")

    assert (result.before, result.after, result.updated) == (before, theirs, True)
    assert git(checkout, "rev-parse", "HEAD") == theirs
    assert (checkout / "theirs.txt").exists()


def test_fast_forward_when_already_current(checkout):
    head = git(checkout, "rev-parse", "HEAD")
    result = cg.fetch_and_fast_forward(checkout, "main")
    assert (result.before, result.after, result.updated) == (head, head, False)


def test_fast_forward_keeps_ignored_and_machine_local_files(checkout, other):
    theirs = commit_file(other, "theirs.txt", "t\n")
    git(other, "push", "-q", "origin", "main")
    (checkout / "debug.log").write_text("ignored\n", encoding="utf-8")
    (checkout / ".the-loop" / "local").mkdir(parents=True)
    (checkout / ".the-loop" / "local" / "x.json").write_text("{}\n")
    cg.fetch_and_fast_forward(checkout, "main")
    assert git(checkout, "rev-parse", "HEAD") == theirs
    assert (checkout / "debug.log").exists()
    assert (checkout / ".the-loop" / "local" / "x.json").exists()


def test_refusal_when_ahead(checkout, other):
    commit_file(other, "theirs.txt", "t\n")
    git(other, "push", "-q", "origin", "main")
    mine = commit_file(checkout, "mine.txt", "m\n")

    with pytest.raises(cg.LocalWorkWouldBeLostError) as caught:
        cg.fetch_and_fast_forward(checkout, "main")

    assert caught.value.checkout == checkout
    assert str(checkout) in str(caught.value)
    assert git(checkout, "rev-parse", "HEAD") == mine
    assert not (checkout / "theirs.txt").exists()


def test_refusal_when_ahead_of_an_unmoved_remote(checkout):
    mine = commit_file(checkout, "mine.txt", "m\n")
    with pytest.raises(cg.LocalWorkWouldBeLostError):
        cg.fetch_and_fast_forward(checkout, "main")
    assert git(checkout, "rev-parse", "HEAD") == mine


@pytest.mark.parametrize("kind", ["tracked", "untracked"])
def test_refusal_when_dirty(checkout, other, kind):
    commit_file(other, "theirs.txt", "t\n")
    git(other, "push", "-q", "origin", "main")
    before = git(checkout, "rev-parse", "HEAD")
    name = "tracked.txt" if kind == "tracked" else "scratch.txt"
    (checkout / name).write_text("unsaved\n", encoding="utf-8")

    with pytest.raises(cg.LocalWorkWouldBeLostError) as caught:
        cg.fetch_and_fast_forward(checkout, "main")

    assert caught.value.checkout == checkout
    assert git(checkout, "rev-parse", "HEAD") == before
    assert (checkout / name).read_text(encoding="utf-8") == "unsaved\n"


def test_refusal_when_the_checkout_is_on_another_branch(checkout):
    git(checkout, "checkout", "-q", "-b", "elsewhere")
    with pytest.raises(cg.WrongBranchError) as caught:
        cg.fetch_and_fast_forward(checkout, "main")
    assert caught.value.checkout == checkout
    assert git(checkout, "symbolic-ref", "--short", "HEAD") == "elsewhere"


def test_fetch_of_a_branch_the_remote_lacks_is_a_command_error(checkout):
    git(checkout, "checkout", "-q", "-b", "local-only")
    with pytest.raises(cg.GitCommandError):
        cg.fetch_and_fast_forward(checkout, "local-only")


# --- bounded waits -----------------------------------------------------------


def test_every_command_has_a_time_limit(checkout, monkeypatch):
    limits = []
    real = subprocess.run

    def record(argv, *args, **kwargs):
        limits.append(kwargs.get("timeout"))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(cg.subprocess, "run", record)
    (checkout / "tracked.txt").write_text("two\n", encoding="utf-8")
    saved = save(checkout)
    cg.push(checkout)
    cg.changed_since_push(checkout, saved.sha)
    cg.remote_branch_exists(checkout, "main")
    cg.fetch_and_fast_forward(checkout, "main")
    cg.status(checkout)
    assert limits and all(isinstance(t, (int, float)) and t > 0 for t in limits)


def test_a_command_that_reaches_its_limit_raises_a_typed_error(checkout, monkeypatch):
    real = subprocess.run

    def hang(argv, *args, **kwargs):
        if "push" in argv:
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(cg.subprocess, "run", hang)
    with pytest.raises(cg.GitTimeoutError) as caught:
        cg.push(checkout, timeout=7)
    assert caught.value.checkout == checkout
    assert caught.value.limit == 7
    assert "7" in str(caught.value) and "limit" in str(caught.value)


def test_no_command_goes_through_a_shell(checkout, monkeypatch):
    seen = []
    real = subprocess.run

    def record(argv, *args, **kwargs):
        seen.append((argv, kwargs.get("shell", False)))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(cg.subprocess, "run", record)
    cg.status(checkout)
    assert seen and all(isinstance(argv, list) and not shell for argv, shell in seen)
