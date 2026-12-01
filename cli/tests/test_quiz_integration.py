"""The quiz doorbell — a ticked box reaching its gate (issue-488) — and work
items that started before the quiz nodes were renamed (issue-557).

Feature: a tick alone answers a quiz gate, and nothing else.
  The poller re-reads every thread each cycle, so it sees the-loop's own quiz
  comment change from unticked to ticked; the dispatcher then re-evaluates the
  gate that waits on it — without rendering a prompt, delivering into a
  session, or spawning one. Who ticked is the gate's hook's question (see
  test_quiz.py and the `quiz-gates` e2e scenario).

Also here (each test names its own Feature): a work item in flight across the
rename keeps walking, and the code-quiz gate keeps each pull request's banner.
  issue-557 renamed `spec-explainer` and `code-explainer` to `spec-quiz-write`
  and `code-quiz-write`, and the skip token `explainer` to `quiz`. A state file
  written before that still carries the old names; the real runtime, over the
  shipped graph, reads it as if it had used the new ones.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from the_loop.authz import mark_self_authored
from the_loop.graph.model import load_graph
from the_loop.graph.runtime import Runtime
from the_loop.graph.state import WorkItemState
from the_loop.poller.poller import PollState
from the_loop.quizmarks import ATTESTATIONS
from the_loop.sessions import SessionRegistry, WorkItemRef
from the_loop.webhook.router import QUIZ_ATTESTATION_EVENT, quiz_attestation_event
from the_loop.workitem import WorkItemStore
from test_graph_drive_integration import (
    GATE_CTX,
    _ctx,
    _dispatcher,
    _Report,
    _SeqLink,
    _session,
)
from test_poller import (
    FakeProvider,
    RecordingDispatcher,
    _comment,
    _item,
    make_poller,
)

DRIVE_REF = "github:octo/repo#15"
LINE = ATTESTATIONS["spec-quiz"]


def _quiz_body(ticked: bool) -> str:
    mark = "x" if ticked else " "
    return mark_self_authored(
        f"🎓 Spec quiz\n\n- [{mark}] {LINE}\n\n<!-- the-loop:quiz:spec-quiz:r1:d- -->"
    )


def _doorbell(body: str = "ticked"):
    return quiz_attestation_event([WorkItemRef.parse(DRIVE_REF)], "IC_9", body)


def test_a_ticked_box_re_evaluates_the_waiting_gate_and_delivers_nothing(tmp_path):
    """
    Requirement: docs/specs/issue-488/requirements.md#R2.6
    Scenario: a ticked box re-evaluates the waiting gate without delivering a prompt
        Given a session whose work item is parked at a quiz gate
        When the quiz doorbell is dispatched
        Then the gate is re-evaluated once
        And no prompt is rendered or delivered into the session
    """
    link = _SeqLink(ctx=GATE_CTX, report=_Report())
    registry, dispatcher, tmux = _dispatcher(tmp_path, link)
    registry.register(_session())
    dispatcher.handle(_doorbell())
    dispatcher.stop()
    assert link.seq == ["context", "advance"]
    assert tmux.prompts == []


def test_a_quiz_tick_on_a_work_item_with_no_waiting_gate_spawns_nothing(tmp_path):
    """
    Requirement: docs/specs/issue-488/design.md#C5
    Scenario: a quiz tick on a work item with no waiting gate spawns nothing
        Given a work item whose pointer is at an agent node, and another with no session
        When the quiz doorbell is dispatched for each
        Then the graph is not advanced, nothing is delivered and nothing spawns
    """
    link = _SeqLink(ctx=_ctx())
    registry, dispatcher, tmux = _dispatcher(tmp_path, link)
    registry.register(_session())
    dispatcher.handle(_doorbell("one"))
    other = quiz_attestation_event(
        [WorkItemRef.parse("github:octo/repo#99")], "IC_1", "x"
    )
    dispatcher.handle(other)
    dispatcher.stop()
    assert "advance" not in link.seq
    assert tmux.prompts == [] and not any(isinstance(s, tuple) for s in link.seq)


def test_a_graph_fault_releases_the_doorbell_for_the_next_cycle(tmp_path):
    """
    Requirement: docs/specs/issue-488/design.md#Error handling
    Scenario: a tick the gate could not judge is retried on the next poll
        Given a session parked at a quiz gate whose evaluation faults
        When the same doorbell rings twice
        Then the gate is asked twice rather than the second ring being a duplicate
    """
    link = _SeqLink(ctx=GATE_CTX, report=None)
    registry, dispatcher, _tmux = _dispatcher(tmp_path, link)
    registry.register(_session())
    dispatcher.handle(_doorbell())
    dispatcher.handle(_doorbell())
    dispatcher.stop()
    assert link.seq.count("advance") == 2


class _Waiting:
    outcome = ""
    status = "wait"
    satisfied = False
    messages = ["the box was ticked by someone not authorized to answer"]


class _Passed:
    outcome = ""
    status = "pass"
    satisfied = True
    messages: list = []


QUIZ_CTX = _ctx(
    current_node="spec-quiz",
    phase="",
    status="waiting",
    reason="waiting for the author to tick the quiz box",
    next_command="",
    actor="human",
)


def test_a_refused_tick_does_not_swallow_the_authors_re_tick(tmp_path):
    """
    Requirement: docs/specs/issue-488/requirements.md#R2.6
    Scenario: the author re-ticks after an unauthorized tick was refused
        Given a session parked at the spec quiz, whose first tick was refused
        When the same tick is seen again, and then the box is unticked and re-ticked
        Then the unchanged tick is not re-judged, and the re-tick is
    """
    link = _SeqLink(ctx=QUIZ_CTX, report=_Waiting())
    registry, dispatcher, _tmux = _dispatcher(tmp_path, link)
    registry.register(_session())
    ticked = _quiz_body(True)
    ring = lambda version: quiz_attestation_event(  # noqa: E731
        [WorkItemRef.parse(DRIVE_REF)], "IC_9", ticked, version
    )
    dispatcher.handle(ring("u0"))
    dispatcher.handle(ring("u0"))  # the next poll cycle, nothing changed
    dispatcher.handle(ring("u1"))  # unticked, then ticked again
    dispatcher.stop()
    assert link.seq.count("advance") == 2


def test_the_poller_versions_a_re_tick(tmp_path):
    """
    Requirement: docs/specs/issue-488/requirements.md#R2.6
    Scenario: the poller tells a re-tick from the same tick seen again
        Given the-loop's ticked quiz comment, polled twice, then unticked, then ticked
        When each poll cycle reads it
        Then the two unchanged sightings share one doorbell id and the re-tick has another
    """
    provider = FakeProvider(
        items=[_item(15)],
        comments={15: [_comment("IC_9", body=_quiz_body(True), author="octocat")]},
    )
    registry = SessionRegistry(tmp_path / "sessions")
    registry.register(_session())
    dispatcher = RecordingDispatcher(registry=registry)
    poller = make_poller(
        provider, registry, dispatcher, PollState(WorkItemStore(tmp_path / "p"))
    )
    for ticked in (True, True, True, False, True):  # the first cycle baselines
        provider._comments[15] = [
            _comment("IC_9", body=_quiz_body(ticked), author="octocat")
        ]
        poller.poll_once()
    ids = [
        e.delivery_id for e in dispatcher.events if e.event == QUIZ_ATTESTATION_EVENT
    ]
    assert len(ids) == 3 and ids[0] == ids[1] != ids[2]


def test_a_passed_gate_is_rung_once(tmp_path):
    """
    Requirement: docs/specs/issue-488/design.md#C5
    Scenario: a tick that passed the gate is not re-evaluated every cycle
        Given a session parked at the spec quiz whose tick passes
        When the poller sees the same ticked comment again
        Then the second ring is a duplicate
    """
    link = _SeqLink(ctx=QUIZ_CTX, report=_Passed())
    registry, dispatcher, _tmux = _dispatcher(tmp_path, link)
    registry.register(_session())
    dispatcher.handle(_doorbell(_quiz_body(True)))
    dispatcher.handle(_doorbell(_quiz_body(True)))
    dispatcher.stop()
    assert link.seq.count("advance") == 1


def test_an_old_quiz_box_does_not_ring_a_later_gate(tmp_path):
    """
    Requirement: docs/specs/issue-488/design.md#C5
    Scenario: the spec quiz's ticked box stays ticked after the gate passed
        Given a session parked at another human gate
        When the doorbell for the spec quiz's comment rings
        Then that gate is not re-evaluated
    """
    link = _SeqLink(ctx=GATE_CTX, report=_Report())
    registry, dispatcher, _tmux = _dispatcher(tmp_path, link)
    registry.register(_session())
    dispatcher.handle(_doorbell(_quiz_body(True)))
    dispatcher.stop()
    assert "advance" not in link.seq


def _poll(tmp_path, body: str, with_session: bool = True):
    provider = FakeProvider(
        items=[_item(15)],
        comments={15: [_comment("IC_9", body=body, author="octocat")]},
    )
    registry = SessionRegistry(tmp_path / "sessions")
    if with_session:
        registry.register(_session())
    dispatcher = RecordingDispatcher(registry=registry)
    state = PollState(WorkItemStore(tmp_path / "portable"))
    poller = make_poller(provider, registry, dispatcher, state)
    poller.poll_once()  # first sight: baseline
    poller.poll_once()
    return dispatcher


def test_the_poller_rings_the_gate_when_its_own_quiz_comment_is_ticked(tmp_path):
    """
    Requirement: docs/specs/issue-488/requirements.md#R2.6, R3.8
    Scenario: a tick by an authorized user advances the spec quiz
        Given the-loop's quiz comment on a work item with a live session
        When a poll cycle reads the comment with its box ticked
        Then the poller hands the dispatcher the quiz doorbell for that comment
        And the doorbell carries no body and no actor
    """
    events = [e for e in _poll(tmp_path, _quiz_body(True)).events]
    rings = [e for e in events if e.event == QUIZ_ATTESTATION_EVENT]
    assert rings and rings[0].payload == {
        "attestation": {"comment_id": "IC_9", "node": "spec-quiz"}
    }


def test_the_poller_stays_quiet_for_an_unticked_box_or_a_human_look_alike(tmp_path):
    """
    Requirement: docs/specs/issue-488/requirements.md abuse case 6
    Scenario: only the-loop's own ticked quiz comment rings
        Given an unticked quiz comment, and a human comment copying a ticked one
        When a poll cycle reads them
        Then no quiz doorbell is handed to the dispatcher
    """
    quiet = _poll(tmp_path / "a", _quiz_body(False)).events
    forged = f"- [x] {LINE}\n<!-- the-loop:quiz:spec-quiz:r1:d- -->"
    look_alike = _poll(tmp_path / "b", forged).events
    assert not [e for e in quiet + look_alike if e.event == QUIZ_ATTESTATION_EVENT]


def test_no_session_no_ring(tmp_path):
    """
    Requirement: docs/specs/issue-488/design.md#C5
    Scenario: a work item with no live session has no gate to ring
        Given a ticked quiz comment on a work item with no session
        When a poll cycle reads it
        Then no quiz doorbell is handed to the dispatcher
    """
    events = _poll(tmp_path, _quiz_body(True), with_session=False).events
    assert not [e for e in events if e.event == QUIZ_ATTESTATION_EVENT]


# -- issue-557: work items that started before the rename --------------------------

LEGACY_ITEM = "issue-15"
LEGACY_OWNER = "octocat"
OLD_QUIZ_NODES = ("spec-explainer", "spec-quiz", "code-explainer", "code-quiz")
NEW_QUIZ_NODES = ("spec-quiz-write", "spec-quiz", "code-quiz-write", "code-quiz")
E2E_ARTIFACTS = (
    Path(__file__).parent / "test_pdlc_e2e" / "scenarios" / "happy-path" / "artifacts"
)


def _pre_change_item(tmp_path: Path, current: str, skipped: bool) -> Path:
    """A checkout holding one work item as the release before issue-557 left it:
    its spec chain written, and a `work-item-state.json` under the old names."""
    spec_dir = tmp_path / "docs" / "specs" / LEGACY_ITEM
    (spec_dir / "evidence").mkdir(parents=True)
    for name in ("requirements.md", "design.md", "testing-plan.md"):
        shutil.copyfile(E2E_ARTIFACTS / name, spec_dir / name)
    old_names = {
        "spec-quiz-write": "spec-explainer",
        "code-quiz-write": "code-explainer",
    }
    frozen = [
        {"id": old_names.get(n.id, n.id), "skipped": skipped and n.id in NEW_QUIZ_NODES}
        for n in load_graph().ordered()
    ]
    entered = {"attempts": 1, "outcome": "", "enteredAt": "2026-11-01T00:00:00Z"}
    state = {
        "version": 1,
        "workItem": LEGACY_ITEM,
        "currentNode": current,
        "nodes": {current: entered},
        "decisions": {
            "phase-selection": {"by": "@octocat", "graph": {"nodes": frozen}}
        },
        "skips": {
            node: {"via": "selection", "token": "explainer", "by": "@octocat"}
            for node in (OLD_QUIZ_NODES if skipped else ())
        },
        "explainerExperiments": ["slides"],
    }
    (spec_dir / "work-item-state.json").write_text(json.dumps(state), encoding="utf-8")
    return spec_dir


def _legacy_runtime(tmp_path: Path) -> Runtime:
    return Runtime(
        tmp_path, graph=load_graph(), config={"authorizedUsers": [LEGACY_OWNER]}
    )


def _posted_quiz_comments(provider) -> list:
    return [p[3] for p in provider.client.posted if "the-loop:quiz:" in p[3]]


def test_a_work_item_parked_at_spec_explainer_continues_at_spec_quiz_write(
    tmp_path, _hermetic_graph_integration
):
    """
    Feature: a work item in flight across the rename keeps walking
    Requirement: docs/specs/issue-557/requirements.md#R10.3
    Scenario: A work item parked at spec-explainer continues at spec-quiz-write
        Given a work item whose state file, written before the rename, has
            spec-explainer as its current node, old ids in its history and its
            frozen selection, and an explainer experiment chosen
        When the real runtime reads it over the shipped graph
        Then it reports the pointer at spec-quiz-write, with no error and no experiment
        When the session writes the spec quiz and claims spec-quiz-write complete
        Then the pointer advances to spec-quiz and the quiz comment is posted
        And the state file is saved under the new ids, with no explainerExperiments
    """
    spec_dir = _pre_change_item(tmp_path, current="spec-explainer", skipped=False)
    runtime = _legacy_runtime(tmp_path)

    status = runtime.status(LEGACY_ITEM)
    assert status.pointer == status.current_node == "spec-quiz-write"
    assert not hasattr(
        WorkItemState.load(spec_dir, LEGACY_ITEM), "explainer_experiments"
    )
    # every quiz node is still walked: none was read as "not offered"
    assert not set(NEW_QUIZ_NODES) & set(
        runtime.declared_skips(WorkItemState.load(spec_dir, LEGACY_ITEM))
    )

    (spec_dir / "quiz").mkdir()
    shutil.copyfile(
        E2E_ARTIFACTS / "quiz-spec-quiz.html", spec_dir / "quiz" / "spec-quiz.html"
    )
    # The scenario fixture names the e2e runner's repository; the record must
    # name the page in THIS work item's own.
    record = (E2E_ARTIFACTS / "evidence-spec-quiz.md").read_text(encoding="utf-8")
    (spec_dir / "evidence" / "spec-quiz.md").write_text(
        record.replace("github.com/e2e/e2e/", "github.com/octo/repo/"), encoding="utf-8"
    )
    answer = runtime.complete(LEGACY_ITEM, ref=DRIVE_REF, node="spec-quiz-write")

    assert answer["status"] == "pass" and answer["outcome"] == "pass", answer
    assert answer["moved"] and answer["currentNode"] == "spec-quiz"
    assert len(_posted_quiz_comments(_hermetic_graph_integration)) == 1
    saved = (spec_dir / "work-item-state.json").read_text(encoding="utf-8")
    assert "xplainer" not in saved
    landed = json.loads(saved)
    assert landed["currentNode"] == "spec-quiz"
    assert landed["nodes"]["spec-quiz-write"]["outcome"] == "pass"
    assert landed["nodes"]["spec-quiz-write"]["attempts"] == 1  # its history, kept


def test_a_selection_frozen_with_explainer_unticked_skips_the_four_quiz_nodes(
    tmp_path, _hermetic_graph_integration
):
    """
    Feature: a work item in flight across the rename keeps walking
    Requirement: docs/specs/issue-557/requirements.md#R10.1
    Scenario: A selection frozen with explainer unticked skips the four quiz nodes
        Given a work item whose selection, frozen before the rename, declared the
            token explainer skipped for the four old node ids, by @octocat
        And the item waits at design-approval
        When an authorized user approves the design
        Then the walk routes around spec-quiz-write and spec-quiz to tasks-breakdown
        And no quiz comment is posted
        And the check report names the four quiz nodes as skipped by declaration,
            under the token quiz, with the original declarer
    """
    spec_dir = _pre_change_item(tmp_path, current="design-approval", skipped=True)
    runtime = _legacy_runtime(tmp_path)

    report = runtime.advance(
        LEGACY_ITEM,
        ref=DRIVE_REF,
        event={"comments": [{"author": LEGACY_OWNER, "body": "approved"}]},
    )

    assert report.status == "pass" and report.outcome == "approved", report.messages
    state = WorkItemState.load(spec_dir, LEGACY_ITEM)
    assert state.current_node == "tasks-breakdown"
    assert state.nodes["spec-quiz-write"].outcome == "skipped"
    assert state.nodes["spec-quiz"].outcome == "skipped"
    assert _posted_quiz_comments(_hermetic_graph_integration) == []
    skips = runtime.declared_skips(state)
    reports = {n.node: n for n in runtime.status(LEGACY_ITEM).nodes}
    for node in NEW_QUIZ_NODES:
        assert skips[node] == {"via": "selection", "token": "quiz", "by": "@octocat"}
        assert reports[node].status == "skip" and reports[node].outcome == "skipped"
        assert reports[node].messages == [
            "skipped by declaration — via selection, token 'quiz', by @octocat"
        ]
    assert "spec-explainer" not in reports and "code-explainer" not in reports
    assert "xplainer" not in (spec_dir / "work-item-state.json").read_text("utf-8")


# -- issue-557: the code-quiz gate keeps each pull request's banner ---------------
#
# Feature: the code quiz is announced on the pull request, with who has taken it.
#   When the `code-quiz` gate posts its checkbox comment it also puts the banner
#   in each delivering pull request's description; when the author's tick passes,
#   the author's row says so. Neither may change what the gate itself answers.

import pytest  # noqa: E402

from ghfakes import FakeGitHubClient, http_error  # noqa: E402
from the_loop.ghapi import GhComment, GhCommentEdits  # noqa: E402
from the_loop.graph.contract import HookContext, WorkItem  # noqa: E402
from the_loop.graph.hooks import quiz  # noqa: E402
from the_loop.graph.state import PullRequest  # noqa: E402
from the_loop.quizbanner import BANNER_END, BANNER_START  # noqa: E402
from the_loop.quiztaken import QuizTakenStore  # noqa: E402

BANNER_ITEM = "github:o/r#7"
BANNER_PR = "github:o/r#20"
CODE_RECORD = """# Code quiz: x

## Code quiz

| Field | Value |
|---|---|
| Depth | standard |
| Questions | 3 + 3 |
| Part 1 | carried over |
| Location | https://github.com/o/r/blob/main/docs/specs/issue-7/quiz/code-quiz.html |
| Artifact | https://claude.ai/code/artifact/abc |
"""


@pytest.fixture()
def banner_world(tmp_path, _hermetic_graph_integration):
    """A work item at `code-quiz` with one open delivering pull request."""
    github: FakeGitHubClient = _hermetic_graph_integration.client
    spec_dir = tmp_path / "docs" / "specs" / "issue-7"
    (spec_dir / "evidence").mkdir(parents=True)
    (spec_dir / "evidence" / "code-quiz.md").write_text(CODE_RECORD, encoding="utf-8")
    state = WorkItemState(work_item="issue-7", current_node="code-quiz")
    state.enter("code-quiz")
    state.pull_requests = [PullRequest(ref=BANNER_PR, repository="o/r", number=20)]
    state.save(spec_dir)
    github.pulls[("o", "r", 20)] = {
        "user": {"login": "owner"},
        "state": "open",
        "body": "## The short version\n\nWhat it does.\n\n## Guided tour\n\n1. a\n",
        "requested_reviewers": [{"login": "amy"}],
    }
    portable = tmp_path / "portable"

    def ctx(boundary: str, event=None) -> HookContext:
        record = "evidence/code-quiz.md|evidence/explainer.md"
        return HookContext(
            work_item=WorkItem(ref=BANNER_ITEM, id="issue-7", spec_dir=spec_dir),
            node={"id": "code-quiz"},
            boundary=boundary,
            repo=tmp_path,
            event=event,
            config={"authorizedUsers": ["owner"], "portableDir": str(portable)},
            params={"node": "code-quiz", "record": record, "on": "pull-requests"},
        )

    return github, ctx, QuizTakenStore(portable), spec_dir


def _pr_rows(github: FakeGitHubClient) -> list:
    body = github.pulls[("o", "r", 20)]["body"]
    return [line for line in body.splitlines() if line.startswith("> | @")]


def _tick_the_posted_comment(github: FakeGitHubClient, editor: str) -> None:
    posted = [p for p in github.posted if p[2] == 20 and "the-loop:quiz:" in p[3]][-1]
    body = posted[3].replace("- [ ]", "- [x]")
    github.comments[("o", "r", 20)] = [
        GhComment(id="IC_9", body=body, author="owner", created_at="t0", url="u")
    ]
    github.edits["IC_9"] = GhCommentEdits(
        body=body, url="u", author="owner", edits=((editor, "2026-11-30T00:00:00Z"),)
    )


def test_posting_the_code_quiz_puts_the_banner_in_the_description(banner_world):
    """
    Feature: the code quiz is announced on the pull request, with who has taken it
    Requirement: docs/specs/issue-557/requirements.md#R8.1
    Scenario: Posting the code quiz puts the banner in the description
        Given a work item entering `code-quiz` with one open delivering pull request
        When the gate posts its checkbox comment
        Then that pull request's description carries the banner after the short
             version and before the guided tour
        And the table lists the pull request's author and the requested reviewer
        And the banner gives the artifact and the command that opens the committed page
        And the round the replies belong to is recorded
    """
    github, ctx, store, _ = banner_world
    result = quiz.post_quiz_attestation(ctx("entry"))
    assert result.status == "pass" and result.data["banners"] == [BANNER_PR]
    body = github.pulls[("o", "r", 20)]["body"]
    assert body.index("What it does.") < body.index(BANNER_START)
    assert body.index(BANNER_END) < body.index("## Guided tour")
    assert _pr_rows(github) == [
        "> | @owner | author | ⏳ not yet |",
        "> | @amy | reviewer | ⏳ not yet |",
    ]
    assert "Open it: https://claude.ai/code/artifact/abc · or locally: `gh api " in body
    assert "reply `the-loop quiz-taken`" in body
    record = store.get(BANNER_ITEM, BANNER_PR)
    assert (record.round, record.artifact) == (1, "https://claude.ai/code/artifact/abc")
    assert record.location.endswith("/quiz/code-quiz.html")


def test_the_authors_tick_marks_the_author_row_and_records_the_attester(banner_world):
    """
    Feature: the code quiz is announced on the pull request, with who has taken it
    Requirement: docs/specs/issue-557/requirements.md#R8.6
    Scenario: The author's tick marks the author row taken
        Given a posted code quiz with its banner
        And a reviewer who already replied
        When an authorized user ticks the box and the gate is evaluated
        Then the gate passes naming who attested
        And the author row names them as taken
        And the reviewer's row is unchanged
    """
    github, ctx, store, _ = banner_world
    quiz.post_quiz_attestation(ctx("entry"))
    store.add(BANNER_ITEM, BANNER_PR, "amy")
    _tick_the_posted_comment(github, "owner")
    result = quiz.quiz_attested(ctx("exit", event={"comments": []}))
    assert result.status == "pass" and result.data["attestedBy"] == "owner"
    assert store.get(BANNER_ITEM, BANNER_PR).author == "owner"
    assert _pr_rows(github) == [
        "> | @owner | author | ✅ taken |",
        "> | @amy | reviewer | ✅ taken |",
    ]


def test_a_new_round_of_the_code_quiz_resets_the_banner_table(banner_world):
    """
    Feature: the code quiz is announced on the pull request, with who has taken it
    Requirement: docs/specs/issue-557/requirements.md#R8.10
    Scenario: A new quiz round resets the table
        Given a code quiz the author and a reviewer have taken
        When review asks for changes and `code-quiz` is entered again
        Then every row says not yet, because nobody has taken the new quiz
    """
    github, ctx, store, spec_dir = banner_world
    quiz.post_quiz_attestation(ctx("entry"))
    store.add(BANNER_ITEM, BANNER_PR, "amy")
    store.set_author(BANNER_ITEM, BANNER_PR, "owner")
    state = WorkItemState.load(spec_dir, "issue-7")
    state.enter("code-quiz")  # the second attempt at the node: round 2
    state.save(spec_dir)
    quiz.post_quiz_attestation(ctx("entry"))
    record = store.get(BANNER_ITEM, BANNER_PR)
    assert (record.round, record.takers, record.author) == (2, (), "")
    assert _pr_rows(github) == [
        "> | @owner | author | ⏳ not yet |",
        "> | @amy | reviewer | ⏳ not yet |",
    ]


def test_a_refused_banner_write_falls_back_and_does_not_block_the_gate(banner_world):
    """
    Feature: the code quiz is announced on the pull request, with who has taken it
    Requirement: docs/specs/issue-557/requirements.md#R9.4
    Scenario: A refused description write falls back and does not block the gate
        Given GitHub refuses to let the-loop edit the pull request description
        When the gate posts its comment, and later the author ticks the box
        Then the entry hook still passes and the gate still passes on the tick
        And the table is kept in one the-loop comment instead
        And the description is unchanged
    """
    github, ctx, store, _ = banner_world
    before = github.pulls[("o", "r", 20)]["body"]
    github.fail_on["update_pull_body"] = http_error(403, "Resource not accessible")
    assert quiz.post_quiz_attestation(ctx("entry")).status == "pass"
    assert github.pulls[("o", "r", 20)]["body"] == before
    comment_id = store.get(BANNER_ITEM, BANNER_PR).comment
    assert (
        "> | @owner | author | ⏳ not yet |"
        in github.banner_comments[comment_id]["body"]
    )
    _tick_the_posted_comment(github, "owner")
    result = quiz.quiz_attested(ctx("exit", event={"comments": []}))
    assert result.status == "pass"
    assert (
        "> | @owner | author | ✅ taken |" in github.banner_comments[comment_id]["body"]
    )
    assert len(github.banner_comments) == 1  # edited in place, not posted again


def test_a_banner_that_cannot_be_refreshed_at_all_never_changes_the_gates_answer(
    banner_world,
):
    """
    Feature: the code quiz is announced on the pull request, with who has taken it
    Requirement: docs/specs/issue-557/requirements.md#R9.4
    Scenario: A banner failure of any kind leaves the gate's result alone
        Given GitHub fails every pull request read
        When the gate posts its comment and then judges an authorized tick
        Then both hooks answer exactly as they would without a banner
    """
    github, ctx, store, _ = banner_world
    github.fail_on["pull_people"] = http_error(502)
    assert quiz.post_quiz_attestation(ctx("entry")).status == "pass"
    _tick_the_posted_comment(github, "owner")
    assert quiz.quiz_attested(ctx("exit", event={"comments": []})).status == "pass"
    assert BANNER_START not in github.pulls[("o", "r", 20)]["body"]


def test_without_a_cli_config_there_is_no_banner_and_the_gate_is_unchanged(
    banner_world,
):
    """
    Feature: the code quiz is announced on the pull request, with who has taken it
    Requirement: docs/specs/issue-557/requirements.md#R9.4
    Scenario: A checkout with no portable record posts the quiz and writes no banner
        Given a hook context that names no portable directory (CI, a bare checkout)
        When the gate posts its comment
        Then the comment is posted and no pull request is read or written for a banner
    """
    github, ctx, _, _ = banner_world
    bare = ctx("entry")
    bare.config = {"authorizedUsers": ["owner"]}
    result = quiz.post_quiz_attestation(bare)
    assert result.status == "pass" and result.data["banners"] == []
    assert "pull_people" not in [name for name, _ in github.calls]


def test_a_round_starts_only_where_the_quiz_comment_was_posted(banner_world):
    """
    Feature: the code quiz is announced on the pull request, with who has taken it
    Requirement: docs/specs/issue-557/requirements.md#R7.8
    Scenario: A pull request whose quiz comment failed to post gets no round and no banner
        Given GitHub refuses the quiz comment on the delivering pull request
        When the gate's entry hook runs
        Then no round is recorded for that pull request, so no reply can be
        And its description is not edited
        And when the comment lands on a later evaluation, the round and the banner follow
    """
    github, ctx, store, _ = banner_world
    before = github.pulls[("o", "r", 20)]["body"]
    github.fail_on["post_comment"] = http_error(502)
    result = quiz.post_quiz_attestation(ctx("entry"))
    assert result.status == "pass" and result.data["banners"] == []
    assert store.get(BANNER_ITEM, BANNER_PR).round == 0
    assert github.pulls[("o", "r", 20)]["body"] == before
    with pytest.raises(ValueError):
        store.add(BANNER_ITEM, BANNER_PR, "amy")

    github.fail_on.clear()
    waiting = quiz.quiz_attested(ctx("exit", event={"comments": []}))
    assert waiting.status == "wait"  # posted again; still needs the author's tick
    assert store.get(BANNER_ITEM, BANNER_PR).round == 1
    assert BANNER_START in github.pulls[("o", "r", 20)]["body"]
