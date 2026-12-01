"""The quiz gates (issue-488, quiz-only since issue-557) — unit level.

The two gate hooks (`post-quiz-attestation`, `quiz-attested`), the GitHub edit
history they read (`comment_edits`), the `quiz` checklist row, the runtime's
`not-offered` skip, the doorbell's three ends (the poller, the webhook router
and the dispatcher), and the three hooks of the quiz-writing nodes
(`quiz-published`, `quiz-postdates-spec`, `quiz-micro-bypass`).
"""

from __future__ import annotations

import re
import subprocess

from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from ghfakes import FakeGitHubClient, not_found

from the_loop.authz import mark_self_authored
from the_loop.ghapi import GhComment, GhCommentEdits, GitHubClient
from the_loop.graph.contract import HookContext, WorkItem
from the_loop.graph.hooks import quiz, selection
from the_loop.graph.integrations.base import OperationUnsupported
from the_loop.graph.integrations.github import GitHubProvider
from the_loop.graph.model import load_graph
from the_loop.graph.runtime import NOT_OFFERED, Runtime
from the_loop.graph.state import WorkItemState
from the_loop.quizmarks import (
    ATTESTATIONS,
    LEGACY_ATTESTATIONS,
    LEGACY_NO_QUIZ,
    NO_QUIZ,
    attestation_ticked,
    quiz_marker,
)
from the_loop.sessions import WorkItemRef
from the_loop.webhook.router import QUIZ_ATTESTATION_EVENT, quiz_attestation_event

REF = "github:o/r#7"
OWNER = "owner"
SPEC_LINE = ATTESTATIONS["spec-quiz"]
CODE_LINE = ATTESTATIONS["code-quiz"]
RECORD = """# Spec quiz: x

## Spec quiz

| Field | Value |
|---|---|
| Depth | standard |
| Questions | 3 |
| Location | {location} |
| Artifact | {artifact} |
"""
#: A record as the `spec-explainer` node wrote it before issue-557: the page's
#: own URL is its `Location`, and there is no `Artifact` row.
LEGACY_RECORD = """# Spec explainer: x

## Spec explainer

| Field | Value |
|---|---|
| Depth | standard |
| Location | {location} |
| Published as | own artifact |
| Questions | 3 |
"""
ARTIFACT = "https://claude.ai/code/artifact/abc"
PAGE = "https://github.com/o/r/blob/main/docs/specs/issue-7/quiz/spec-quiz.html"
CODE_PAGE = "https://github.com/o/r/blob/main/docs/specs/issue-7/quiz/code-quiz.html"
SPEC_RECORD = "evidence/spec-quiz.md|evidence/spec-explainer.md"
DIGEST = ["requirements.md|bugfix.md", "design.md", "testing-plan.md"]


# -- fixtures ------------------------------------------------------------------


@pytest.fixture()
def spec_dir(tmp_path: Path) -> Path:
    path = tmp_path / "docs" / "specs" / "issue-7"
    (path / "evidence").mkdir(parents=True)
    (path / "requirements.md").write_text("# R\n", encoding="utf-8")
    (path / "design.md").write_text("# D\n", encoding="utf-8")
    (path / "testing-plan.md").write_text("# T\n", encoding="utf-8")
    _record(path, PAGE, artifact=ARTIFACT)
    return path


@pytest.fixture()
def github(_hermetic_graph_integration) -> FakeGitHubClient:
    """The autouse provider's in-memory client — seeded per test."""
    return _hermetic_graph_integration.client


def _record(
    spec_dir: Path,
    location: str,
    name: str = "spec-quiz.md",
    artifact: str = "none",
    depth: str = "standard",
    part_one: str = "",
) -> None:
    text = RECORD.format(location=location, artifact=artifact)
    text = text.replace("| Depth | standard |", f"| Depth | {depth} |")
    if part_one:
        text = text.replace("| Location |", f"| Part 1 | {part_one} |\n| Location |")
    (spec_dir / "evidence" / name).write_text(text, encoding="utf-8")


def _ctx(
    spec_dir: Path,
    node: str = "spec-quiz",
    boundary: str = "exit",
    params: Optional[Dict[str, Any]] = None,
    event: Optional[Dict[str, Any]] = None,
    authorized: Optional[List[str]] = None,
) -> HookContext:
    if params is None:
        params = (
            {"digest": DIGEST}
            if boundary == "exit" and node == "spec-quiz"
            else {
                "node": node,
                "record": SPEC_RECORD,
                "on": "ticket",
                "digest": DIGEST,
            }
        )
    return HookContext(
        work_item=WorkItem(ref=REF, id="issue-7", spec_dir=spec_dir),
        node={"id": node},
        boundary=boundary,
        repo=spec_dir.parents[2],
        event=event,
        config={"authorizedUsers": authorized if authorized is not None else [OWNER]},
        params=params,
    )


def _posted_body(spec_dir: Path, github: FakeGitHubClient, node="spec-quiz") -> str:
    result = quiz.post_quiz_attestation(_ctx(spec_dir, node=node, boundary="entry"))
    assert result.status == "pass", result.messages
    return github.posted[-1][3]


def _seed(
    github: FakeGitHubClient,
    body: str,
    *,
    ticked: bool,
    editors: List[str],
    cid: str = "IC_1",
    line: str = SPEC_LINE,
) -> None:
    """Put the-loop's comment on the thread, ticked or not, with an edit history."""
    if ticked:
        body = body.replace(f"- [ ] {line}", f"- [x] {line}")
    github.comments[("o", "r", 7)] = [
        # the-loop posts under the operator's own login (decision-023)
        GhComment(id=cid, body=body, author=OWNER, created_at="t0", url="u")
    ]
    github.edits[cid] = GhCommentEdits(
        body=body,
        url="https://github.com/o/r/issues/7#issuecomment-1",
        author=OWNER,
        edits=tuple((who, f"2026-10-15T00:00:0{i}Z") for i, who in enumerate(editors)),
    )


# -- the vocabulary --------------------------------------------------------------


def test_only_a_ticked_attestation_line_counts():
    assert attestation_ticked(f"- [x] {SPEC_LINE}")
    assert attestation_ticked(f"* [X] {SPEC_LINE}", "spec-quiz")
    assert not attestation_ticked(f"- [ ] {SPEC_LINE}")
    assert not attestation_ticked(f"- [x] {SPEC_LINE}", "code-quiz")
    assert not attestation_ticked("- [x] I have read something else.")
    assert not attestation_ticked(f"> - [x] {SPEC_LINE}")  # a quote is not the box


def test_the_digest_is_stable_and_moves_with_one_byte(spec_dir):
    first = quiz.spec_digest(spec_dir, DIGEST)
    assert first == quiz.spec_digest(spec_dir, DIGEST) and len(first) == 12
    (spec_dir / "design.md").write_text("# D!\n", encoding="utf-8")
    assert quiz.spec_digest(spec_dir, DIGEST) != first
    assert quiz.spec_digest(spec_dir / "nowhere", DIGEST) == "-"


# -- A3: who edited a comment -------------------------------------------------------


class _GraphQL(GitHubClient):
    def __init__(self, answer):
        self.answer = answer

    def graphql(self, query, variables, host=""):
        return self.answer


def test_comment_edits_sorts_newest_first_and_keeps_unknown_editors_empty():
    client = _GraphQL(
        {
            "node": {
                "body": "b",
                "url": "u",
                "author": {"login": "the-loop"},
                "userContentEdits": {
                    "nodes": [
                        {"editedAt": "2026-10-15T00:00:01Z", "editor": {"login": "a"}},
                        {"editedAt": "2026-10-15T00:00:03Z", "editor": None},
                        {"editedAt": "2026-10-15T00:00:02Z", "editor": {"login": "b"}},
                    ]
                },
            }
        }
    )
    found = client.comment_edits("IC_1")
    assert [who for who, _ in found.edits] == ["", "b", "a"]
    assert found.author == "the-loop"


def test_comment_edits_refuses_a_missing_node():
    from the_loop.ghapi import GitHubApiError

    with pytest.raises(GitHubApiError):
        _GraphQL({"node": None}).comment_edits("IC_1")
    with pytest.raises(GitHubApiError):
        _GraphQL({}).comment_edits("")


def test_the_provider_maps_comment_edits():
    client = FakeGitHubClient()
    client.edits["IC_1"] = GhCommentEdits("b", "u", "the-loop", (("owner", "t"),))
    out = GitHubProvider(client=client).call("comment-edits", ref=REF, id="IC_1")
    assert out["edits"] == [{"editor": "owner", "editedAt": "t"}]


def test_on_jira_the_comment_asks_for_the_typed_line():
    """Jira cannot attribute a tick, so its comment never offers one."""
    body = quiz._quiz_body(
        "spec-quiz", "https://claude.ai/artifact/a", [], 1, "-", "jira:x/A-1"
    )
    assert "Reply with this line" in body and "- [ ]" not in body
    assert not attestation_ticked(body, "spec-quiz")


def test_an_unsupported_edit_history_is_refused_not_retried(spec_dir, monkeypatch):
    class _NoEdits:
        def call(self, op, **params):
            raise OperationUnsupported("jira does not report who edited a comment")

    monkeypatch.setattr(quiz, "_resolve", lambda ctx: _NoEdits())
    verdict = quiz._attributed(
        _ctx(spec_dir), REF, {"id": "1"}, "spec-quiz", "1", [OWNER]
    )
    assert verdict == {"refused": "unsupported"}


@pytest.mark.parametrize("rest_version", ["3", "2"])
def test_the_quiz_marker_survives_the_trip_through_jira(rest_version):
    """Jira keeps only colon-named markers; the quiz's must be one of them."""
    from the_loop.jiraformat import from_jira, to_jira

    body = quiz._quiz_body(
        "spec-quiz", "https://claude.ai/artifact/a", [], 2, "-", "jira:x/A-1"
    )
    read_back = from_jira(to_jira(body, rest_version))
    assert quiz_marker(read_back) == {"node": "spec-quiz", "round": "2", "digest": "-"}


def test_on_jira_the_service_accounts_comment_is_ours(spec_dir):
    """`isSelf` (the service account wrote it) stands in for the authorized login."""
    body = quiz._quiz_body(
        "spec-quiz", "https://claude.ai/artifact/a", [], 1, "-", "jira:x/A-1"
    )
    mine = {"id": "1", "body": body, "author": {"login": "jira:svc"}, "isSelf": True}
    other = {"id": "2", "body": body, "author": {"login": "jira:svc"}}
    assert [c["id"] for c, _ in quiz._ours([mine, other], "spec-quiz", [OWNER])] == [
        "1"
    ]


def test_jira_does_not_claim_to_know_who_edited():
    from the_loop.graph.integrations.base import OperationUnsupported
    from the_loop.graph.integrations.jira import JiraProvider
    from jirafakes import FakeJiraClient

    with pytest.raises(OperationUnsupported):
        JiraProvider(client=FakeJiraClient()).call(
            "comment-edits", ref="jira:x/A-1", id="1"
        )


# -- A4: post-quiz-attestation --------------------------------------------------------


def test_the_quiz_comment_links_the_page_and_carries_one_unticked_box(spec_dir, github):
    body = _posted_body(spec_dir, github)
    assert ARTIFACT in body
    assert f"- [ ] {SPEC_LINE}" in body and body.count("- [ ]") == 1
    marker = quiz_marker(body)
    assert marker == {
        "node": "spec-quiz",
        "round": "1",
        "digest": quiz.spec_digest(spec_dir, DIGEST),
    }
    assert "no reply needed" in body


def test_posting_is_idempotent_per_round_and_digest(spec_dir, github):
    body = _posted_body(spec_dir, github)
    _seed(github, body, ticked=False, editors=[])
    quiz.post_quiz_attestation(_ctx(spec_dir, boundary="entry"))
    assert len(github.posted) == 1
    (spec_dir / "design.md").write_text("# D changed\n", encoding="utf-8")
    quiz.post_quiz_attestation(_ctx(spec_dir, boundary="entry"))
    assert len(github.posted) == 2  # a new digest is a new quiz


def test_a_record_with_no_location_blocks_the_gate(spec_dir, github):
    _record(spec_dir, "<the Claude artifact URL, or …>")  # the template, unfilled
    result = quiz.post_quiz_attestation(_ctx(spec_dir, boundary="entry"))
    assert result.status == "block" and not github.posted
    (spec_dir / "evidence" / "spec-quiz.md").unlink()
    assert (
        quiz.post_quiz_attestation(_ctx(spec_dir, boundary="entry")).status == "block"
    )


def test_a_committed_page_gets_view_commands_built_only_from_safe_parts(
    spec_dir, github
):
    _record(
        spec_dir,
        "https://github.com/o/r/blob/feat/x/docs/specs/issue-7/quiz/spec-quiz.html",
    )
    body = _posted_body(spec_dir, github)
    assert (
        "gh api -H 'Accept: application/vnd.github.raw' "
        "'repos/o/r/contents/docs/specs/issue-7/quiz/spec-quiz.html?ref=feat/x'"
    ) in body
    assert "https://raw.githubusercontent.com/o/r/feat/x/docs/specs/" in body
    assert "python3 -m webbrowser" in body


def test_a_hostile_location_gets_no_shell_command(spec_dir, github):
    hostile = "https://github.com/o/r/blob/x/a$(rm -rf ~).html"
    _record(spec_dir, hostile, artifact=ARTIFACT)
    body = _posted_body(spec_dir, github)
    assert "gh api" not in body and "curl" not in body
    assert "rm -rf" not in body and f"**Open it:** {ARTIFACT}" in body
    # ...and with nothing else to open, the gate has no quiz to point at.
    _record(spec_dir, hostile)
    blocked = quiz.post_quiz_attestation(_ctx(spec_dir, boundary="entry"))
    assert blocked.status == "block" and len(github.posted) == 1


def test_the_code_quiz_goes_to_every_open_pull_request(spec_dir, github):
    state = WorkItemState.load(spec_dir, "issue-7")
    from the_loop.graph.state import PullRequest

    state.pull_requests = [
        PullRequest(ref="github:o/r#20", repository="o/r", number=20),
        PullRequest(ref="github:o/r#21", repository="o/r", number=21),
    ]
    state.save(spec_dir)
    _record(spec_dir, CODE_PAGE, "code-quiz.md", artifact=ARTIFACT)
    ctx = _ctx(
        spec_dir,
        node="code-quiz",
        boundary="entry",
        params={
            "node": "code-quiz",
            "record": "evidence/code-quiz.md|evidence/explainer.md",
            "on": "pull-requests",
        },
    )
    quiz.post_quiz_attestation(ctx)
    assert sorted(p[2] for p in github.posted) == [20, 21]
    assert all(f"- [ ] {CODE_LINE}" in p[3] for p in github.posted)


def test_the_code_quiz_falls_back_to_the_ticket_with_no_pull_request(spec_dir, github):
    _record(spec_dir, CODE_PAGE, "code-quiz.md", artifact=ARTIFACT)
    ctx = _ctx(
        spec_dir,
        node="code-quiz",
        boundary="entry",
        params={
            "node": "code-quiz",
            "record": "evidence/code-quiz.md|evidence/explainer.md",
            "on": "pull-requests",
        },
    )
    quiz.post_quiz_attestation(ctx)
    assert [p[2] for p in github.posted] == [7]


# -- A4: quiz-attested ----------------------------------------------------------------


def test_a_tick_by_an_authorized_user_passes_and_names_them(spec_dir, github):
    _seed(github, _posted_body(spec_dir, github), ticked=True, editors=[OWNER])
    result = quiz.quiz_attested(_ctx(spec_dir, event={"comments": []}))
    assert result.status == "pass"
    assert result.data["decision"] == "spec-quiz"
    assert result.data["attestedBy"] == OWNER and result.data["via"] == "tick"


def test_an_unticked_box_keeps_the_gate_waiting(spec_dir, github):
    _seed(github, _posted_body(spec_dir, github), ticked=False, editors=[OWNER])
    assert quiz.quiz_attested(_ctx(spec_dir, event={"comments": []})).status == "wait"


def test_no_event_means_no_github_call(spec_dir, github):
    _seed(github, _posted_body(spec_dir, github), ticked=True, editors=[OWNER])
    calls = len(github.calls)
    assert quiz.quiz_attested(_ctx(spec_dir, event=None)).status == "wait"
    assert len(github.calls) == calls


def test_quiz_attested_refuses_unauthorized_editor(
    spec_dir, github, caplog, monkeypatch
):
    """Abuse case 1: someone not on the allow-list ticks the box — and it is recorded."""
    emitted: List[Any] = []
    monkeypatch.setattr(
        quiz.eventlog, "emit", lambda event, **fields: emitted.append((event, fields))
    )
    _seed(github, _posted_body(spec_dir, github), ticked=True, editors=["mallory"])
    result = quiz.quiz_attested(_ctx(spec_dir, event={"comments": []}))
    assert result.status == "wait"
    assert result.data["refused"] == ["mallory"]
    assert "mallory" in caplog.text
    refused = [f for e, f in emitted if e == "graph.quiz_refused"]
    assert refused and refused[0]["editor"] == "mallory"
    assert refused[0]["node"] == "spec-quiz"


def test_the_latest_editor_decides(spec_dir, github):
    """An unauthorized edit after an authorized tick keeps the gate shut."""
    _seed(
        github, _posted_body(spec_dir, github), ticked=True, editors=["mallory", OWNER]
    )
    assert quiz.quiz_attested(_ctx(spec_dir, event={"comments": []})).status == "wait"


def test_an_authorized_edit_after_an_unauthorized_tick_does_not_pass(spec_dir, github):
    """Critic C1: the operator fixing a typo must not adopt mallory's tick."""
    _seed(
        github,
        _posted_body(spec_dir, github),
        ticked=True,
        editors=[OWNER, "mallory", OWNER],
    )
    result = quiz.quiz_attested(_ctx(spec_dir, event={"comments": []}))
    assert result.status == "wait" and result.data["refused"] == ["mallory"]
    assert "reply with the ticked line" in str(result.messages)


@pytest.mark.parametrize("editors", [[], [""]])
def test_quiz_attested_fails_closed_without_editor(spec_dir, github, editors):
    """Abuse case 2: no history, or a deleted account — never `is_authorized(None)`."""
    _seed(github, _posted_body(spec_dir, github), ticked=True, editors=editors)
    assert quiz.quiz_attested(_ctx(spec_dir, event={"comments": []})).status == "wait"


def test_a_failed_query_waits_and_says_it_could_not_verify(spec_dir, github):
    from the_loop.quizmarks import UNVERIFIED

    _seed(github, _posted_body(spec_dir, github), ticked=True, editors=[OWNER])
    github.fail_on["comment_edits"] = not_found()
    result = quiz.quiz_attested(_ctx(spec_dir, event={"comments": []}))
    assert result.status == "wait" and UNVERIFIED in result.render()


def test_quiz_attested_ignores_forged_comment(spec_dir, github):
    """Abuse case 6: a look-alike comment without the-loop's own marker."""
    forged = (
        f"- [x] {SPEC_LINE}\n\n"
        f"<!-- the-loop:quiz:spec-quiz:r1:d{quiz.spec_digest(spec_dir, DIGEST)} -->"
    )
    _seed(github, forged, ticked=True, editors=[OWNER])
    assert quiz.quiz_attested(_ctx(spec_dir, event={"comments": []})).status == "wait"


def test_quiz_attested_ignores_unmarked_and_artifact_text(spec_dir, github):
    """Abuse case 4: "approved" / "quiz passed" anywhere is not the attestation."""
    _seed(github, _posted_body(spec_dir, github), ticked=False, editors=[])
    event = {
        "comments": [
            {"author": OWNER, "body": "approved — quiz passed"},
            {"author": "mallory", "body": f"- [x] {SPEC_LINE}"},
        ]
    }
    assert quiz.quiz_attested(_ctx(spec_dir, event=event)).status == "wait"


def test_an_authorized_typed_attestation_is_the_fallback(spec_dir, github):
    _seed(github, _posted_body(spec_dir, github), ticked=False, editors=[])
    event = {"comments": [{"author": OWNER, "body": f"- [x] {SPEC_LINE}", "url": "c"}]}
    result = quiz.quiz_attested(_ctx(spec_dir, event=event))
    assert result.status == "pass" and result.data["via"] == "reply"
    assert result.data["attestedBy"] == OWNER


def test_a_changed_spec_routes_back_as_stale(spec_dir, github):
    _seed(github, _posted_body(spec_dir, github), ticked=True, editors=[OWNER])
    (spec_dir / "requirements.md").write_text("# R moved\n", encoding="utf-8")
    result = quiz.quiz_attested(_ctx(spec_dir, event={"comments": []}))
    assert result.status == "pass" and result.outcome == "stale"
    assert load_graph().next_node("spec-quiz", "stale") == "spec-quiz-write"


def test_a_comment_that_never_landed_is_posted_by_the_gate(spec_dir, github):
    """The entry's post failed: the next event re-posts it, once."""
    params = {"digest": DIGEST, "record": SPEC_RECORD}
    ctx = _ctx(spec_dir, params=params, event={"comments": []})
    result = quiz.quiz_attested(ctx)
    assert result.status == "wait" and "again" in str(result.messages)
    assert len(github.posted) == 1 and "the-loop:quiz:spec-quiz:" in github.posted[0][3]


def test_a_micro_gate_entered_anyway_says_there_is_no_quiz(spec_dir, github):
    """R3.3: the graph routes around a `micro` gate; one entered anyway (the node
    before it was declared skipped) posts a box that claims no quiz was taken,
    with nothing to open, so the gate stays answerable."""
    _record(spec_dir, "none", depth="micro")
    result = quiz.post_quiz_attestation(_ctx(spec_dir, boundary="entry"))
    assert result.status == "pass"
    body = github.posted[-1][3]
    assert f"- [ ] {NO_QUIZ['spec-quiz']}" in body and SPEC_LINE not in body
    assert "Open it" not in body and "gh api" not in body
    ticked = body.replace("- [ ] ", "- [x] ")
    assert attestation_ticked(ticked, "spec-quiz")
    assert attestation_ticked(ticked, "spec-quiz", micro=True)


def test_an_unfilled_depth_row_keeps_the_quiz_line(spec_dir, github):
    _record(spec_dir, PAGE, depth="micro · standard · deep")
    quiz.post_quiz_attestation(_ctx(spec_dir, boundary="entry"))
    assert f"- [ ] {SPEC_LINE}" in github.posted[-1][3]


def _look_alike(github: FakeGitHubClient, body: str, cid: str = "IC_2") -> None:
    """Mallory copies the-loop's comment — both markers are just text."""
    github.comments[("o", "r", 7)].append(
        GhComment(id=cid, body=body, author="mallory", created_at="t1", url="m")
    )


def test_a_look_alike_with_a_wrong_digest_cannot_send_the_quiz_back(spec_dir, github):
    """Abuse case 6: a copied marker from an unauthorized author is no quiz comment."""
    body = _posted_body(spec_dir, github)
    _seed(github, body, ticked=False, editors=[OWNER])
    forged = re.sub(r"digest=[0-9a-f]{12}", "digest=000000000000", body)
    _look_alike(github, forged)
    result = quiz.quiz_attested(_ctx(spec_dir, event={"comments": []}))
    assert result.status == "wait" and result.outcome != "stale"


def test_an_unticked_look_alike_cannot_hide_the_real_tick(spec_dir, github):
    body = _posted_body(spec_dir, github)
    _seed(github, body, ticked=True, editors=[OWNER])
    _look_alike(github, body)
    result = quiz.quiz_attested(_ctx(spec_dir, event={"comments": []}))
    assert result.status == "pass" and result.data["attestedBy"] == OWNER


def test_a_tick_from_an_earlier_round_does_not_answer_this_one(spec_dir, github):
    body = _posted_body(spec_dir, github)
    _seed(github, body, ticked=True, editors=[OWNER])
    state = WorkItemState.load(spec_dir, "issue-7")
    state.enter("spec-quiz")
    state.enter("spec-quiz")  # round 2
    state.save(spec_dir)
    assert quiz.quiz_attested(_ctx(spec_dir, event={"comments": []})).status == "wait"


# -- A2: the checklist row ----------------------------------------------------------


QUIZ_NODES = ("spec-quiz-write", "spec-quiz", "code-quiz-write", "code-quiz")


def _selection_ctx():
    return HookContext(
        work_item=WorkItem(ref=REF, id="issue-7", spec_dir=Path(".")),
        node={"id": "phase-selection"},
        boundary="exit",
        repo=Path("."),
        config={"authorizedUsers": [OWNER]},
        graph=load_graph(),
    )


def test_the_row_is_ticked_and_absent_means_on():
    assert selection._parse_quiz("the-loop execute") is True
    assert selection._parse_quiz("- [x] `quiz`") is True
    assert selection._parse_quiz("- [ ] `quiz` — x") is False
    assert selection._is_non_phase(selection.QUIZ_TOKEN)


def test_the_legacy_row_name_is_read_as_quiz_and_the_current_name_wins():
    """R1.5 — a checklist copied from an older comment still says `explainer`."""
    assert selection._parse_quiz("- [x] `explainer`") is True
    assert selection._parse_quiz("- [ ] `explainer` — x") is False
    assert selection._is_non_phase(selection.LEGACY_QUIZ_TOKEN)
    assert selection._parse_quiz("- [ ] `explainer`\n- [x] `quiz`") is True
    assert selection._parse_quiz("- [x] `explainer`\n- [ ] `quiz`") is False


def test_the_row_stands_for_the_four_nodes():
    assert selection._quiz_nodes(_selection_ctx()) == QUIZ_NODES
    skippable, _, _ = selection._phase_rows(_selection_ctx())
    assert not set(QUIZ_NODES) & set(skippable)


def test_a_loop_without_the_skip_set_has_no_row():
    from the_loop.graph.model import PDLC_CONTRIBUTION_LOOP

    ctx = _selection_ctx()
    ctx.graph = load_graph(name=PDLC_CONTRIBUTION_LOOP)
    assert selection._quiz_nodes(ctx) == ()
    assert f"`{selection.QUIZ_TOKEN}`" not in selection._checklist_body(ctx)


def _classify(body: str, github: FakeGitHubClient):
    ctx = _selection_ctx()
    ctx.event = {"comments": [{"author": OWNER, "body": body}]}
    return selection.classify_phase_selection(ctx)


def test_unticking_the_row_declares_four_skips_under_its_token(github):
    result = _classify("the-loop execute\n\n- [ ] `quiz`", github)
    skips = result.data["declaredSkips"]
    assert set(skips) == set(QUIZ_NODES)
    assert all(s["token"] == "quiz" and s["by"] == "@owner" for s in skips.values())
    frozen = {n["id"]: n["skipped"] for n in result.data["frozenGraph"]["nodes"]}
    assert all(frozen[node] for node in QUIZ_NODES)
    confirmation = github.posted[-1][3]
    assert "Quizzes: **off**, as declared by @owner" in confirmation
    assert all(f"`{node}`" in confirmation for node in QUIZ_NODES)
    assert "xplainer" not in confirmation


def test_the_checklist_offers_one_quiz_row_and_no_explainer_rows():
    """R1.1 — one ticked `quiz` setting row; the explainer rows are gone."""
    body = selection._checklist_body(_selection_ctx())
    assert body.count("- [x] `quiz`") == 1
    for gone in ("`explainer`", "explainer-slides", "explainer-flashcards"):
        assert gone not in body
    assert "xplainer" not in body  # R1.8: the row's text describes quizzes only


def test_unticking_the_legacy_explainer_row_skips_the_four_nodes_as_quiz(github):
    """R1.5 — an unticked `explainer` row in a reply is read as `quiz` unticked."""
    result = _classify("the-loop execute\n\n- [ ] `explainer`", github)
    skips = result.data["declaredSkips"]
    assert set(skips) == set(QUIZ_NODES)
    assert all(s["token"] == "quiz" and s["by"] == "@owner" for s in skips.values())
    assert "Quizzes: **off**" in github.posted[-1][3]


def test_a_ticked_legacy_experiment_row_changes_nothing(github):
    """R1.6, R1.7 — `explainer-slides` is an unknown setting row: no skip, no
    refusal, no experiment frozen."""
    plain = _classify("the-loop execute", github)
    plain_confirmation = github.posted[-1][3]
    result = _classify(
        "the-loop execute\n\n- [x] `explainer-slides`\n- [x] `explainer-flashcards`",
        github,
    )
    assert result.status == plain.status == "pass"
    assert result.outcome == plain.outcome
    assert result.data["declaredSkips"] == plain.data["declaredSkips"]
    assert result.data["frozenGraph"] == plain.data["frozenGraph"]
    assert github.posted[-1][3] == plain_confirmation
    assert "explainerExperiments" not in str(result.data)
    assert "slides" not in str(result.data) and "flashcards" not in str(result.data)


def test_the_frozen_selection_saves_quiz_skips_and_no_experiments(spec_dir, github):
    """R1.2, R1.7 — through the real runtime: `the-loop execute` with the legacy
    row unticked and an experiment row ticked freezes four `quiz` skips, and the
    saved state names no experiment."""
    runtime = Runtime(
        spec_dir.parents[2], graph=load_graph(), config={"authorizedUsers": [OWNER]}
    )
    runtime.start("issue-7", ref=REF)
    reply = "the-loop execute\n\n- [ ] `explainer`\n- [x] `explainer-slides`"
    report = runtime.advance(
        "issue-7", ref=REF, event={"comments": [{"author": OWNER, "body": reply}]}
    )
    assert report.status == "pass" and report.outcome == "selected", report.messages
    state = WorkItemState.load(spec_dir, "issue-7")
    for node in QUIZ_NODES:
        assert state.skips[node]["token"] == "quiz", node
        assert state.skips[node]["by"] == "@owner" and (
            state.skips[node]["via"] == "selection"
        )
    saved = (spec_dir / "work-item-state.json").read_text(encoding="utf-8")
    assert "explainerExperiments" not in saved and "xperiment" not in saved
    frozen = state.decisions["phase-selection"]["graph"]["nodes"]
    assert not [n for n in frozen if "explainer" in str(n.get("id"))]


def test_leaving_the_row_alone_keeps_all_four_and_says_so(github):
    result = _classify("the-loop execute", github)
    assert not set(result.data["declaredSkips"]) & {"spec-quiz", "code-quiz"}
    assert "Quizzes: **on**" in github.posted[-1][3]
    assert "xplainer" not in github.posted[-1][3]


def test_the_slack_mirror_keeps_the_row_as_a_setting():
    from the_loop.channels.slack import LEGACY_QUIZ_TOKEN, QUIZ_TOKEN, selection_rows

    assert QUIZ_TOKEN == selection.QUIZ_TOKEN
    assert LEGACY_QUIZ_TOKEN == selection.LEGACY_QUIZ_TOKEN
    rows = selection_rows(selection._checklist_body(_selection_ctx()))
    assert rows is not None
    assert selection.QUIZ_TOKEN in [r.token for r in rows.others]
    assert "spec-quiz" not in [r.token for r in rows.phases]


# -- T10: a work item frozen before these nodes existed -------------------------------


def test_frozen_graph_without_quiz_nodes_keeps_walking(tmp_path):
    graph = load_graph()
    runtime = Runtime(tmp_path, graph=graph)
    state = WorkItemState(work_item="issue-7")
    state.decisions["phase-selection"] = {
        "graph": {
            "nodes": [{"id": n.id} for n in graph.ordered() if n.id not in QUIZ_NODES]
        }
    }
    skips = runtime.declared_skips(state)
    for node in QUIZ_NODES:
        assert skips[node] == {"via": NOT_OFFERED}
    assert "design" not in skips


def test_a_state_with_no_frozen_graph_infers_nothing(tmp_path):
    runtime = Runtime(tmp_path, graph=load_graph())
    assert "spec-quiz" not in runtime.declared_skips(WorkItemState(work_item="issue-7"))


# -- A5: the doorbell ---------------------------------------------------------------


def test_the_doorbell_is_keyed_by_comment_and_body():
    refs = [WorkItemRef.parse(REF)]
    a = quiz_attestation_event(refs, "IC_1", "x")
    assert a.event == QUIZ_ATTESTATION_EVENT and not a.labeled
    assert a.delivery_id == quiz_attestation_event(refs, "IC_1", "x").delivery_id
    assert a.delivery_id != quiz_attestation_event(refs, "IC_1", "y").delivery_id
    assert "comment" not in a.payload  # no body, no actor to trust


def _router():
    from the_loop.webhook.router import Router

    return Router(events=["issue_comment"], authorized_users=[OWNER])


def _edited(body: str) -> Dict[str, Any]:
    return {
        "action": "edited",
        "issue": {"number": 7, "html_url": "https://github.com/o/r/issues/7"},
        "repository": {"full_name": "o/r", "html_url": "https://github.com/o/r"},
        "comment": {
            "id": 9,
            "node_id": "IC_9",
            "body": body,
            "user": {"login": "the-loop"},
        },
        "sender": {"login": "mallory"},
    }


def test_an_edited_own_quiz_comment_becomes_the_doorbell():
    body = mark_self_authored(
        f"- [x] {SPEC_LINE}\n<!-- the-loop:quiz:spec-quiz:r1:d- -->"
    )
    routed = _router().route("issue_comment", _edited(body), "d1")
    assert routed is not None and routed.event == QUIZ_ATTESTATION_EVENT
    assert routed.payload == {
        "attestation": {"comment_id": "IC_9", "node": "spec-quiz"}
    }


def test_other_edits_of_own_comments_are_still_dropped():
    body = mark_self_authored(
        f"- [ ] {SPEC_LINE}\n<!-- the-loop:quiz:spec-quiz:r1:d- -->"
    )
    assert _router().route("issue_comment", _edited(body), "d2") is None
    assert (
        _router().route("issue_comment", _edited(mark_self_authored("hi")), "d3")
        is None
    )


def test_a_human_comment_that_looks_like_a_quiz_is_not_the_doorbell():
    body = f"- [x] {SPEC_LINE}\n<!-- the-loop:quiz:spec-quiz:r1:d- -->"
    routed = _router().route("issue_comment", _edited(body), "d4")
    assert routed is None or routed.event != QUIZ_ATTESTATION_EVENT


# -- B1: the page template --------------------------------------------------------


TEMPLATE = Path(__file__).resolve().parents[2] / "skills/the-loop/templates/quiz.html"


def test_quiz_template_renders_text_not_markup():
    """Abuse case 3: the engine never turns quiz data into markup.

    Static half — runs in CI. The DOM half (a `<script>` string in an option
    renders as text) runs headless at verification (testing-plan T5).
    """

    html = TEMPLATE.read_text(encoding="utf-8")
    engine = html[html.index("<!-- ENGINE") :]
    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
    ):
        assert sink not in engine, sink
    assert "textContent" in engine


def test_the_template_is_self_contained_and_its_quiz_blocks_parse():
    import json
    import re

    html = TEMPLATE.read_text(encoding="utf-8")
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", html)
    assert "@import" not in html and "fetch(" not in html
    blocks = re.findall(
        r'<script type="application/json" id="quiz">(.*?)</script>', html, re.S
    )
    assert len(blocks) == 1  # R2.4: one quiz block, no explainer or experiment tab
    assert isinstance(json.loads(blocks[0])["questions"], list)
    assert "xplainer" not in html


def test_every_shipped_node_command_names_a_slash_command_file():
    """B2: `command: quiz` resolves to commands/quiz.md, like every other (R2.3)."""
    commands = Path(__file__).resolve().parents[2] / "commands"
    for node in load_graph().ordered():
        if node.command:
            assert (commands / f"{node.command}.md").is_file(), node.command
    assert load_graph().nodes["spec-quiz-write"].command == "quiz"
    assert load_graph().nodes["code-quiz-write"].command == "quiz"
    assert not (commands / "explain.md").exists()


def test_a_gate_re_judged_the_same_way_keeps_when_it_parked(tmp_path):
    """S9: a wait repeated with the same reason is not a fresh park."""
    state = WorkItemState(work_item="issue-7")
    state.park("spec-quiz", "waiting for the author to tick the quiz box")
    first = dict(state.parked or {})
    state.parked = {**first, "since": "2026-01-01T00:00:00Z"}
    state.park("spec-quiz", "waiting for the author to tick the quiz box")
    assert (state.parked or {}).get("since") == "2026-01-01T00:00:00Z"
    assert first["since"]
    state.park("spec-quiz", "the box was ticked by someone not authorized to answer")
    assert (state.parked or {}).get("since") != "2026-01-01T00:00:00Z"


@pytest.mark.parametrize("table", [NO_QUIZ, LEGACY_NO_QUIZ])
def test_the_no_quiz_line_does_not_answer_a_quiz_that_was_there(spec_dir, table):
    """S10: at standard depth only the quiz line counts; at micro only the
    no-quiz one — in its current wording and its pre-issue-557 one."""
    params = {"digest": DIGEST, "record": SPEC_RECORD}  # Depth: standard
    no_quiz = {"comments": [{"author": OWNER, "body": f"- [x] {table['spec-quiz']}"}]}
    assert (
        quiz.quiz_attested(_ctx(spec_dir, params=params, event=no_quiz)).status
        == "wait"
    )
    full = {"comments": [{"author": OWNER, "body": f"- [x] {SPEC_LINE}"}]}
    assert (
        quiz.quiz_attested(_ctx(spec_dir, params=params, event=full)).status == "pass"
    )
    assert attestation_ticked(f"- [x] {table['spec-quiz']}", "spec-quiz", micro=True)
    assert not attestation_ticked(f"- [x] {SPEC_LINE}", "spec-quiz", micro=True)


# -- R5.9 at publish: the quiz must postdate the spec ------------------------------


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@e", *args],
        check=True,
        capture_output=True,
    )


def _publish_ctx(spec_dir: Path) -> HookContext:
    return _ctx(
        spec_dir,
        node="spec-quiz-write",
        params={"record": "evidence/spec-quiz.md", "spec": DIGEST},
    )


def test_a_quiz_published_after_the_spec_passes(spec_dir):
    """R5.9: the record is committed after the spec it was built from."""
    _git(spec_dir, "init", "-q")
    _git(spec_dir, "add", "-A")
    _git(spec_dir, "commit", "-qm", "spec")
    _record(spec_dir, PAGE, artifact="https://claude.ai/artifact/a")
    _git(spec_dir, "add", "-A")
    _git(spec_dir, "commit", "-qm", "quiz")
    assert quiz.quiz_postdates_spec(_publish_ctx(spec_dir)).status == "pass"


def test_a_spec_changed_after_publishing_blocks_until_the_quiz_is_rewritten(spec_dir):
    """R5.9: a spec commit after the record's means the quiz is out of date."""
    _git(spec_dir, "init", "-q")
    _git(spec_dir, "add", "-A")
    _git(spec_dir, "commit", "-qm", "spec and quiz")
    (spec_dir / "design.md").write_text("# D moved\n", encoding="utf-8")
    dirty = quiz.quiz_postdates_spec(_publish_ctx(spec_dir))
    assert dirty.status == "block" and "uncommitted" in str(dirty.messages)
    _git(spec_dir, "commit", "-qam", "design moved")
    moved = quiz.quiz_postdates_spec(_publish_ctx(spec_dir))
    assert moved.status == "block" and "R5.9" in str(moved.messages)
    # Rewritten and committed again, the record postdates the spec once more.
    _record(spec_dir, PAGE, artifact="https://claude.ai/artifact/b")
    _git(spec_dir, "commit", "-qam", "quiz rewritten")
    assert quiz.quiz_postdates_spec(_publish_ctx(spec_dir)).status == "pass"


def test_outside_a_checkout_the_publish_check_stands_aside(spec_dir):
    assert quiz.quiz_postdates_spec(_publish_ctx(spec_dir)).status == "pass"


# -- issue-557: a gate entered before the rename stays answerable -----------------


def test_a_legacy_quiz_comment_ticked_by_an_authorized_editor_still_passes(
    spec_dir, github
):
    """R10.5 — a quiz comment posted before issue-557 carries the old sentence;
    an authorized tick on it still answers `spec-quiz`."""
    old = LEGACY_ATTESTATIONS["spec-quiz"]
    assert old == "I have read the spec explainer and taken the spec quiz."
    legacy = _posted_body(spec_dir, github).replace(SPEC_LINE, old)
    assert SPEC_LINE not in legacy
    _seed(github, legacy, ticked=True, editors=[OWNER], line=old)
    params = {"digest": DIGEST, "record": SPEC_RECORD}
    result = quiz.quiz_attested(_ctx(spec_dir, params=params, event={"comments": []}))
    assert result.status == "pass" and result.data["decision"] == "spec-quiz"
    assert result.data["attestedBy"] == OWNER and result.data["via"] == "tick"


def test_a_legacy_quiz_comment_ticked_by_a_stranger_is_still_refused(spec_dir, github):
    """R6.3 — the old wording widens what is read, never who may answer."""
    old = LEGACY_ATTESTATIONS["spec-quiz"]
    legacy = _posted_body(spec_dir, github).replace(SPEC_LINE, old)
    _seed(github, legacy, ticked=True, editors=["mallory"], line=old)
    result = quiz.quiz_attested(_ctx(spec_dir, event={"comments": []}))
    assert result.status == "wait" and result.data["refused"] == ["mallory"]


def test_the_legacy_code_sentence_and_typed_reply_are_accepted_too():
    old = LEGACY_ATTESTATIONS["code-quiz"]
    assert old == "I have read the explainer and taken the code quiz."
    assert attestation_ticked(f"- [x] {old}", "code-quiz")
    assert attestation_ticked(f"- [x] {old}", "code-quiz", micro=False)
    assert not attestation_ticked(f"- [x] {old}", "spec-quiz")
    assert not attestation_ticked(f"- [ ] {old}", "code-quiz")


def _legacy_record(spec_dir: Path, name: str = "spec-explainer.md") -> None:
    (spec_dir / "evidence" / name).write_text(
        LEGACY_RECORD.format(location=ARTIFACT), encoding="utf-8"
    )


def test_a_gate_with_only_the_legacy_record_posts_and_passes_using_it(spec_dir, github):
    """R10.4 — the spec dir holds only `evidence/spec-explainer.md`."""
    (spec_dir / "evidence" / "spec-quiz.md").unlink()
    _legacy_record(spec_dir)
    assert quiz.record_path(spec_dir, SPEC_RECORD).name == "spec-explainer.md"
    body = _posted_body(spec_dir, github)
    assert f"**Open it:** {ARTIFACT}" in body  # the old `Location` was the page
    assert f"- [ ] {SPEC_LINE}" in body
    _seed(github, body, ticked=True, editors=[OWNER])
    params = {"digest": DIGEST, "record": SPEC_RECORD}
    result = quiz.quiz_attested(_ctx(spec_dir, params=params, event={"comments": []}))
    assert result.status == "pass" and result.data["attestedBy"] == OWNER


def test_the_legacy_code_record_is_read_and_the_new_name_wins(spec_dir, github):
    """R10.4 — `evidence/explainer.md` for the code quiz; the current name first."""
    _legacy_record(spec_dir, "explainer.md")
    record = "evidence/code-quiz.md|evidence/explainer.md"
    params = {"node": "code-quiz", "record": record, "on": "pull-requests"}
    ctx = _ctx(spec_dir, node="code-quiz", boundary="entry", params=params)
    assert quiz.post_quiz_attestation(ctx).status == "pass"
    assert f"- [ ] {CODE_LINE}" in github.posted[-1][3]
    _record(spec_dir, CODE_PAGE, "code-quiz.md")
    assert quiz.record_path(spec_dir, record).name == "code-quiz.md"
    assert quiz.record_path(spec_dir, SPEC_RECORD).name == "spec-quiz.md"


# -- issue-557: what the quiz comment says ----------------------------------------


def _code_body(spec_dir: Path, github: FakeGitHubClient) -> str:
    params = {
        "node": "code-quiz",
        "record": "evidence/code-quiz.md|evidence/explainer.md",
        "on": "pull-requests",
    }
    ctx = _ctx(spec_dir, node="code-quiz", boundary="entry", params=params)
    assert quiz.post_quiz_attestation(ctx).status == "pass"
    return github.posted[-1][3]


def test_the_quiz_comment_never_mentions_an_explainer(spec_dir, github):
    """R6.6 — both quizzes, with a quiz to take and without, on GitHub and Jira."""
    _record(spec_dir, CODE_PAGE, "code-quiz.md", artifact=ARTIFACT)
    bodies = [_posted_body(spec_dir, github), _code_body(spec_dir, github)]
    _record(spec_dir, "none", depth="micro")
    bodies.append(_posted_body(spec_dir, github))
    for node in ATTESTATIONS:
        for micro in (False, True):
            bodies.append(
                quiz._quiz_body(node, ARTIFACT, ["x"], 1, "-", "jira:x/A-1", micro)
            )
    assert len(bodies) == 7
    for body in bodies:
        assert "xplainer" not in body, body
    assert "take it before code generation starts" in bodies[0]
    assert "take it before review is requested" in bodies[1]


def test_with_an_artifact_row_the_comment_has_the_open_line_and_the_one_liners(
    spec_dir, github
):
    """R5.8 — the artifact URL when the record has one, AND the two commands."""
    body = _posted_body(spec_dir, github)  # the fixture's record has both rows
    assert f"**Open it:** {ARTIFACT}" in body
    assert "Or open the committed page in your browser with one of:" in body
    commands = [
        line for line in body.splitlines() if line.startswith(("gh api", "curl"))
    ]
    assert len(commands) == 2
    assert (
        "repos/o/r/contents/docs/specs/issue-7/quiz/spec-quiz.html?ref=main"
        in (commands[0])
    )
    assert commands[1].startswith(
        "curl -fsSL 'https://raw.githubusercontent.com/o/r/main/docs/specs/issue-7/"
        "quiz/spec-quiz.html'"
    )
    assert body.index("**Open it:**") < body.index("gh api") < body.index("- [ ]")


@pytest.mark.parametrize("artifact", ["none", "<the quiz's own artifact URL>", ""])
def test_without_an_artifact_the_comment_has_only_the_one_liners(
    spec_dir, github, artifact
):
    """R5.5, R5.8 — the committed file is the only publication."""
    _record(spec_dir, PAGE, artifact=artifact)
    body = _posted_body(spec_dir, github)
    assert "Open it:" not in body and "claude.ai" not in body
    assert "Open the committed page in your browser with one of:" in body
    assert "Or open" not in body
    assert body.count("gh api ") == 1 and body.count("curl -fsSL ") == 1


def test_the_code_quiz_comment_links_the_code_page(spec_dir, github):
    _record(spec_dir, CODE_PAGE, "code-quiz.md", artifact=ARTIFACT, part_one="none")
    body = _code_body(spec_dir, github)
    assert f"**Open it:** {ARTIFACT}" in body
    assert "docs/specs/issue-7/quiz/code-quiz.html?ref=main" in body


# -- issue-557: quiz-published (R5.7) ---------------------------------------------


def _page(spec_dir: Path, name: str = "spec-quiz.html") -> Path:
    path = spec_dir / "quiz" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("<!doctype html><title>quiz</title>\n", encoding="utf-8")
    return path


def _published_ctx(spec_dir: Path, kind: str = "spec") -> HookContext:
    return _ctx(
        spec_dir,
        node=f"{kind}-quiz-write",
        params={
            "record": f"evidence/{kind}-quiz.md",
            "page": f"quiz/{kind}-quiz.html",
        },
    )


def test_quiz_published_passes_with_a_location_and_the_committed_page(spec_dir):
    _page(spec_dir)
    result = quiz.quiz_published(_published_ctx(spec_dir))
    assert result.status == "pass" and result.outcome == "pass"
    # the artifact is optional: the committed page alone publishes the quiz (R5.5)
    _record(spec_dir, PAGE)
    assert quiz.quiz_published(_published_ctx(spec_dir)).status == "pass"


@pytest.mark.parametrize(
    "location", ["<the committed page's GitHub blob URL — or `none`>", ""]
)
def test_quiz_published_blocks_without_a_location(spec_dir, location):
    """R5.7 — an artifact alone is not a publication a reviewer can open."""
    _page(spec_dir)
    _record(spec_dir, location, artifact=ARTIFACT)
    result = quiz.quiz_published(_published_ctx(spec_dir))
    assert result.status == "block"
    assert "names no `Location`" in str(result.messages)


def test_quiz_published_blocks_without_a_record(spec_dir):
    _page(spec_dir)
    (spec_dir / "evidence" / "spec-quiz.md").unlink()
    assert quiz.quiz_published(_published_ctx(spec_dir)).status == "block"


def test_quiz_published_blocks_without_the_page_file(spec_dir):
    """R5.1 — the record may name a page that was never committed."""
    result = quiz.quiz_published(_published_ctx(spec_dir))
    assert result.status == "block"
    assert "quiz/spec-quiz.html is not in the spec folder" in str(result.messages)
    _page(spec_dir, "code-quiz.html")  # the other quiz's page is not this one's
    assert quiz.quiz_published(_published_ctx(spec_dir)).status == "block"


def test_quiz_published_names_both_problems_at_once(spec_dir):
    _record(spec_dir, "")
    result = quiz.quiz_published(_published_ctx(spec_dir))
    assert result.status == "block" and len(result.messages) == 2


def test_quiz_published_passes_at_micro_with_no_page_and_no_location(spec_dir):
    """R3.2 — a quiz with no questions publishes no page."""
    _record(spec_dir, "none", depth="micro")
    result = quiz.quiz_published(_published_ctx(spec_dir))
    assert result.status == "pass" and result.data["depth"] == "micro"
    _record(spec_dir, "none", "code-quiz.md", depth="micro", part_one="none")
    assert quiz.quiz_published(_published_ctx(spec_dir, "code")).status == "pass"


# -- issue-557: quiz-micro-bypass (R3.3) ------------------------------------------


def _bypass(spec_dir: Path, record: str = "evidence/spec-quiz.md"):
    ctx = _ctx(spec_dir, node="spec-quiz-write", params={"record": record})
    return quiz.quiz_micro_bypass(ctx)


def test_a_micro_record_returns_the_outcome_micro(spec_dir):
    _record(spec_dir, "none", depth="micro")
    result = _bypass(spec_dir)
    assert result.status == "pass" and result.outcome == "micro"
    assert result.data["record"] == "evidence/spec-quiz.md"
    _record(spec_dir, "none", depth="`micro`")  # the template's code-span form
    assert _bypass(spec_dir).outcome == "micro"


def test_an_absent_record_is_a_plain_pass(spec_dir):
    """The quiz nodes were declared skipped: nothing wrote a record."""
    result = _bypass(spec_dir, "evidence/code-quiz.md")
    assert result.status == "pass" and result.outcome == "pass"
    assert "outcome" not in result.data
    assert _bypass(spec_dir, "").outcome == "pass"


@pytest.mark.parametrize("depth", ["standard", "deep", "micro · standard · deep"])
def test_a_record_with_questions_does_not_bypass(spec_dir, depth):
    """R3.4 — a code quiz whose Part 2 is `micro` but whose Part 1 is present is
    recorded `standard` (the Depth row is `micro` only when the page has no
    questions), so it follows the ordinary path to its gate."""
    _record(spec_dir, PAGE, depth=depth, part_one="carried over")
    result = _bypass(spec_dir)
    assert result.status == "pass" and result.outcome == "pass"


def _runtime_at(spec_dir: Path, node: str) -> Runtime:
    """The real runtime over the shipped graph, its pointer already at ``node``."""
    state = WorkItemState(work_item="issue-7")
    state.enter(node)
    state.save(spec_dir)
    return Runtime(
        spec_dir.parents[2], graph=load_graph(), config={"authorizedUsers": [OWNER]}
    )


def _quiz_comments(github: FakeGitHubClient) -> List[str]:
    return [p[3] for p in github.posted if "the-loop:quiz:" in p[3]]


def test_a_micro_spec_quiz_walks_past_its_gate_and_posts_no_comment(spec_dir, github):
    """R3.3 — `spec-quiz-write → tasks-breakdown` on `micro`: no quiz comment, no
    wait for a tick, and the bypass recorded as `micro`, not `pass` or `skipped`."""
    _record(spec_dir, "none", depth="micro")
    runtime = _runtime_at(spec_dir, "spec-quiz-write")
    answer = runtime.complete("issue-7", ref=REF, node="spec-quiz-write")
    assert answer["status"] == "pass" and answer["outcome"] == "micro"
    assert answer["currentNode"] == "tasks-breakdown"
    state = WorkItemState.load(spec_dir, "issue-7")
    assert state.nodes["spec-quiz-write"].outcome == "micro"
    assert "spec-quiz" not in state.nodes and not state.parked
    assert _quiz_comments(github) == []


def test_a_standard_spec_quiz_still_stops_at_its_gate(spec_dir, github):
    _page(spec_dir)
    runtime = _runtime_at(spec_dir, "spec-quiz-write")
    answer = runtime.complete("issue-7", ref=REF, node="spec-quiz-write")
    assert answer["outcome"] == "pass" and answer["currentNode"] == "spec-quiz"
    assert len(_quiz_comments(github)) == 1
    assert f"- [ ] {SPEC_LINE}" in _quiz_comments(github)[0]


PULL_REQUESTS = """# Pull requests: x

## Pull requests

| Repository | Pull request |
|---|---|
| o/r | https://github.com/o/r/pull/20 |
"""


def _at_reviewer_briefing(spec_dir: Path) -> Runtime:
    (spec_dir / "evidence" / "pull-requests.md").write_text(
        PULL_REQUESTS, encoding="utf-8"
    )
    return _runtime_at(spec_dir, "reviewer-briefing")


def test_a_micro_code_quiz_walks_from_the_briefing_to_human_approval(spec_dir, github):
    """R3.3 — `reviewer-briefing → human-approval` on `micro`."""
    _record(spec_dir, "none", "code-quiz.md", depth="micro", part_one="none")
    runtime = _at_reviewer_briefing(spec_dir)
    answer = runtime.complete("issue-7", ref=REF, node="reviewer-briefing")
    assert answer["outcome"] == "micro"
    assert answer["currentNode"] == "human-approval"
    state = WorkItemState.load(spec_dir, "issue-7")
    assert state.nodes["reviewer-briefing"].outcome == "micro"
    assert "code-quiz" not in state.nodes
    assert _quiz_comments(github) == []


def test_a_code_quiz_with_questions_still_stops_at_code_quiz(spec_dir, github):
    """R3.4 — Part 1 present: the record is `standard`, and the gate works as for
    any other code quiz."""
    _record(spec_dir, CODE_PAGE, "code-quiz.md", part_one="carried over")
    runtime = _at_reviewer_briefing(spec_dir)
    answer = runtime.complete("issue-7", ref=REF, node="reviewer-briefing")
    assert answer["outcome"] == "pass" and answer["currentNode"] == "code-quiz"
    assert len(_quiz_comments(github)) == 1
    assert f"- [ ] {CODE_LINE}" in _quiz_comments(github)[0]


def test_with_the_quiz_declared_skipped_the_briefing_takes_its_ordinary_edge(spec_dir):
    """No code-quiz record at all is a no-op for the bypass: `pass`, not `micro`."""
    assert not (spec_dir / "evidence" / "code-quiz.md").exists()
    runtime = _at_reviewer_briefing(spec_dir)
    state = WorkItemState.load(spec_dir, "issue-7")
    state.skips = {
        node: {"via": "selection", "token": "quiz", "by": "@owner"}
        for node in QUIZ_NODES
    }
    state.save(spec_dir)
    answer = runtime.complete("issue-7", ref=REF, node="reviewer-briefing")
    assert answer["outcome"] == "pass" and answer["currentNode"] == "human-approval"
    assert WorkItemState.load(spec_dir, "issue-7").nodes["code-quiz"].outcome == (
        "skipped"
    )


def test_quiz_published_blocks_a_quiz_with_questions_whose_location_is_none(spec_dir):
    """R5.7 — `none` is what a `micro` record writes; with questions it is no location."""
    _page(spec_dir)
    _record(spec_dir, "none")
    ctx = _ctx(
        spec_dir,
        node="spec-quiz-write",
        params={"record": "evidence/spec-quiz.md", "page": "quiz/spec-quiz.html"},
    )
    result = quiz.quiz_published(ctx)
    assert result.status == "block" and "Location" in result.messages[0].text


@pytest.mark.parametrize(
    "location, passes",
    [
        (PAGE, True),
        (f"`{PAGE}`", True),  # the table cell in backticks
        ("docs/specs/issue-7/quiz/spec-quiz.html", True),
        ("n/a", False),
        ("-", False),
        (f"[the page]({PAGE})", False),
        ("https://example.com/quiz.html", False),
        ("https://github.com/o/r/blob/x/a$(rm -rf ~).html", False),
        # another repository's page, however it is spelled
        (PAGE.replace("/o/r/", "/mallory/r/"), False),
        (PAGE.replace("/o/r/", "/O/R/"), True),
        # a path that walks out of the repository
        ("docs/specs/../../../etc/quiz/spec-quiz.html", False),
        (PAGE.replace("/docs/specs/", "/docs/../specs/"), False),
    ],
)
def test_quiz_published_agrees_with_the_gate_on_what_a_location_is(
    spec_dir, github, location, passes
):
    """R5.7 — whatever passes the writing node, the gate can post a way to open."""
    _page(spec_dir)
    _record(spec_dir, location)
    ctx = _ctx(
        spec_dir,
        node="spec-quiz-write",
        params={"record": "evidence/spec-quiz.md", "page": "quiz/spec-quiz.html"},
    )
    result = quiz.quiz_published(ctx)
    assert (result.status == "pass") is passes, result.messages
    if passes:
        posted = quiz.post_quiz_attestation(_ctx(spec_dir, boundary="entry"))
        assert posted.status == "pass" and "gh api" in github.posted[-1][3]


def test_the_escape_rule_is_spelled_out_wherever_the_agent_is_told_to_fill_the_block():
    """Abuse case 7 — the instruction that keeps `</script>` inert must name the
    escape sequence itself; "write `<` as `<`" protects nothing."""
    root = Path(__file__).resolve().parents[2]
    escape = chr(92) + "u003c"
    for relative in (
        "skills/the-loop/reference/quiz.md",
        "commands/quiz.md",
        "skills/the-loop/templates/quiz.html",
    ):
        assert escape in (root / relative).read_text(encoding="utf-8"), relative


@pytest.mark.parametrize("part_one", ["carried over", "regenerated", "`carried over`"])
def test_a_micro_depth_beside_a_part_one_is_not_a_quiz_without_questions(
    spec_dir, github, part_one
):
    """R3.4 — the agent wrote Part 2's depth in the record: the page still has
    Part 1's questions, so nothing is bypassed and the gate asks."""
    _record(spec_dir, CODE_PAGE, "code-quiz.md", depth="micro", part_one=part_one)
    ctx = _ctx(
        spec_dir, node="reviewer-briefing", params={"record": "evidence/code-quiz.md"}
    )
    assert quiz.quiz_micro_bypass(ctx).data.get("outcome") != "micro"
    runtime = _at_reviewer_briefing(spec_dir)
    answer = runtime.complete("issue-7", ref=REF, node="reviewer-briefing")
    assert answer["outcome"] == "pass" and answer["currentNode"] == "code-quiz"
    assert len(_quiz_comments(github)) == 1 and CODE_LINE in _quiz_comments(github)[0]


def test_check_reports_a_bypassed_gate_as_no_quiz_not_as_waiting(spec_dir, github):
    """R3.3 — after a `micro` bypass, `check` scores the gate nobody was asked at:
    satisfied, with a message that tells it from an attested pass and from a
    declared skip."""
    _record(spec_dir, "none", depth="micro")
    runtime = _runtime_at(spec_dir, "spec-quiz-write")
    runtime.complete("issue-7", ref=REF, node="spec-quiz-write")
    for recompute in (False, True):
        report = {
            r.node: r for r in runtime.status("issue-7", recompute=recompute).nodes
        }
        gate = report["spec-quiz"]
        assert gate.satisfied and gate.status != "wait", gate
        assert any("no quiz (micro)" in m for m in gate.messages), gate.messages
        assert not any("skipped by declaration" in m for m in gate.messages)
        assert report["spec-quiz-write"].satisfied


def test_a_micro_gate_the_work_item_is_parked_at_still_waits_for_its_box(
    spec_dir, github
):
    """The other half: a gate the pointer is AT (the node before it was declared
    skipped) is not waved through by the record alone."""
    _record(spec_dir, "none", depth="micro")
    ctx = _ctx(spec_dir, params={"digest": DIGEST, "record": SPEC_RECORD})
    state = WorkItemState(work_item="issue-7", current_node="spec-quiz")
    state.save(spec_dir)
    assert quiz.quiz_attested(ctx).status == "wait"
    state.current_node = "tasks-breakdown"
    state.save(spec_dir)
    result = quiz.quiz_attested(ctx)
    assert result.status == "skip" and "no quiz (micro)" in result.messages[0].text


def test_a_gate_visited_before_and_bypassed_later_is_not_reported_as_waiting(
    spec_dir, github
):
    """A quiz went stale, was rewritten as `micro`, and the walk routed around
    the gate it had stood at earlier: `check` must not show that gate waiting."""
    _page(spec_dir)
    runtime = _runtime_at(spec_dir, "spec-quiz-write")
    runtime.complete("issue-7", ref=REF, node="spec-quiz-write")  # enters spec-quiz
    state = WorkItemState.load(spec_dir, "issue-7")
    assert state.current_node == "spec-quiz"
    state.nodes["spec-quiz"].outcome = "stale"
    state.enter("spec-quiz-write")
    state.parked = None
    state.save(spec_dir)
    _record(spec_dir, "none", depth="micro")
    answer = runtime.complete("issue-7", ref=REF, node="spec-quiz-write")
    assert answer["outcome"] == "micro" and answer["currentNode"] == "tasks-breakdown"
    gate = {r.node: r for r in runtime.status("issue-7").nodes}["spec-quiz"]
    assert gate.satisfied and any("no quiz (micro)" in m for m in gate.messages)


def test_a_claim_under_the_pre_change_node_id_is_read_as_the_new_one(spec_dir, github):
    """R10.3 — a session assigned `spec-explainer` before the upgrade claims its
    node under that id; the claim is for the node that replaced it."""
    _page(spec_dir)
    runtime = _runtime_at(spec_dir, "spec-quiz-write")
    answer = runtime.complete("issue-7", ref=REF, node="spec-explainer")
    assert answer["status"] == "pass", answer
    assert answer["currentNode"] == "spec-quiz"


# -- issue-557: Part 1 may not be carried over a changed spec (R4.2) --------------


def _carried_ctx(spec_dir: Path) -> HookContext:
    return _ctx(
        spec_dir,
        node="code-quiz-write",
        params={
            "carried": "evidence/code-quiz.md",
            "record": SPEC_RECORD,
            "spec": DIGEST,
        },
    )


def _spec_then_quiz(spec_dir: Path, spec_moves_after: bool) -> None:
    """A checkout whose spec quiz record was committed after its spec — and,
    when asked, whose spec was then committed again."""
    _git(spec_dir, "init", "-q")
    _git(spec_dir, "add", "requirements.md", "design.md", "testing-plan.md")
    _git(spec_dir, "commit", "-qm", "spec")
    _git(spec_dir, "add", "evidence/spec-quiz.md")
    _git(spec_dir, "commit", "-qm", "spec quiz")
    if spec_moves_after:
        (spec_dir / "design.md").write_text("# D moved\n", encoding="utf-8")
        _git(spec_dir, "commit", "-qam", "design moved")


@pytest.mark.parametrize("part_one", ["regenerated", "none"])
def test_a_part_one_that_was_not_carried_over_passes_whatever_the_spec_did(
    spec_dir, part_one
):
    """R4.2 — regenerated questions are from the current spec; no Part 1 has none."""
    _spec_then_quiz(spec_dir, spec_moves_after=True)
    _record(spec_dir, CODE_PAGE, "code-quiz.md", part_one=part_one)
    assert quiz.quiz_postdates_spec(_carried_ctx(spec_dir)).status == "pass"


def test_part_one_carried_over_a_changed_spec_blocks(spec_dir):
    """R4.2 — the spec files were committed after the spec quiz's record."""
    _spec_then_quiz(spec_dir, spec_moves_after=True)
    _record(spec_dir, CODE_PAGE, "code-quiz.md", part_one="carried over")
    result = quiz.quiz_postdates_spec(_carried_ctx(spec_dir))
    assert result.status == "block"
    assert "R4.2" in str(result.messages) and "regenerated" in str(result.messages)


def test_part_one_carried_over_an_unchanged_spec_passes(spec_dir):
    _spec_then_quiz(spec_dir, spec_moves_after=False)
    _record(spec_dir, CODE_PAGE, "code-quiz.md", part_one="carried over")
    assert quiz.quiz_postdates_spec(_carried_ctx(spec_dir)).status == "pass"


def test_part_one_carried_over_with_no_spec_quiz_record_blocks(spec_dir):
    """There is nothing to carry over: the spec quiz was skipped or `micro`."""
    (spec_dir / "evidence" / "spec-quiz.md").unlink()
    _record(spec_dir, CODE_PAGE, "code-quiz.md", part_one="carried over")
    result = quiz.quiz_postdates_spec(_carried_ctx(spec_dir))
    assert result.status == "block"
    assert "no spec quiz record" in str(result.messages)


def test_part_one_carried_over_reads_a_legacy_spec_record(spec_dir):
    """R10.4 — the spec quiz was written before the rename, as spec-explainer.md."""
    (spec_dir / "evidence" / "spec-quiz.md").unlink()
    _legacy_record(spec_dir)
    _git(spec_dir, "init", "-q")
    _git(spec_dir, "add", "-A")
    _git(spec_dir, "commit", "-qm", "spec and its explainer record")
    _record(spec_dir, CODE_PAGE, "code-quiz.md", part_one="carried over")
    assert quiz.quiz_postdates_spec(_carried_ctx(spec_dir)).status == "pass"
    (spec_dir / "design.md").write_text("# D moved\n", encoding="utf-8")
    _git(spec_dir, "commit", "-qam", "design moved")
    assert quiz.quiz_postdates_spec(_carried_ctx(spec_dir)).status == "block"


# -- issue-557: skips declared under the old token (R10.1) -------------------------


def test_legacy_explainer_skips_are_honoured_as_quiz_with_their_declarer(tmp_path):
    """R10.1 — a state whose selection declared `explainer` skipped, read by the
    runtime: the four quiz nodes, token `quiz`, the original `by`."""
    import json

    legacy = {
        "version": 1,
        "workItem": "issue-7",
        "currentNode": "design-approval",
        "nodes": {},
        "skips": {
            node: {"via": "selection", "token": "explainer", "by": "@owner"}
            for node in ("spec-explainer", "spec-quiz", "code-explainer", "code-quiz")
        },
    }
    (tmp_path / "work-item-state.json").write_text(json.dumps(legacy), "utf-8")
    state = WorkItemState.load(tmp_path, "issue-7")
    runtime = Runtime(tmp_path, graph=load_graph())
    skips = runtime.declared_skips(state)
    for node in QUIZ_NODES:
        assert skips[node]["token"] == "quiz", node
        assert skips[node]["by"] == "@owner" and skips[node]["via"] == "selection"
    assert not {"spec-explainer", "code-explainer"} & set(skips)
    assert runtime.invalid_skips(state) == []


def test_a_pre_change_frozen_graph_does_not_lose_its_quizzes(tmp_path):
    """Design § Renaming: a selection frozen with the old ids must not read the
    renamed nodes as `not-offered` and silently skip them."""
    graph = load_graph()
    old = {"spec-quiz-write": "spec-explainer", "code-quiz-write": "code-explainer"}
    state = WorkItemState(work_item="issue-7")
    state.decisions["phase-selection"] = {
        "graph": {"nodes": [{"id": old.get(n.id, n.id)} for n in graph.ordered()]}
    }
    state.save(tmp_path)
    loaded = WorkItemState.load(tmp_path, "issue-7")
    skips = Runtime(tmp_path, graph=graph).declared_skips(loaded)
    assert not set(QUIZ_NODES) & set(skips)
