"""`walkthrough-current`: the gate over the committed page (T1, T8 fail-closed; R6.1-R6.3, R6.6)."""

import json

import pytest

from the_loop.cli import main
from the_loop.graph.contract import HookContext, WorkItem
from the_loop.graph.hooks.walkthrough import walkthrough_current
from the_loop.walkthrough import notes as notes_mod
from walkthrough_support import commit, git, make_repo, read_model

SPEC = "docs/specs/issue-1"
BASE = {"app.py": "def f():\n    return 1\n", f"{SPEC}/requirements.md": "# r\n"}
HEAD = {"app.py": "def f():\n    return 2\n"}
NODE = "code-walkthrough"


def _state(repo, *prs):
    (repo / SPEC).mkdir(parents=True, exist_ok=True)
    (repo / SPEC / "work-item-state.json").write_text(
        json.dumps(
            {
                "workItem": "issue-1",
                "pullRequests": [
                    {"number": n, "repository": "octo/repo", "state": "open"}
                    for n in prs
                ],
            }
        ),
        encoding="utf-8",
    )


def _build(repo, number=7, explain=True):
    """Build as the verb does, so the page is what the gate will render."""
    out = repo / SPEC / "walkthrough"
    key = f"pr-{number}"
    argv = ["walkthrough", "build", "issue-1", "--pr", str(number), "--repo", str(repo)]
    argv += ["--base", "main"]
    assert main(argv) == 1
    if explain:
        data = notes_mod.empty_notes()
        data["briefing"] = {"card": "What changed.", "effort": {"score": 2}}
        data["explanations"] = {
            i: {"hash": h, "text": "why"}
            for i, h in notes_mod.required(read_model(out / f"{key}.model.json"))
        }
        (out / f"{key}.notes.json").write_text(json.dumps(data), encoding="utf-8")
        assert main(argv) == 0


def _ctx(repo, node=NODE, visited=(NODE,), pr_ref=""):
    return HookContext(
        work_item=WorkItem(
            ref="github:octo/repo#1", id="issue-1", spec_dir=repo / SPEC
        ),
        node={"id": node},
        boundary="exit",
        repo=repo,
        config={"originRepo": "octo/repo", **({"prRef": pr_ref} if pr_ref else {})},
        visited=frozenset(visited),
    )


@pytest.fixture
def repo(tmp_path):
    repo, _, _ = make_repo(tmp_path, BASE, HEAD)
    _state(repo, 7)
    return repo


def _text(result):
    return " | ".join(m.text for m in result.messages)


# -- fail closed, first -------------------------------------------------------


def test_a_missing_page_blocks(repo):
    result = walkthrough_current(_ctx(repo))
    assert result.status == "block"
    assert "no walkthrough has been built" in _text(result)
    assert "the-loop walkthrough build issue-1 --pr 7" in _text(result)


def test_a_model_with_no_digest_blocks(repo):
    _build(repo)
    path = repo / SPEC / "walkthrough" / "pr-7.model.json"
    model = json.loads(path.read_text())
    del model["codeDigest"]
    path.write_text(json.dumps(model))
    commit(repo, {}, "page")
    result = walkthrough_current(_ctx(repo))
    assert result.status == "block" and "no code digest" in _text(result)


def test_an_unreadable_head_blocks(repo, tmp_path):
    _build(repo)
    commit(repo, {}, "page")
    ctx = _ctx(repo)
    object.__setattr__(ctx, "repo", tmp_path / "not-a-repository")
    (tmp_path / "not-a-repository").mkdir()
    result = walkthrough_current(ctx)
    assert result.status == "block"
    assert "cannot be read" in _text(result)


def test_a_work_item_with_no_pull_request_on_record_blocks(repo):
    _state(repo)
    result = walkthrough_current(_ctx(repo))
    assert result.status == "block" and "no pull request" in _text(result)


def test_a_checkout_without_the_code_the_page_describes_blocks(repo):
    """The gate must not pass because it was run where the change is not checked out."""
    _build(repo)
    commit(repo, {}, "page")
    git(repo, "branch", "kept")
    git(repo, "checkout", "-q", "main")
    git(repo, "checkout", "-q", "kept", "--", SPEC)
    result = walkthrough_current(_ctx(repo))
    assert result.status == "block"
    assert "describes code this checkout does not hold" in _text(result)


def test_a_missing_explanation_blocks_and_is_named(repo):
    _build(repo, explain=False)
    commit(repo, {}, "page")
    result = walkthrough_current(_ctx(repo))
    assert result.status == "block"
    assert "app.py::f::function" in _text(result)


def test_code_pushed_after_the_page_blocks(repo):
    _build(repo)
    commit(repo, {}, "page")
    assert walkthrough_current(_ctx(repo)).status == "pass"
    commit(repo, {"app.py": "def f():\n    return 3\n"}, "more code")
    result = walkthrough_current(_ctx(repo))
    assert result.status == "block"
    assert "the code changed after the page was built" in _text(result)


def test_a_page_that_is_built_but_not_committed_blocks(repo):
    _build(repo)
    result = walkthrough_current(_ctx(repo))
    assert result.status == "block" and "not committed" in _text(result)


def test_a_page_edited_by_hand_blocks(repo):
    _build(repo)
    page = repo / SPEC / "walkthrough" / "walkthrough.html"
    page.write_text(page.read_text().replace("</body>", "<p>extra</p></body>"))
    commit(repo, {}, "page")
    result = walkthrough_current(_ctx(repo))
    assert result.status == "block" and "does not match" in _text(result)


# -- passes -------------------------------------------------------------------


def test_a_current_committed_page_passes(repo):
    _build(repo)
    commit(repo, {}, "page")
    result = walkthrough_current(_ctx(repo))
    assert result.status == "pass" and result.data["checked"] == 1


def test_a_pull_request_with_no_code_change_passes(tmp_path):
    repo, _, _ = make_repo(
        tmp_path, BASE, {"README.md": "words\n", f"{SPEC}/design.md": "# d\n"}
    )
    _state(repo, 7)
    commit(repo, {}, "state")
    assert walkthrough_current(_ctx(repo)).status == "pass"


def test_later_gates_skip_when_the_walkthrough_node_was_never_entered(repo):
    """A declared skip, and a work item frozen before the phase existed (R8.2)."""
    for node in ("reviewer-briefing", "human-approval"):
        assert walkthrough_current(_ctx(repo, node=node, visited=())).status == "skip"


def test_later_gates_check_when_the_walkthrough_node_ran(repo):
    result = walkthrough_current(_ctx(repo, node="reviewer-briefing"))
    assert result.status == "block"


def test_the_node_itself_always_checks(repo):
    assert walkthrough_current(_ctx(repo, visited=())).status == "block"


def test_a_pull_request_loop_checks_only_its_own_pull_request(repo):
    _state(repo, 7, 9)
    _build(repo, number=7)
    commit(repo, {}, "page")
    one = walkthrough_current(_ctx(repo, pr_ref="github:octo/repo#7"))
    assert one.status == "pass" and one.data["checked"] == 1
    every = walkthrough_current(_ctx(repo))
    assert every.status == "block" and "pr-9" in _text(every)


def test_a_request_for_changes_is_not_held_by_a_stale_page(repo):
    """At the approval gate the hook runs after `classify-feedback`."""
    from the_loop.graph.contract import HookResult

    ctx = _ctx(repo, node="human-approval")
    ctx.results = [HookResult.ok("classify-feedback", outcome="changes-requested")]
    assert walkthrough_current(ctx).status == "skip"
    ctx.results = [HookResult.ok("classify-feedback", outcome="approved")]
    assert walkthrough_current(ctx).status == "block"
