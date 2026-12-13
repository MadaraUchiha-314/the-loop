"""What changed between base and head, and the digest of it (T1, T8; R1.1, R6.3)."""

from the_loop.walkthrough.extract import code_digest, is_code_path
from the_loop.walkthrough.gitio import Git, GitError
from walkthrough_support import commit, decls, git, make_repo, model_of

import pytest

BASE = {
    "app/core.py": "def keep():\n    return 1\n\n\ndef change():\n    return 1\n\n\ndef drop():\n    return 1\n",
}


def test_added_modified_and_removed_declarations_are_listed(tmp_path):
    model = model_of(
        tmp_path,
        BASE,
        {
            "app/core.py": "def keep():\n    return 1\n\n\ndef change():\n    return 2\n\n\ndef new():\n    return 3\n"
        },
    )
    found = decls(model)
    assert {k: v["change"] for k, v in found.items()} == {
        "change": "modified",
        "new": "added",
        "drop": "removed",
    }
    assert found["change"]["body"] == [
        " def change():",
        "-    return 1",
        "+    return 2",
    ]
    assert found["new"]["body"] == ["+def new():", "+    return 3"]
    assert found["drop"]["body"] == ["-def drop():", "-    return 1"]


def test_a_declaration_that_only_moved_is_not_listed(tmp_path):
    model = model_of(
        tmp_path,
        BASE,
        {
            "app/core.py": "def drop():\n    return 1\n\n\ndef change():\n    return 1\n\n\n\ndef keep():\n    return 1\n"
        },
    )
    assert decls(model) == {}
    assert [o["reason"] for o in model["otherFiles"]] == ["no declaration changed"]


def test_a_removed_declaration_lists_who_still_uses_it(tmp_path):
    model = model_of(
        tmp_path,
        {
            "a.py": "def gone():\n    return 1\n",
            "b.py": "from a import gone\n\n\ndef user():\n    return gone()\n",
        },
        {"a.py": "X = 1\n"},
    )
    assert [u["name"] for u in decls(model)["gone"]["usedBy"]] == ["user"]


def test_a_file_the_cli_cannot_parse_is_listed_with_its_changed_lines(tmp_path):
    model = model_of(tmp_path, {"run.sh": "a\nb\nc\n"}, {"run.sh": "a\nB\nc\nd\n"})
    assert model["modules"] == []
    assert model["otherFiles"] == [
        {
            "path": "run.sh",
            "change": "modified",
            "reason": "no extractor for this file type",
            "ranges": [[2, 2], [4, 4]],
        }
    ]


def test_parsing_never_executes_the_code(tmp_path):
    """Abuse case 8: a module that writes a marker when imported leaves none."""
    marker = tmp_path / "marker"
    source = f"open({str(marker)!r}, 'w').write('ran')\n\n\ndef f():\n    return 1\n"
    model = model_of(tmp_path, {}, {"evil.py": source})
    assert "f" in decls(model)
    assert not marker.exists()


def test_the_digest_ignores_the_spec_folder_and_prose(tmp_path):
    repo, base, _ = make_repo(
        tmp_path, BASE, {"app/core.py": "def keep():\n    return 2\n"}
    )
    g = Git(str(repo))
    exclude = ["docs/specs/issue-1"]
    first = code_digest(g.changed(base, "HEAD"), exclude)
    commit(
        repo,
        {
            "docs/specs/issue-1/walkthrough/walkthrough.html": "<html>",
            "README.md": "more\n",
        },
        "page",
    )
    assert code_digest(g.changed(base, "HEAD"), exclude) == first
    commit(repo, {"app/core.py": "def keep():\n    return 3\n"}, "code")
    assert code_digest(g.changed(base, "HEAD"), exclude) != first


def test_what_counts_as_code():
    assert (
        is_code_path("cli/a.py")
        and is_code_path("config.yaml")
        and is_code_path("run.sh")
    )
    assert not is_code_path("README.md") and not is_code_path("docs/x.png")
    assert not is_code_path(
        "docs/specs/issue-1/design/page.html", ["docs/specs/issue-1"]
    )
    assert is_code_path("docs/specs/issue-10/x.py", ["docs/specs/issue-1"])


def test_a_pull_request_with_no_code_change_has_an_empty_model(tmp_path):
    model = model_of(tmp_path, {}, {"docs/guide.md": "words\n"})
    assert (model["modules"], model["tests"], model["otherFiles"]) == ([], [], [])


def test_a_ref_that_looks_like_an_option_is_refused(tmp_path):
    repo, _, _ = make_repo(tmp_path, {}, {"a.py": "X = 1\n"})
    with pytest.raises(GitError):
        Git(str(repo)).resolve("--output=/tmp/x")
    with pytest.raises(GitError):
        Git(str(repo)).resolve("no-such-branch")


def test_a_shell_metacharacter_in_a_ref_reaches_git_as_one_argument(tmp_path):
    repo, _, _ = make_repo(tmp_path, {}, {"a.py": "X = 1\n"})
    marker = tmp_path / "pwned"
    with pytest.raises(GitError):
        Git(str(repo)).resolve(f"HEAD; touch {marker}")
    assert not marker.exists()


def test_the_model_is_the_same_bytes_twice(tmp_path):
    from the_loop.walkthrough.build import dump
    from the_loop.walkthrough.extract import extract_model

    repo, base, head = make_repo(
        tmp_path, BASE, {"app/core.py": "def keep():\n    return 5\n"}
    )
    assert dump(extract_model(Git(str(repo)), base, head)) == dump(
        extract_model(Git(str(repo)), base, head)
    )
    assert git(repo, "status", "--porcelain") == ""
