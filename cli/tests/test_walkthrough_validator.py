"""The notes are checked against the model (T1, T8; R1.9, R1.10, R2.1-R2.5)."""

import pytest

from the_loop.walkthrough import notes
from the_loop.walkthrough.build import build
from walkthrough_support import commit, make_repo, read_model

BASE = {"app.py": "def f():\n    return 1\n", "run.sh": "one\ntwo\nthree\n"}
HEAD = {
    "app.py": "LIMIT = 3\n_HIDDEN = 4\n\n\ndef f():\n    return 2\n",
    "run.sh": "one\nTWO\nthree\nfour\n",
}


@pytest.fixture
def built(tmp_path):
    repo, base, head = make_repo(tmp_path, BASE, HEAD)
    out = tmp_path / "out"
    result = build(str(repo), base, head, out, key="pr-1", pull_request={"number": 1})
    return repo, base, out, result


def _write_notes(out, **parts):
    import json

    data = notes.empty_notes()
    data.update(parts)
    (out / "pr-1.notes.json").write_text(json.dumps(data), encoding="utf-8")


def _rebuild(built):
    repo, base, out, _ = built
    return build(str(repo), base, "HEAD", out, key="pr-1", pull_request={"number": 1})


def test_a_first_build_lists_every_explanation_as_missing(built):
    _, _, out, result = built
    assert result.missing == [
        "app.py::LIMIT::constant",
        "app.py::f::function",
        "briefing",
    ]
    assert result.stale == [] and not result.complete
    assert (out / "walkthrough.html").exists() and (out / "pr-1.model.json").exists()


def test_an_internal_constant_needs_no_explanation(built):
    _, _, out, result = built
    model = read_model(out / "pr-1.model.json")
    assert "app.py::_HIDDEN::constant" not in dict(notes.required(model))
    assert notes.check(model, notes.empty_notes())["status"][
        "app.py::_HIDDEN::constant"
    ] == ("optional")


BRIEFING = {"card": "What changed.", "effort": {"score": 2, "reason": "Small."}}


def _complete(out):
    model = read_model(out / "pr-1.model.json")
    return {
        item_id: {"hash": item_hash, "text": f"about {item_id}"}
        for item_id, item_hash in notes.required(model)
    }


def test_matching_hashes_make_the_build_complete(built):
    _, _, out, _ = built
    _write_notes(out, briefing=BRIEFING, explanations=_complete(out))
    result = _rebuild(built)
    assert result.complete and result.missing == [] and result.stale == []


def test_a_changed_body_makes_its_explanation_stale(built):
    repo, _, out, _ = built
    _write_notes(out, briefing=BRIEFING, explanations=_complete(out))
    commit(repo, {"app.py": HEAD["app.py"].replace("return 2", "return 3")}, "again")
    result = _rebuild(built)
    assert result.stale == ["app.py::f::function"]
    assert result.missing == []
    page = (out / "walkthrough.html").read_text(encoding="utf-8")
    assert '"status":"stale"' in page and "about app.py::f::function" not in page


def test_a_note_for_an_unknown_declaration_refuses_the_build(built):
    _, _, out, _ = built
    before = (out / "walkthrough.html").read_bytes()
    _write_notes(
        out, explanations={"app.py::invented::function": {"hash": "x", "text": "y"}}
    )
    with pytest.raises(notes.Refused, match="app.py::invented::function"):
        _rebuild(built)
    assert (out / "walkthrough.html").read_bytes() == before


def test_an_agent_entry_for_an_unparsed_file_is_accepted_and_marked(built):
    _, _, out, _ = built
    entry = {
        "path": "run.sh",
        "name": "second step",
        "kind": "section",
        "startLine": 2,
        "endLine": 2,
    }
    _write_notes(out, entries=[entry])
    result = _rebuild(built)
    assert "run.sh::second step::section" in result.missing
    model = read_model(out / "pr-1.model.json")
    (stored,) = model["agentEntries"]
    assert stored["agent"] is True and stored["body"] == ["+TWO"]
    page = (out / "walkthrough.html").read_text(encoding="utf-8")
    assert '"agent":true' in page


@pytest.mark.parametrize(
    "entry, reason",
    [
        (
            {
                "path": "../outside.sh",
                "name": "n",
                "kind": "section",
                "startLine": 1,
                "endLine": 1,
            },
            "leaves the repository",
        ),
        (
            {
                "path": "/etc/passwd",
                "name": "n",
                "kind": "section",
                "startLine": 1,
                "endLine": 1,
            },
            "absolute",
        ),
        (
            {
                "path": "README.md",
                "name": "n",
                "kind": "section",
                "startLine": 1,
                "endLine": 1,
            },
            "not a changed file",
        ),
        (
            {
                "path": "app.py",
                "name": "n",
                "kind": "function",
                "startLine": 1,
                "endLine": 1,
            },
            "already extracts",
        ),
        (
            {
                "path": "run.sh",
                "name": "n",
                "kind": "section",
                "startLine": 1,
                "endLine": 1,
            },
            "outside the diff",
        ),
        (
            {
                "path": "run.sh",
                "name": "n",
                "kind": "section",
                "startLine": 3,
                "endLine": 99,
            },
            "outside run.sh",
        ),
        (
            {
                "path": "run.sh",
                "name": "n",
                "kind": "virus",
                "startLine": 2,
                "endLine": 2,
            },
            "unknown kind",
        ),
    ],
)
def test_an_entry_outside_the_change_refuses_the_build(built, entry, reason):
    """Abuse case 3: a path or lines the diff does not contain. No page is written."""
    _, _, out, _ = built
    before = (out / "walkthrough.html").read_bytes()
    _write_notes(out, entries=[entry])
    with pytest.raises(notes.Refused, match=reason):
        _rebuild(built)
    assert (out / "walkthrough.html").read_bytes() == before


def test_notes_that_are_not_an_object_are_refused():
    model = {"modules": [], "tests": [], "otherFiles": []}
    with pytest.raises(notes.Refused):
        notes.check(model, {"explanations": ["a"]})


def test_every_explanation_without_a_subject_is_named_at_once():
    model = {"modules": [], "tests": [], "otherFiles": []}
    extra = {
        "b.py::g::function": {"hash": "x", "text": "y"},
        "a.py::f::function": {"hash": "x", "text": "y"},
    }
    with pytest.raises(
        notes.Refused, match="a.py::f::function, b.py::g::function. Remove"
    ):
        notes.check(model, {"explanations": extra})


@pytest.mark.parametrize(
    "briefing",
    [
        {},
        {"card": "  "},
        {"card": "What changed."},
        {"card": "What changed.", "effort": {"reason": "no score"}},
        {"card": "What changed.", "effort": {"score": 9}},
        {"card": "What changed.", "effort": {"score": True}},
        {"effort": {"score": 2}},
    ],
)
def test_a_briefing_without_its_card_or_its_score_is_missing(briefing):
    """R4.3: the description shows the card and the score, so both must exist."""
    model = {
        "modules": [],
        "tests": [],
        "otherFiles": [{"path": "a.txt", "change": "modified", "reason": "x"}],
    }
    assert notes.check(model, {"briefing": briefing})["missing"] == ["briefing"]


def test_a_card_and_a_score_make_the_briefing_current():
    model = {
        "modules": [],
        "tests": [],
        "otherFiles": [{"path": "a.txt", "change": "modified", "reason": "x"}],
    }
    briefing = {"card": "What changed.", "effort": {"score": 2}}
    assert notes.check(model, {"briefing": briefing})["missing"] == []


def test_code_outside_a_declaration_can_be_given_an_entry(tmp_path):
    """The file has cards, and its loose lines are listed: an entry may name them."""
    import json

    base = {"a.py": "def f():\n    return 1\n\n\nif __name__ == '__main__':\n    f()\n"}
    head = {
        "a.py": "def f():\n    return 2\n\n\nif __name__ == '__main__':\n    print(f())\n"
    }
    repo, base_sha, _ = make_repo(tmp_path, base, head)
    out = tmp_path / "out"
    build(str(repo), base_sha, "HEAD", out, key="pr-1")
    data = notes.empty_notes()
    data["entries"] = [
        {
            "path": "a.py",
            "name": "main",
            "kind": "section",
            "startLine": 5,
            "endLine": 6,
        }
    ]
    (out / "pr-1.notes.json").write_text(json.dumps(data), encoding="utf-8")
    result = build(str(repo), base_sha, "HEAD", out, key="pr-1")
    assert "a.py::main::section" in result.missing
    # A line inside a declaration the CLI extracted is still refused.
    data["entries"][0].update(startLine=1, endLine=2)
    (out / "pr-1.notes.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(notes.Refused):
        build(str(repo), base_sha, "HEAD", out, key="pr-1")


@pytest.mark.parametrize(
    "entry, reason",
    [
        ({"name": "f", "kind": "function", "startLine": 6, "endLine": 6}, "already"),
        ({"name": "main", "kind": "section", "startLine": 2, "endLine": 6}, "covers"),
    ],
)
def test_an_entry_cannot_stand_in_for_a_declaration_the_cli_extracted(
    tmp_path, entry, reason
):
    """An entry with a declaration's id would replace its card and its hash."""
    import json

    base = {"a.py": "def f():\n    return 1\n\n\nif __name__ == '__main__':\n    f()\n"}
    head = {
        "a.py": "def f():\n    return 2\n\n\nif __name__ == '__main__':\n    print(f())\n"
    }
    repo, base_sha, _ = make_repo(tmp_path, base, head)
    out = tmp_path / "out"
    build(str(repo), base_sha, "HEAD", out, key="pr-1")
    data = notes.empty_notes()
    data["entries"] = [dict(entry, path="a.py")]
    (out / "pr-1.notes.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(notes.Refused, match=reason):
        build(str(repo), base_sha, "HEAD", out, key="pr-1")
