"""`the-loop walkthrough build|status` against a real git repository (issue-568).

Spec: docs/specs/issue-568/design.md § Interfaces · Testing plan row T2.
"""

import json
import re

import pytest

from the_loop.cli import main
from the_loop.walkthrough import notes as notes_mod
from walkthrough_support import commit, git, make_repo, page_data, read_model

SPEC = "docs/specs/issue-1"
BASE = {
    "shop/cart.py": "RATE = 2\n\n\ndef total(n):\n    return n * RATE\n",
    "shop/graph.yaml": "nodes:\n  - id: review\n    actor: human\n",
    "docs/specs/issue-1/requirements.md": "# req\n",
}
HEAD = {
    "shop/cart.py": (
        "from enum import Enum\n\nRATE = 3\n\n\n"
        "class Mode(Enum):\n    NET = 'net'\n\n\n"
        "class Cart:\n    def add(self, n):\n        return total(n)\n\n\n"
        "def total(n):\n    return n * RATE\n"
    ),
    "shop/graph.yaml": "nodes:\n  - id: review\n    actor: human\n  - id: walk\n    actor: agent\n",
}


def _state(repo, *prs):
    path = repo / SPEC / "work-item-state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "workItem": "issue-1",
                "pullRequests": [
                    {"number": n, "repository": "octo/repo", "state": state}
                    for n, state in prs
                ],
            }
        ),
        encoding="utf-8",
    )


@pytest.fixture
def work_item(tmp_path, monkeypatch):
    repo, base, head = make_repo(tmp_path, BASE, HEAD)
    _state(repo, (7, "open"))
    commit(repo, {}, "state")
    monkeypatch.chdir(repo)
    return repo


def _run(capsys, *argv):
    code = main(["walkthrough", *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _explain_everything(repo, key="pr-7"):
    out = repo / SPEC / "walkthrough"
    model = read_model(out / f"{key}.model.json")
    data = notes_mod.empty_notes()
    data["briefing"] = {
        "card": "What changed and why.",
        "effort": {"score": 2, "reason": "Small."},
    }
    data["explanations"] = {
        i: {"hash": h, "text": f"Explains {i}."} for i, h in notes_mod.required(model)
    }
    (out / f"{key}.notes.json").write_text(json.dumps(data), encoding="utf-8")


def _data(repo):
    page = (repo / SPEC / "walkthrough" / "walkthrough.html").read_text(
        encoding="utf-8"
    )
    return page_data(page)


def test_a_changed_enum_class_and_function_each_get_a_card(work_item, capsys):
    """
    Feature: a code walkthrough for every pull request of a work item
      Requirement: R1.1 (widened to every declaration), R1.8
      Scenario: A changed enum, class and function each get a card
        Given a pull request that adds an enum and a class and changes a constant
        When `the-loop walkthrough build issue-1` runs
        Then the page lists the enum, the class, its method and the constant
        And the build exits 1 and lists the explanations still missing
    """
    code, out, _ = _run(capsys, "build", "issue-1")
    assert code == 1
    assert "explanation(s) missing" in out and "shop/cart.py::Mode::enum" in out
    items = _data(work_item)["tabs"][0]["items"]
    assert {
        i["qualname"]: i["kind"] for i in items.values() if i["kind"] != "setting"
    } == {
        "RATE": "constant",
        "Mode": "enum",
        "Cart": "class",
        "Cart.add": "method",
    }
    assert git(work_item, "log", "--oneline").count("\n") == 2  # build never commits


def test_a_changed_yaml_key_gets_a_setting_card_with_old_and_new_values(
    work_item, capsys
):
    """
    Feature: a code walkthrough for every pull request of a work item
      Requirement: design § How a change becomes a model, step 8
      Scenario: A changed YAML key gets a setting card with old and new values
        Given a pull request that adds one item to a list in a YAML file
        When the walkthrough is built
        Then the page has a setting named after that item
        And the setting lists each new value with no old value
    """
    _run(capsys, "build", "issue-1")
    setting = _data(work_item)["tabs"][0]["items"][
        "shop/graph.yaml::nodes[walk]::setting"
    ]
    assert setting["change"] == "added"
    assert {"path": "nodes[walk].actor", "old": None, "new": "agent"} in setting[
        "values"
    ]


def test_the_same_code_builds_the_same_bytes(work_item, capsys):
    """
    Feature: a code walkthrough for every pull request of a work item
      Requirement: R1.8, NFR determinism
      Scenario: The same code builds the same bytes
        Given a built walkthrough
        When the build runs again with no change
        Then the model, the page and the evidence record are byte-identical
        And the build reports that it wrote nothing
    """
    _run(capsys, "build", "issue-1")
    folder = work_item / SPEC
    files = [p for p in folder.rglob("*") if p.is_file()]
    first = {p: p.read_bytes() for p in files}
    code, out, _ = _run(capsys, "build", "issue-1", "--json")
    assert json.loads(out)["wrote"] == [
        str(folder / "evidence" / "code-walkthrough.md")
    ]
    assert {p: p.read_bytes() for p in files} == first


def test_a_body_change_marks_its_explanation_stale(work_item, capsys):
    """
    Feature: a code walkthrough for every pull request of a work item
      Requirement: R2.2, R2.3
      Scenario: A body change marks its explanation stale
        Given a walkthrough whose every explanation is current
        When the body of one function changes and the walkthrough is rebuilt
        Then the build exits 1 and names that function as stale
        And the page shows a notice in place of its explanation
    """
    _run(capsys, "build", "issue-1")
    _explain_everything(work_item)
    code, out, _ = _run(capsys, "build", "issue-1")
    assert code == 0 and "Every explanation is current" in out
    commit(
        work_item,
        {"shop/cart.py": HEAD["shop/cart.py"].replace("total(n)\n", "total(n) + 0\n")},
        "edit",
    )
    code, out, _ = _run(capsys, "build", "issue-1")
    assert code == 1
    assert re.search(r"stale\s+shop/cart.py::Cart.add::method", out)
    assert (
        _data(work_item)["tabs"][0]["items"]["shop/cart.py::Cart.add::method"]["status"]
        == "stale"
    )


def test_status_reports_a_stale_page_and_changes_nothing(work_item, capsys):
    """
    Feature: a code walkthrough for every pull request of a work item
      Requirement: R6.3, R6.7, R6.8
      Scenario: Status reports a stale page and changes nothing
        Given a current walkthrough that is committed
        Then `the-loop walkthrough status issue-1` exits 0
        When a code file changes after the page was built
        Then status exits 1, says the code changed and names the rebuild command
        And status wrote no file
    """
    _run(capsys, "build", "issue-1")
    _explain_everything(work_item)
    _run(capsys, "build", "issue-1")
    commit(work_item, {}, "the page")  # committing the page must not make it stale
    code, out, _ = _run(capsys, "status", "issue-1")
    assert (code, out.strip()) == (0, "pr-7: current")
    commit(work_item, {"shop/cart.py": HEAD["shop/cart.py"] + "\n\nX = 1\n"}, "later")
    code, out, _ = _run(capsys, "status", "issue-1")
    assert code == 1
    assert "the code changed after the page was built" in out
    assert "the-loop walkthrough build issue-1 --pr 7" in out
    assert git(work_item, "status", "--porcelain") == ""


def test_a_pull_request_with_no_code_change_gets_no_tab_and_passes(
    tmp_path, monkeypatch, capsys
):
    """
    Feature: a code walkthrough for every pull request of a work item
      Requirement: R5.4 as replaced by design § Changes since the requirements
      Scenario: A pull request with no code change gets no tab and passes
        Given a pull request that changes only its spec folder and a markdown file
        When the walkthrough is built and its status is read
        Then the page has no tab, the evidence says "no code changed"
        And both commands exit 0
    """
    repo, _, _ = make_repo(
        tmp_path, BASE, {"README.md": "words\n", f"{SPEC}/design.md": "# d\n"}
    )
    _state(repo, (7, "open"))
    commit(repo, {}, "state")
    monkeypatch.chdir(repo)
    code, out, _ = _run(capsys, "build", "issue-1")
    assert code == 0 and "changes no code" in out
    assert _data(repo)["tabs"] == []
    assert (
        "no code changed"
        in (repo / SPEC / "evidence" / "code-walkthrough.md").read_text()
    )
    code, out, _ = _run(capsys, "status", "issue-1")
    assert (code, out.strip()) == (0, "pr-7: no code changed")


def test_two_pull_requests_give_two_tabs_and_an_overview(work_item, capsys):
    """
    Feature: a code walkthrough for every pull request of a work item
      Requirement: R5.1, R5.2, R5.3, R5.5
      Scenario: Two pull requests give two tabs and an overview with the calls between them
        Given a work item with two pull requests on record
        When each is built from its own range
        Then the page has one tab per pull request, each with its state
        And the overview lists the call from the second into the first
    """
    first = git(work_item, "rev-parse", "HEAD")
    _run(capsys, "build", "issue-1", "--pr", "7")
    _state(work_item, (7, "merged"), (9, "open"))
    second = commit(
        work_item,
        {
            "shop/pay.py": "from shop.cart import Cart\n\n\ndef pay(n):\n    return Cart().add(n)\n"
        },
        "second",
    )
    code, _, err = _run(
        capsys, "build", "issue-1", "--pr", "9", "--range", f"{first}..{second}"
    )
    assert code == 1, err
    data = _data(work_item)
    assert [(t["label"], t["state"]) for t in data["tabs"]] == [
        ("PR #7", "merged"),
        ("PR #9", "open"),
    ]
    assert {"from": "PR #9 pay", "to": "PR #7 Cart"} in data["cross"]


def test_several_pull_requests_need_a_number(work_item, capsys):
    _state(work_item, (7, "open"), (9, "open"))
    code, _, err = _run(capsys, "build", "issue-1")
    assert code == 2 and "pass --pr" in err


def test_the_standalone_command_builds_a_page_with_no_work_item(
    tmp_path, monkeypatch, capsys
):
    """
    Feature: a code walkthrough for every pull request of a work item
      Requirement: R9.1, R9.2, R9.5
      Scenario: The standalone command builds a page with no work item
        Given a repository with no spec folder and no graph state
        When `the-loop walkthrough build --range main..HEAD --out <dir>` runs
        Then the page and the model are written to that folder only
        And nothing in the repository changes
    """
    repo, _, _ = make_repo(
        tmp_path,
        {"a.py": "def f():\n    return 1\n"},
        {"a.py": "def f():\n    return 2\n"},
    )
    monkeypatch.chdir(repo)
    out_dir = tmp_path / "standalone"
    code, out, _ = _run(capsys, "build", "--range", "main..HEAD", "--out", str(out_dir))
    assert code == 1 and "a.py::f::function" in out
    assert sorted(p.name for p in out_dir.iterdir()) == [
        "main..HEAD.model.json",
        "walkthrough.html",
    ]
    assert git(repo, "status", "--porcelain") == ""
    code, _, err = _run(capsys, "build", "--range", "main..HEAD")
    assert code == 2 and "--out" in err


def test_a_refused_build_names_the_reason_and_writes_no_page(work_item, capsys):
    """
    Feature: a code walkthrough for every pull request of a work item
      Requirement: R1.10, R2.4; abuse cases 3 and 4
      Scenario: A note for something outside the change refuses the build
        Given notes that explain a declaration the change does not contain
        When the walkthrough is built
        Then the build exits 2 and names that entry
        And the page on disk is unchanged
    """
    _run(capsys, "build", "issue-1")
    page = work_item / SPEC / "walkthrough" / "walkthrough.html"
    before = page.read_bytes()
    notes = notes_mod.empty_notes()
    notes["explanations"] = {
        "shop/cart.py::rm_rf::function": {"hash": "x", "text": "y"}
    }
    (page.parent / "pr-7.notes.json").write_text(json.dumps(notes), encoding="utf-8")
    code, _, err = _run(capsys, "build", "issue-1")
    assert code == 2 and "shop/cart.py::rm_rf::function" in err
    assert page.read_bytes() == before


def test_the_prompt_lists_what_is_needed_with_its_hash(work_item, capsys):
    code, out, _ = _run(capsys, "build", "issue-1", "--prompt")
    assert code == 1
    model = read_model(work_item / SPEC / "walkthrough" / "pr-7.model.json")
    for item_id, item_hash in notes_mod.required(model):
        assert f"id: {item_id}\nhash: {item_hash}" in out


def test_an_unknown_work_item_is_refused(work_item, capsys):
    code, _, err = _run(capsys, "status", "issue-404")
    assert code == 2 and "no spec folder" in err
