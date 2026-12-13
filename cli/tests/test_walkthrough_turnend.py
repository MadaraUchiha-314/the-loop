"""The walkthrough check a turn ends on (issue-568 T10; R6.4, R6.5).

`the-loop sessions stop-check` runs it in the session's checkout before the
service is asked. First what it must not cost, then what it refuses, then the
verb around it.
"""

import io
import json

import pytest

from the_loop.cli import main
from the_loop.walkthrough import notes as notes_mod
from the_loop.walkthrough import turnend
from walkthrough_support import commit, make_repo, read_model

SPEC = "docs/specs/issue-1"
REF = "github:octo/repo#1"
BASE = {"app.py": "def f():\n    return 1\n", f"{SPEC}/requirements.md": "# r\n"}
HEAD = {"app.py": "def f():\n    return 2\n"}


@pytest.fixture
def repo(tmp_path):
    repo, _, _ = make_repo(tmp_path, BASE, HEAD)
    (repo / SPEC / "work-item-state.json").write_text(
        json.dumps(
            {
                "workItem": "issue-1",
                "pullRequests": [
                    {"number": 7, "repository": "octo/repo", "state": "open"}
                ],
            }
        ),
        encoding="utf-8",
    )
    commit(repo, {}, "state")
    return repo


def _explain(repo):
    out = repo / SPEC / "walkthrough"
    data = notes_mod.empty_notes()
    data["briefing"] = {"card": "What changed.", "effort": {"score": 2}}
    data["explanations"] = {
        i: {"hash": h, "text": "why"}
        for i, h in notes_mod.required(read_model(out / "pr-7.model.json"))
    }
    (out / "pr-7.notes.json").write_text(json.dumps(data), encoding="utf-8")


def _build(repo):
    argv = ["walkthrough", "build", "issue-1", "--pr", "7", "--repo", str(repo)]
    argv += ["--base", "main"]
    assert main(argv) == 1
    _explain(repo)
    assert main(argv) == 0
    commit(repo, {}, "page")


# -- what it must not cost ------------------------------------------------------


def test_a_work_item_without_a_walkthrough_is_not_checked(repo, monkeypatch):
    monkeypatch.setattr(
        turnend.verbs, "status_all", lambda *a, **k: pytest.fail("status was read")
    )
    assert turnend.check(repo, REF) is None


def test_a_folder_that_is_not_a_checkout_is_not_checked(tmp_path):
    assert turnend.check(tmp_path, REF) is None


def test_a_current_page_allows_and_is_not_rebuilt(repo, monkeypatch):
    _build(repo)
    monkeypatch.setattr(
        turnend.verbs, "build_one", lambda *a, **k: pytest.fail("page was rebuilt")
    )
    assert turnend.check(repo, REF) is None


# -- what it refuses -------------------------------------------------------------


def test_new_code_rebuilds_the_page_and_names_the_explanations_owed(repo):
    """
    Feature: a code walkthrough that describes the pull request's current code
    Requirement: docs/specs/issue-568/requirements.md#R6.4, #R6.5
    Scenario: A turn cannot end while the page is stale
        Given a committed, current walkthrough
        When code is committed and the turn is about to end
        Then the page is rebuilt in the checkout
        And the turn is refused with the explanations to write
    """
    _build(repo)
    commit(repo, {"app.py": "def f():\n    return 3\n"}, "more")
    answer = turnend.check(repo, REF)
    assert answer is not None
    assert (answer["verdict"], answer["reason"]) == ("refuse", "walkthrough-stale")
    assert answer["workItem"] == REF
    # Rebuilt in the checkout: the model now describes the new code.
    model = read_model(repo / SPEC / "walkthrough" / "pr-7.model.json")
    assert "return 3" in json.dumps(model)
    assert "app.py::f::function" in answer["text"]
    assert answer["command"] == "the-loop walkthrough build issue-1 --pr 7 --prompt"
    assert answer["command"] in answer["text"]
    assert "commit and push" in answer["text"]
    assert f"the-loop ask --work-item {REF}" in answer["text"]


def test_a_rebuilt_page_that_is_not_committed_refuses(repo):
    _build(repo)
    commit(repo, {"app.py": "def f():\n    return 3\n"}, "more")
    assert turnend.check(repo, REF) is not None
    _explain(repo)
    answer = turnend.check(repo, REF)
    assert answer is not None and "not committed" in answer["text"]
    commit(repo, {}, "page again")
    assert turnend.check(repo, REF) is None


def test_a_rebuild_that_cannot_run_refuses_and_says_why(repo, monkeypatch):
    _build(repo)
    commit(repo, {"app.py": "def f():\n    return 3\n"}, "more")

    def broken(*args, **kwargs):
        raise OSError("disk is full")

    monkeypatch.setattr(turnend.verbs, "build_one", broken)
    answer = turnend.check(repo, REF)
    assert answer is not None and answer["verdict"] == "refuse"
    assert "disk is full" in answer["text"]


def test_an_unexpected_failure_refuses_and_never_raises(repo, monkeypatch):
    _build(repo)

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(turnend.verbs, "status_all", broken)
    answer = turnend.check(repo, REF)
    assert answer is not None and "boom" in answer["text"]


def test_the_refusal_text_is_pinned(repo):
    _build(repo)
    commit(repo, {"app.py": "def f():\n    return 3\n"}, "more")
    answer = turnend.check(repo, REF)
    assert answer is not None and answer["text"] == (
        "the-loop: do not end this turn. The code walkthrough does not describe"
        " the current code:\n"
        "  · pr-7: 1 explanation(s) stale: app.py::f::function\n"
        "The page is rebuilt. Run `the-loop walkthrough build issue-1 --pr 7"
        " --prompt`, write the explanations it lists into the notes file, run the"
        " build again, then commit and push the `walkthrough/` folder.\n"
        "Do one of these now:\n"
        "  1. Continue the work in this turn.\n"
        f'  2. Ask a person: `the-loop ask --work-item {REF} --question "<question>"`'
        ", then end the turn.\n"
        "  3. If you wait on something that is not a person (CI, another session),"
        f' declare it: `the-loop wait --work-item {REF} --for "<what>" --until 30m`,'
        " then end the turn. The wait covers this one stop.\n"
        "A harness that reports no background work to the-loop needs option 3 to"
        " wait on background work too."
    )


# -- the verb ---------------------------------------------------------------------


def _verb(monkeypatch, capsys, repo, *flags):
    monkeypatch.chdir(repo)
    monkeypatch.delenv("THE_LOOP_WORK_ITEM", raising=False)
    monkeypatch.delenv("THE_LOOP_INSTANCE", raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    asked = []

    def routed(remote, local):
        asked.append(True)
        return {"workItem": REF, "verdict": "allow", "reason": "exit-met"}

    monkeypatch.setattr("the_loop.commands.sessions_cmd.harness_routed", routed)
    capsys.readouterr()  # what building the fixture printed
    code = main(["sessions", "stop-check", "--work-item", REF, *flags])
    return code, capsys.readouterr().out, asked


def test_the_verb_refuses_before_the_service_is_asked(repo, monkeypatch, capsys):
    _build(repo)
    commit(repo, {"app.py": "def f():\n    return 3\n"}, "more")
    code, out, asked = _verb(monkeypatch, capsys, repo)
    answer = json.loads(out)
    assert code == 0 and answer["verdict"] == "refuse"
    assert answer["reason"] == "walkthrough-stale" and asked == []


def test_the_verb_asks_the_service_when_the_page_is_current(repo, monkeypatch, capsys):
    _build(repo)
    code, out, asked = _verb(monkeypatch, capsys, repo)
    assert code == 0 and json.loads(out)["verdict"] == "allow" and asked == [True]


def test_a_give_up_report_is_not_held_by_the_walkthrough(repo, monkeypatch, capsys):
    _build(repo)
    commit(repo, {"app.py": "def f():\n    return 3\n"}, "more")
    code, out, asked = _verb(monkeypatch, capsys, repo, "--gave-up")
    assert code == 0 and json.loads(out)["verdict"] == "allow" and asked == [True]
