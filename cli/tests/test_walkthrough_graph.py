"""The `code-walkthrough` node in both loops (T6, T10; R6.1, R6.2, R8.1, R8.2)."""

import json

from the_loop.graph.model import PDLC_PR_LOOP, load_graph
from the_loop.graph.runtime import OUTER_LOOP, Runtime
from the_loop.graph.state import WorkItemState

ITEM = "issue-1"
GATE = "walkthrough-current"


def _hooks(node, boundary="exit"):
    return [h if isinstance(h, str) else h["hook"] for h in getattr(node, boundary)]


def test_the_work_item_loop_walks_it_between_the_docs_and_the_briefing():
    graph = load_graph()
    order = [n.id for n in graph.ordered()]
    at = order.index("code-walkthrough")
    assert order[at - 1] == "capability-docs" and order[at + 1] == "reviewer-briefing"
    node = graph.node("code-walkthrough")
    assert node.actor == "agent" and node.skippable and not node.required
    assert node.command == "code-walkthrough"
    assert _hooks(node) == [GATE]


def test_the_pull_request_loop_walks_it_between_security_and_the_briefing():
    graph = load_graph(name=PDLC_PR_LOOP)
    order = [n.id for n in graph.ordered()]
    at = order.index("code-walkthrough")
    assert order[at - 1] == "security-review" and order[at + 1] == "reviewer-briefing"
    assert _hooks(graph.node("code-walkthrough")) == [GATE]


def test_the_briefing_and_the_approval_gate_carry_the_same_hook():
    for name, approval in ((None, "human-approval"), (PDLC_PR_LOOP, "pr-approval")):
        graph = load_graph(name=name) if name else load_graph()
        assert GATE in _hooks(graph.node("reviewer-briefing"))
        # After the classifier, so a request for changes is never held.
        assert _hooks(graph.node(approval)) == ["classify-feedback", GATE]


def test_it_is_a_row_of_the_review_chain_skip_set():
    assert "code-walkthrough" in load_graph().skip_sets["review-chain"]


def _inner(tmp_path, outer):
    spec = tmp_path / "docs" / "specs" / ITEM
    spec.mkdir(parents=True)
    (spec / "work-item-state.json").write_text(json.dumps(outer), encoding="utf-8")
    runtime = Runtime(
        tmp_path,
        graph=load_graph(name=PDLC_PR_LOOP),
        spec_root="docs/specs",
        state_subpath="pr-loops/pr-7",
    )
    return runtime.declared_skips(WorkItemState(work_item=ITEM))


def test_a_pull_request_loop_follows_a_work_item_that_unticked_it(tmp_path):
    skips = _inner(
        tmp_path,
        {"workItem": ITEM, "skips": {"code-walkthrough": {"via": "phase-selection"}}},
    )
    assert skips["code-walkthrough"] == {"via": OUTER_LOOP}
    assert "pr-spec" not in skips


def test_legacy_a_pull_request_loop_follows_a_work_item_frozen_before_the_phase(
    tmp_path,
):
    frozen = {
        "graph": {"nodes": [{"id": "implementation"}, {"id": "reviewer-briefing"}]}
    }
    skips = _inner(
        tmp_path, {"workItem": ITEM, "decisions": {"phase-selection": frozen}}
    )
    assert skips["code-walkthrough"] == {"via": OUTER_LOOP}
    assert "pr-spec" not in skips  # the inner loop's own node is never inferred


def test_a_pull_request_loop_walks_it_when_the_work_item_does(tmp_path):
    frozen = {
        "graph": {"nodes": [{"id": "code-walkthrough"}, {"id": "reviewer-briefing"}]}
    }
    assert (
        _inner(tmp_path, {"workItem": ITEM, "decisions": {"phase-selection": frozen}})
        == {}
    )
    assert _inner(tmp_path / "b", {"workItem": ITEM}) == {}


def test_legacy_a_work_item_frozen_before_the_phase_skips_it_as_not_offered(tmp_path):
    """R8.2 / T10: a pre-change work item walks as before."""
    spec = tmp_path / "docs" / "specs" / ITEM
    spec.mkdir(parents=True)
    runtime = Runtime(tmp_path, graph=load_graph(), spec_root="docs/specs")
    frozen = [
        {"id": n.id} for n in load_graph().ordered() if n.id != "code-walkthrough"
    ]
    state = WorkItemState(
        work_item=ITEM, decisions={"phase-selection": {"graph": {"nodes": frozen}}}
    )
    assert runtime.declared_skips(state)["code-walkthrough"] == {"via": "not-offered"}


# -- the pull-request loop, walked (T4) ------------------------------------------


def _texts(report):
    """Every message of a completion report, whatever shape it nests them in."""
    import json

    found = []

    def walk(value):
        if isinstance(value, dict):
            if isinstance(value.get("text"), str):
                found.append(value["text"])
            for inner in value.values():
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)
        elif isinstance(value, str):
            found.append(value)

    walk(json.loads(json.dumps(report, default=str)))
    return found


def test_the_pull_request_loop_holds_at_the_node_until_the_page_is_committed(tmp_path):
    """
    Feature: a code walkthrough that describes the pull request's current code
    Requirement: docs/specs/issue-568/requirements.md#R6.1, #R6.6
    Scenario: A pull request's own loop walks code-walkthrough
        Given the inner loop of pull request 7 standing at code-walkthrough
        When the page is missing
        Then completing the node is blocked
        When the page is built and committed
        Then the loop moves to reviewer-briefing
    """
    import json

    from the_loop.cli import main
    from the_loop.graph.bootstrap import build_runtime
    from the_loop.graph.hooks.loops import inner_loop_state_dir
    from the_loop.walkthrough import notes as notes_mod
    from walkthrough_support import commit, make_repo, read_model

    spec_rel = "docs/specs/issue-1"
    repo, _, _ = make_repo(
        tmp_path,
        {"app.py": "def f():\n    return 1\n", f"{spec_rel}/requirements.md": "# r\n"},
        {"app.py": "def f():\n    return 2\n"},
    )
    spec = repo / spec_rel
    row = {"ref": "github:octo/repo#7", "number": 7, "repository": "octo/repo"}
    frozen = {"graph": {"nodes": [{"id": "code-walkthrough"}]}}
    (spec / "work-item-state.json").write_text(
        json.dumps(
            {
                "workItem": "issue-1",
                "pullRequests": [{**row, "state": "open"}],
                "decisions": {"phase-selection": frozen},
            }
        ),
        encoding="utf-8",
    )
    inner = build_runtime(repo, pr_number=7, origin_repo="octo/repo")
    state_dir = inner_loop_state_dir(spec, 7)
    state_dir.mkdir(parents=True)
    state = WorkItemState(work_item="issue-1")
    state.current_node = "code-walkthrough"
    state.save(state_dir)
    commit(repo, {}, "state")

    def walkthrough_messages(report):
        return [m for m in _texts(report) if "walkthrough" in m]

    blocked = inner.complete("issue-1", "github:octo/repo#7")
    assert blocked["status"] == "block" and walkthrough_messages(blocked)

    def build():
        argv = ["walkthrough", "build", "issue-1", "--pr", "7", "--repo", str(repo)]
        argv += ["--base", "main"]
        main(argv)
        out = spec / "walkthrough"
        data = notes_mod.empty_notes()
        data["briefing"] = {"card": "What changed.", "effort": {"score": 2}}
        data["explanations"] = {
            i: {"hash": h, "text": "why"}
            for i, h in notes_mod.required(read_model(out / "pr-7.model.json"))
        }
        (out / "pr-7.notes.json").write_text(json.dumps(data), encoding="utf-8")
        assert main(argv) == 0
        commit(repo, {}, "page")

    build()
    passed = inner.complete("issue-1", "github:octo/repo#7")
    assert passed["status"] == "pass", _texts(passed)
    assert WorkItemState.load(state_dir, "issue-1").current_node == "reviewer-briefing"

    # A push while the loop stands at code-walkthrough's successor is the hook's
    # own test (test_walkthrough_hook, with a pull-request ref): reviewer-briefing
    # runs its pull-request-spec checks first, and a chain stops at the first
    # check that does not pass.
