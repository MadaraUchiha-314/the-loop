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


def test_a_pull_request_loop_follows_a_work_item_frozen_before_the_phase(tmp_path):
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


def test_a_work_item_frozen_before_the_phase_skips_it_as_not_offered(tmp_path):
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
