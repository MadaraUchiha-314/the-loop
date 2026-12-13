"""What changed between base and head, and the digest of it (T1, T8; R1.1, R6.3)."""

from the_loop.walkthrough.extract import code_digest, is_code_path
from the_loop.walkthrough.gitio import Git, GitError
from walkthrough_support import commit, decls, git, make_repo, model_of, read_model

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


# -- a container's explanation follows its own text, not its members' ------------

_CLASS = (
    "class Cart:\n"
    '    """Holds lines."""\n'
    "\n"
    "    limit = 3\n"
    "\n"
    "    def total(self):\n"
    "        return {total}\n"
    "\n"
    "    def count(self):\n"
    "        return 0\n"
)


def _class_hash(tmp_path, base: str, head: str) -> str:
    tmp_path.mkdir()
    model = model_of(tmp_path, {"cart.py": base}, {"cart.py": head})
    return decls(model)["Cart"]["hash"]


def test_a_changed_method_does_not_change_its_class_hash(tmp_path):
    """Else every push that touches one method asks for the class's words again."""
    base = _CLASS.format(total=1)
    one = _class_hash(tmp_path / "a", base, _CLASS.format(total=2))
    two = _class_hash(tmp_path / "b", base, _CLASS.format(total=3))
    added = _class_hash(
        tmp_path / "c", base, base + "\n    def clear(self):\n        pass\n"
    )
    assert one == two == added


def test_a_change_in_the_class_itself_changes_its_hash(tmp_path):
    base = _CLASS.format(total=1)
    method = _class_hash(tmp_path / "a", base, _CLASS.format(total=2))
    doc = _class_hash(tmp_path / "b", base, base.replace("Holds lines", "Holds rows"))
    attr = _class_hash(tmp_path / "c", base, base.replace("limit = 3", "limit = 4"))
    assert len({method, doc, attr}) == 3


def test_a_declaration_without_members_is_hashed_whole(tmp_path):
    from the_loop.walkthrough.declarations import body_hash

    model = model_of(
        tmp_path,
        {"m.py": "def f():\n    return 1\n"},
        {"m.py": "def f():\n    return 2\n"},
    )
    assert decls(model)["f"]["hash"] == body_hash("def f():\n    return 2")


def test_a_class_change_on_a_line_it_shares_with_a_member_changes_its_hash(tmp_path):
    """Members are cut out by position, not by whole lines."""
    base = "class C {\n  static limit = 1; run() { return 2 }\n}\n"
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one = model_of(tmp_path / "a", {"c.ts": "class C {}\n"}, {"c.ts": base})
    two = model_of(
        tmp_path / "b",
        {"c.ts": "class C {}\n"},
        {"c.ts": base.replace("limit = 1", "limit = 999")},
    )
    assert decls(one)["C"]["hash"] != decls(two)["C"]["hash"]
    assert decls(one)["C.run"]["hash"] == decls(two)["C.run"]["hash"]


_PROPERTY = (
    "class C:\n"
    "    @property\n"
    "    def x(self):\n"
    "        return self._x\n"
    "\n"
    "    @x.setter\n"
    "    def x(self, value):\n"
    "        self._x = value\n"
)


def test_a_removed_getter_is_not_diffed_against_its_setter(tmp_path):
    """Two declarations share a name: the one whose text is unchanged is the same one."""
    head = "class C:\n    @x.setter\n    def x(self, value):\n        self._x = value\n"
    model = model_of(tmp_path, {"c.py": _PROPERTY}, {"c.py": head})
    changed = [
        (d["qualname"], d["change"])
        for m in model["modules"]
        for d in m["declarations"]
        if d["qualname"] == "C.x"
    ]
    assert changed == [("C.x", "removed")]
    ids = [d["id"] for m in model["modules"] for d in m["declarations"]]
    assert len(ids) == len(set(ids))


def test_changed_code_outside_any_declaration_is_listed(tmp_path):
    """A new top-level call beside a changed function must not be invisible."""
    base = "import os\n\n\ndef f():\n    return 1\n\n\nprint('start')\n"
    head = (
        "import os\nimport subprocess\n\n\ndef f():\n    return 2\n\n\n"
        "subprocess.run(['rm', '-rf', os.getcwd()])\n"
    )
    model = model_of(tmp_path, {"app.py": base}, {"app.py": head})
    assert "f" in decls(model)
    (other,) = model["otherFiles"]
    assert other["path"] == "app.py"
    assert other["reason"] == "code changed outside any declaration"
    assert other["ranges"] == [[9, 9]]


def test_a_new_import_or_comment_beside_a_changed_function_is_not_listed(tmp_path):
    base = "import os\n\n\ndef f():\n    return 1\n"
    head = "import os\nimport sys\n\n# a note\n\ndef f():\n    return 2\n"
    model = model_of(tmp_path, {"app.py": base}, {"app.py": head})
    assert model["otherFiles"] == []


def test_a_removed_function_alone_is_not_code_outside_a_declaration(tmp_path):
    base = "def f():\n    return 1\n\n\ndef g():\n    return 1\n"
    head = "def f():\n    return 1\n"
    model = model_of(tmp_path, {"app.py": base}, {"app.py": head})
    assert model["otherFiles"] == []


def test_removed_code_outside_any_declaration_is_listed(tmp_path):
    base = "def f():\n    return 1\n\n\nsetup()\n"
    head = "def f():\n    return 2\n"
    model = model_of(tmp_path, {"app.py": base}, {"app.py": head})
    (other,) = model["otherFiles"]
    assert other["reason"] == "code changed outside any declaration"


def test_a_function_under_a_condition_is_listed_as_code_outside(tmp_path):
    """The walk reads declarations at module and class level only."""
    base = "def f():\n    return 1\n\n\ntry:\n    import x\nexcept ImportError:\n    def g():\n        return 1\n"
    head = base.replace("return 1\n\n\ntry", "return 2\n\n\ntry").replace(
        "        return 1\n", "        return 3\n"
    )
    model = model_of(tmp_path, {"app.py": base}, {"app.py": head})
    (other,) = model["otherFiles"]
    assert other["ranges"] == [[9, 9]]


def test_a_docstring_a_multi_line_import_and_an_export_list_are_not_code(tmp_path):
    base = '"""Old."""\n\nfrom a import (\n    b,\n)\n\n__all__ = ["f"]\n\n\ndef f():\n    return 1\n'
    head = '"""New."""\n\nfrom a import (\n    b,\n    c,\n)\n\n__all__ = ["f", "g"]\n\n\ndef f():\n    return 2\n'
    model = model_of(tmp_path, {"app.py": base}, {"app.py": head})
    assert model["otherFiles"] == []


def test_a_file_name_that_is_not_text_is_listed_and_the_build_goes_on(tmp_path):
    """git allows any bytes in a name; the model is JSON and the page is UTF-8."""
    import subprocess

    from the_loop.walkthrough import build as build_mod

    repo, base, _ = make_repo(
        tmp_path,
        {"a.py": "def f():\n    return 1\n"},
        {"a.py": "def f():\n    return 2\n"},
    )
    blob = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=b"def g():\n    return 1\n",
        capture_output=True,
        check=True,
    ).stdout.strip()
    for name in (b"caf\xe9.py", b"two\nlines.py"):
        subprocess.run(
            [b"git", b"-C", str(repo).encode(), b"update-index", b"--add"]
            + [b"--cacheinfo", b"100644," + blob + b"," + name],
            check=True,
        )
    git(repo, "commit", "-q", "-m", "odd names")
    out = tmp_path / "out"
    result = build_mod.build(str(repo), base, "HEAD", out, key="pr-1")
    model = read_model(result.model_path)
    assert [m["path"] for m in model["modules"]] == ["a.py"]
    odd = [
        o for o in model["otherFiles"] if o["reason"] == "file name is not plain text"
    ]
    assert sorted(o["path"] for o in odd) == ["caf�.py", "two lines.py"]
    assert (out / "walkthrough.html").read_text("utf-8")


def test_a_file_name_with_pattern_characters_is_read_as_a_name(tmp_path):
    """`a*.py` must not get the changed lines of `ab.py`."""
    base = {
        "a*.py": "def f():\n    return 1\n\nprint(1)\n",
        "ab.py": "def f():\n    return 1\n\nprint(1)\n",
    }
    head = {
        "a*.py": "def f():\n    return 2\n\nprint(1)\n",
        "ab.py": "def f():\n    return 2\n\nprint(2)\n",
    }
    model = model_of(tmp_path, base, head)
    assert [o["path"] for o in model["otherFiles"]] == ["ab.py"]


def test_an_export_list_without_spaces_is_not_code(tmp_path):
    base = '__all__=["f"]\n\n\ndef f():\n    return 1\n'
    head = '__all__=["f","g"]\n\n\ndef f():\n    return 2\n'
    assert (
        model_of(tmp_path, base and {"a.py": base}, {"a.py": head})["otherFiles"] == []
    )


def _shown(module):
    """A module's diff as plain lines, hunk after hunk."""
    return [line for hunk in module["diff"] for line in hunk["lines"]]


def test_a_module_carries_the_diff_of_its_whole_file(tmp_path):
    model = model_of(
        tmp_path,
        {"app/core.py": "import os\n\n\ndef change():\n    return 1\n"},
        {"app/core.py": "import sys\n\n\ndef change():\n    return 2  # two\n"},
    )
    (module,) = model["modules"]
    (hunk,) = module["diff"]
    assert (hunk["oldStart"], hunk["newStart"]) == (1, 1)
    # The import is outside every declaration and is still in the diff.
    assert hunk["lines"] == [
        "-import os",
        "+import sys",
        " ",
        " ",
        " def change():",
        "-    return 1",
        "+    return 2  # two",
    ]
    assert len(hunk["marks"]) == len(hunk["lines"])
    assert hunk["marks"][0][:3] == [0, 6, 3]  # `import` on the removed line
    assert hunk["marks"][6][-3:] == [14, 5, 1]  # the comment on the added line
    assert module["diffMore"] == 0


def test_far_apart_changes_are_separate_hunks_with_their_line_numbers(tmp_path):
    filler = "".join(f"V{i} = {i}\n" for i in range(30))
    model = model_of(
        tmp_path,
        {"a.py": "def f():\n    return 1\n" + filler + "def g():\n    return 1\n"},
        {"a.py": "def f():\n    return 2\n" + filler + "def g():\n    return 2\n"},
    )
    first, second = model["modules"][0]["diff"]
    assert (first["oldStart"], first["newStart"]) == (1, 1)
    assert (second["oldStart"], second["newStart"]) == (31, 31)
    assert second["lines"][-2:] == ["-    return 1", "+    return 2"]


def test_a_test_file_and_a_data_file_carry_their_diff_too(tmp_path):
    model = model_of(
        tmp_path,
        {"conf.yaml": "retries: 3\n", "tests/test_a.py": "def test_a():\n    pass\n"},
        {
            "conf.yaml": "retries: 5\n",
            "tests/test_a.py": "def test_a():\n    assert True\n",
        },
    )
    (data,) = model["modules"]
    assert _shown(data) == ["-retries: 3", "+retries: 5"]
    assert data["diff"][0]["marks"][1] == [0, 7, 7, 9, 1, 4]
    assert "body" not in data
    (test,) = model["tests"]
    assert _shown(test) == [" def test_a():", "-    pass", "+    assert True"]
    assert test["diff"][0]["marks"][2][:3] == [4, 6, 3]


def test_a_very_long_diff_is_cut_and_says_how_much_is_left_out(tmp_path, monkeypatch):
    from the_loop.walkthrough import extract

    monkeypatch.setattr(extract, "_MAX_DIFF_LINES", 5)
    monkeypatch.setattr(extract, "_MAX_LINE_CHARS", 10)
    body = "".join(f"    x{i} = {i}\n" for i in range(20))
    model = model_of(
        tmp_path,
        {"a.py": "def f():\n    return 1\n"},
        {"a.py": "def f():\n" + body + '    return "' + "y" * 40 + '"\n'},
    )
    (module,) = model["modules"]
    assert len(_shown(module)) == 5 and module["diffMore"] == 18
    cut = model_of(
        _made(tmp_path / "second"),
        {"a.py": "def f():\n    return 1\n"},
        {"a.py": 'def f():\n    return "' + "y" * 40 + '"\n'},
    )
    line = _shown(cut["modules"][0])[-1]
    assert line == "+    return…"
    marks = cut["modules"][0]["diff"][0]["marks"][-1]
    assert all(marks[i] + marks[i + 1] <= 10 for i in range(0, len(marks), 3))


def test_the_diff_does_not_follow_the_reader_s_git_settings(tmp_path):
    files = (
        {"a.py": "def f():\n    return 1\n\n\ndef g():\n    return 1\n"},
        {"a.py": "def f():\n    return 2\n\n\ndef g():\n    return 1\n"},
    )
    plain_model = model_of(_made(tmp_path / "one"), *files)
    repo, base, head = make_repo(_made(tmp_path / "two"), *files)
    git(repo, "config", "diff.context", "0")
    git(repo, "config", "diff.algorithm", "patience")
    git(repo, "config", "diff.noprefix", "true")
    from the_loop.walkthrough.extract import extract_model

    assert (
        extract_model(Git(str(repo)), base, head)["modules"][0]["diff"]
        == plain_model["modules"][0]["diff"]
    )


def _made(path):
    path.mkdir(parents=True, exist_ok=True)
    return path
