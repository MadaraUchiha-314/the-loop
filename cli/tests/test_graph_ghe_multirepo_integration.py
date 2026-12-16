"""One work item, several repositories, on GitHub Enterprise (issue-576).

On an enterprise host a repository has two spellings — ``acme/api`` and
``ghe.example.com/acme/api`` — and the verbs, the gates and the daemon each used
their own, so each read and wrote a different folder under ``pr-loops/``. Every
scenario here drives the real runtime, verbs and hooks over real git checkouts
with an enterprise host configured and GitHub stubbed.

Requirement ids are docs/specs/issue-576/bugfix.md's.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import pytest

from test_pr_spec_integration import CHAIN, FakeGitHub

from the_loop.control import ControlConfig
from the_loop.core import graphs as core_graphs
from the_loop.graph import prspec
from the_loop.graph.bootstrap import build_runtime
from the_loop.graph.contract import HookContext, WorkItem
from the_loop.graph.hooks.loops import await_inner_loops
from the_loop.graph.hooks.pr_spec import pr_spec_current
from the_loop.graph.hooks.review import _state_pulls
from the_loop.graph.state import LOCK_FILENAME, STATE_FILENAME, WorkItemState
from the_loop.graphlink import GraphLink, GraphLinkConfig
from the_loop.sessions import WorkItemRef

GHE = "ghe.example.com"
ID = "issue-1"
WI_REF = f"github:{GHE}/acme/hub#1"
ORIGIN_PR = f"github:{GHE}/acme/hub#10"
API_PR = f"github:{GHE}/acme/api#20"
SHORT, HOSTED = "acme/api", f"{GHE}/acme/api"
#: The three folders one contributing pull request's state may be in.
SHORT_DIR = "pr-loops/acme__api/pr-20"
HOSTED_DIR = f"pr-loops/{GHE}__acme__api/pr-20"


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _init_repo(path: Path, slug: str, branch: str = "main") -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.invalid")
    _git(path, "config", "user.name", "t")
    _git(path, "remote", "add", "origin", f"https://{GHE}/{slug}.git")
    (path / "README").write_text("x\n")
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "init")
    _git(path, "update-ref", "refs/remotes/origin/main", "HEAD")
    if branch != "main":
        _git(path, "checkout", "-q", "-b", branch)
    return path


@pytest.fixture(autouse=True)
def cli_config(tmp_path, monkeypatch):
    """An enterprise host, one authorized user, nothing from this machine."""
    path = tmp_path / "cli-config.yaml"
    path.write_text(
        f"routing:\n  authorizedUsers: [owner]\n"
        f"integrations:\n  github:\n    host: {GHE}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("THE_LOOP_CLI_CONFIG", str(path))
    for name in ("THE_LOOP_INSTANCE", "THE_LOOP_WORK_ITEM", "GH_HOST"):
        monkeypatch.delenv(name, raising=False)
    return path


@pytest.fixture
def origin(tmp_path) -> Path:
    root = _init_repo(tmp_path / "origin", "acme/hub")
    spec = root / "docs" / "specs" / ID
    spec.mkdir(parents=True)
    for name, text in CHAIN.items():
        (spec / name).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "chain")
    return root


def _spec(origin: Path) -> Path:
    return origin / "docs" / "specs" / ID


def _row(ref: str, **extra: Any) -> Dict[str, Any]:
    """A recorded pull request, its repository spelled as the ref spells it."""
    repo, _, number = ref.partition(":")[2].partition("#")
    return {"ref": ref, "repository": repo, "number": int(number), **extra}


def _outer_state(origin: Path, rows: List[Dict[str, Any]], **extra: Any) -> None:
    data = {"workItem": WI_REF, "currentNode": "", "pullRequests": rows, **extra}
    (_spec(origin) / STATE_FILENAME).write_text(json.dumps(data), encoding="utf-8")


def _inner_state(origin: Path, folder: str, current: str, ref: str = API_PR) -> Path:
    """State laid out as some version wrote it, at ``folder`` under the spec dir."""
    target = _spec(origin) / folder
    target.mkdir(parents=True, exist_ok=True)
    (target / STATE_FILENAME).write_text(
        json.dumps({"workItem": ref, "currentNode": current}), encoding="utf-8"
    )
    return target


def _current(origin: Path, folder: str) -> str:
    return WorkItemState.load(_spec(origin) / folder, ID).current_node


def _tree(origin: Path) -> List[str]:
    root = _spec(origin) / "pr-loops"
    if not root.exists():
        return []
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


def _pr_checkout(tmp_path: Path, origin: Path, slug: str = "acme/api") -> Path:
    """The pull request's checkout, with its PR spec written and committed."""
    checkout = _init_repo(tmp_path / "pr", slug, branch="feature")
    target = checkout / "docs" / "specs" / f"acme__hub__{ID}" / "pr-20"
    target.mkdir(parents=True)
    digest = prspec.chain_digest(_spec(origin))
    bodies = {
        "requirements.md": "## Requirements\n\n### The API part [wi:R1]\n\nDelivers [wi:R1.1].\n",
        "design.md": (
            "<!-- cite like [wi:R2], [wi:design#<slug>],\n     or [wi:TP-T2] -->\n\n"
            "## Design\n\nAs [wi:design#security-design].\n"
        ),
        "testing-plan.md": (
            "## Test matrix\n\n| # | Type | Applies? | Scope | Where |\n|---|---|---|---|---|\n"
            "| P1 | Unit | yes | proves [wi:TP-T1] | pytest |\n"
        ),
        "tasks.md": "## Tasks\n\n- [ ] 1. Build the API part [wi:task-1]\n",
    }
    for name, kind in prspec.PR_SPEC_FILES:
        (target / name).write_text(
            f'---\ntype: {kind}\nworkItem: "{WI_REF}"\npullRequest: "{API_PR}"\n'
            f'sourceRevision: "{_git(origin, "rev-parse", "HEAD")}"\n'
            f'chainDigest: "{digest}"\n---\n\n# PR spec\n\n'
            f"## Context\n\nOne part of {WI_REF}.\n\n{bodies[name]}",
            encoding="utf-8",
        )
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "pr spec")
    return checkout


def _record(origin: Path, checkout: Path, pr_repo: str) -> Dict[str, Any]:
    return core_graphs.pr_spec(
        str(origin), ID, 20, str(checkout), pr_repo=pr_repo, client=FakeGitHub()
    )


def _advance(origin: Path, pr: int, pr_repo: str = "") -> Dict[str, Any]:
    return core_graphs.advance(str(origin), ID, pr=pr, pr_repo=pr_repo)


def _link() -> GraphLink:
    return GraphLink(
        GraphLinkConfig(enabled=True), control=ControlConfig(enabled=False)
    )


def _outer_ctx(origin: Path) -> HookContext:
    return HookContext(
        work_item=WorkItem(ref=WI_REF, id=ID, spec_dir=_spec(origin)),
        node={"id": "implementation"},
        boundary="exit",
        repo=origin,
        config=dict(build_runtime(origin).config),
    )


# -- the three reported defects ------------------------------------------------


def test_a_pr_spec_recorded_with_the_host_spelling_is_found_by_its_gate(
    origin, tmp_path
):
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: a PR spec recorded with the host spelling is found by its gate
        Given a work item on ghe.example.com delivered by acme/hub#10 and acme/api#20
        And the acme/api pull request's inner loop is at `pr-spec`
        When `graph pr-spec` runs with --pr-repo ghe.example.com/acme/api
        Then the pull request is read as acme/api and its PR spec is recorded
        And the record is under pr-loops/acme__api/pr-20/
        And advancing the loop with either spelling passes `pr-spec`
    Requirement: docs/specs/issue-576/bugfix.md 1.2, 1.3, 1.4, 4.5
    """
    _outer_state(origin, [_row(ORIGIN_PR), _row(API_PR)])
    blocked = _advance(origin, 20, HOSTED)
    assert (blocked["node"], blocked["status"]) == ("pr-spec", "block")

    result = _record(origin, _pr_checkout(tmp_path, origin), HOSTED)
    assert result["recorded"], result["findings"]
    assert result["pullRequest"] == API_PR
    assert (_spec(origin) / SHORT_DIR / "pr-spec.json").is_file()

    assert _advance(origin, 20, SHORT)["status"] == "pass"
    assert _current(origin, SHORT_DIR) == "implementation"
    assert not (_spec(origin) / HOSTED_DIR).exists()


def test_a_pr_spec_recorded_with_the_short_spelling_is_found_by_its_gate(
    origin, tmp_path
):
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: a PR spec recorded with the short spelling is found by its gate
        Given the daemon started the acme/api pull request's inner loop from its ref
        When the PR spec is recorded with --pr-repo acme/api
        Then the daemon's next advance of that pull request passes `pr-spec`
      Scenario: the command a gate message prints succeeds as printed
        Given the gate blocks naming the command that records the PR spec
        When that command's --pr-repo value is used as printed
        Then the PR spec is recorded
    Requirement: docs/specs/issue-576/bugfix.md 1.2, 1.4, 1.7
    """
    _outer_state(origin, [_row(ORIGIN_PR), _row(API_PR)])
    wi, pr = WorkItemRef.parse(WI_REF), WorkItemRef.parse(API_PR)
    _link().on_pr_spawn(wi, pr, str(origin), session_id="s-1", runner="tmux")
    assert _current(origin, SHORT_DIR) == "pr-spec"

    blocked = _advance(origin, 20, HOSTED)
    printed = re.search(r"--pr-repo (\S+)", " ".join(blocked["messages"]))
    assert printed and printed.group(1) == SHORT

    result = _record(origin, _pr_checkout(tmp_path, origin), printed.group(1))
    assert result["recorded"], result["findings"]
    assert _advance(origin, 20, HOSTED)["status"] == "pass"
    assert {path.split("/")[0] for path in _tree(origin)} == {"acme__api"}
    assert (_spec(origin) / SHORT_DIR / "pr-spec.json").is_file()


@pytest.mark.parametrize("named", ["", "acme/hub", f"{GHE}/acme/hub"])
def test_the_origins_pull_request_named_with_pr_repo_uses_the_origins_state(
    origin, named
):
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: the origin's pull request named with --pr-repo uses the origin's state
        Given the origin pull request's inner loop under pr-loops/pr-10/
        When a graph verb names it with no --pr-repo, the short one or the host one
        Then it reads and writes pr-loops/pr-10/ and creates no second state file
    Requirement: docs/specs/issue-576/bugfix.md 1.5, 4.3
    """
    _outer_state(origin, [_row(ORIGIN_PR, self=True)])
    _inner_state(origin, "pr-loops/pr-10", "implementation", ORIGIN_PR)

    shown = core_graphs.check(str(origin), ID, pr=10, pr_repo=named)
    assert "pr-loops/pr-10" in json.dumps(shown)
    _advance(origin, 10, named)
    assert _tree(origin)[0] == "pr-10"
    assert all(path.startswith("pr-10") for path in _tree(origin))


def test_a_declared_repository_is_matched_to_a_loop_the_daemon_started(origin):
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: a declared repository is matched to a loop the daemon started
        Given `graph repos` declared ghe.example.com/acme/api
        And the daemon started acme/api#20's inner loop from its host-qualified ref
        When the outer implementation gate runs
        Then it waits for that one loop and reports no repository without a loop
        And it passes once the pull request merges
    Requirement: docs/specs/issue-576/bugfix.md 1.6
    """
    _outer_state(origin, [_row(API_PR)])
    declared = core_graphs.repos(str(origin), ID, repositories=[HOSTED])
    assert declared["declared"] == [SHORT]

    wi, pr = WorkItemRef.parse(WI_REF), WorkItemRef.parse(API_PR)
    _link().on_pr_spawn(wi, pr, str(origin), session_id="s-1", runner="tmux")
    held = await_inner_loops(_outer_ctx(origin))
    assert held.status == "wait"
    assert held.data["missing_repos"] == []
    assert held.data["pending"] == ["acme__api/pr-20"]

    _link().on_pr_close(wi, pr, str(origin), merged=True)
    assert await_inner_loops(_outer_ctx(origin)).status == "pass"


@pytest.mark.parametrize("pr_repo", [SHORT, HOSTED])
def test_every_graph_verb_reaches_the_same_folder_for_both_spellings(
    origin, pr_repo, monkeypatch
):
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: every graph verb reaches the same folder for both spellings
        Given no inner loop for acme/api#20
        When skip, advance, check, force and complete run with one spelling
        Then every one of them reads and writes pr-loops/acme__api/pr-20/
      Scenario: graph skip on a pull request posts its audit comment without --ref
        When `graph skip --pr 20 --pr-repo …` runs with no --ref
        Then the comment is addressed to the pull request, not to a bare id
    Requirement: docs/specs/issue-576/bugfix.md 1.2, 4.4
    """
    posted: List[Dict[str, Any]] = []

    class Tracker:
        def call(self, operation: str, **kw: Any) -> None:
            posted.append({"operation": operation, **kw})

    monkeypatch.setattr(
        "the_loop.graph.integrations.integration_for", lambda ref, config: Tracker()
    )
    _outer_state(origin, [_row(ORIGIN_PR), _row(API_PR)])
    skipped = core_graphs.skip(
        str(origin), ID, ["pr-spec"], "not needed", pr=20, pr_repo=pr_repo
    )
    assert skipped["declared"] == ["pr-spec"] and skipped["warnings"] == []
    assert [(c["operation"], c["ref"]) for c in posted] == [("add-comment", API_PR)]
    assert "pr-spec" in posted[0]["body"] and "not needed" in posted[0]["body"]

    _advance(origin, 20, pr_repo)
    shown = core_graphs.check(str(origin), ID, pr=20, pr_repo=pr_repo)
    assert SHORT_DIR in json.dumps(shown)
    core_graphs.force(
        str(origin), ID, "self-review", "test", actor="owner", pr=20, pr_repo=pr_repo
    )
    assert _current(origin, SHORT_DIR) == "self-review"
    done = core_graphs.complete(str(origin), ID, pr=20, pr_repo=pr_repo)
    assert done["reason"] != "not-started"
    assert {path.split("/")[0] for path in _tree(origin)} == {"acme__api"}


def test_the_work_item_review_names_the_right_repository_for_a_host_folder(origin):
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: the work-item review names the right repository for a host-qualified folder
        Given inner-loop folders in the unqualified, short and host-qualified layouts
        When the review's pull-request scope is read off pr-loops/
        Then each is named as a pull request on the work item's own host
    Requirement: docs/specs/issue-576/bugfix.md 1.2
    """
    _inner_state(origin, "pr-loops/pr-10", "complete", ORIGIN_PR)
    _inner_state(origin, "pr-loops/acme__web/pr-30", "complete")
    _inner_state(origin, HOSTED_DIR, "complete")
    assert sorted(_state_pulls(_outer_ctx(origin))) == sorted(
        [ORIGIN_PR, API_PR, f"github:{GHE}/acme/web#30"]
    )


# -- the smaller defects -------------------------------------------------------


def test_graph_complete_on_a_loop_that_has_not_started_writes_nothing(origin):
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: graph complete on a loop that has not started writes nothing
        Given no inner loop for acme/api#20
        When `graph complete --pr 20 --pr-repo acme/api` runs
        Then it is refused, naming `graph advance`
        And no folder, state file or lock file exists afterwards
    Requirement: docs/specs/issue-576/bugfix.md 4.1
    """
    _outer_state(origin, [_row(ORIGIN_PR), _row(API_PR)])
    refused = core_graphs.complete(str(origin), ID, pr=20, pr_repo=SHORT)
    assert (refused["status"], refused["reason"]) == ("refused", "not-started")
    assert "graph advance" in " ".join(refused["messages"])
    assert _tree(origin) == []
    assert not list(_spec(origin).rglob(f"pr-loops/**/{LOCK_FILENAME}"))


def test_a_citation_inside_the_templates_comment_is_not_read():
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: a citation inside the template's comment is not read
        Given a PR-spec file that still holds the template's guidance comment
        When its citations are collected
        Then the comment's example citation is not one of them
        And a citation after the comment, on the same line or a later one, is
    Requirement: docs/specs/issue-576/bugfix.md 4.5
    """
    text = (
        "<!-- each line comes from: [wi:R2], [wi:design#<slug>],\n"
        "     [wi:TP-T2] -->\n\nDelivers [wi:R1.1]. <!-- [wi:R9] --> And [wi:R1].\n"
        "```\n<!-- not a comment in a fence\n```\n[wi:task-1]\n"
    )
    assert prspec.citation_tokens(text) == ["R1.1", "R1", "task-1"]


# -- state an earlier version wrote (T10) --------------------------------------


def test_legacy_state_under_a_host_qualified_folder_is_still_used(origin, tmp_path):
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: state written by 21.2.1 under a host-qualified folder is still used
        Given inner-loop state for acme/api#20 under the host-qualified folder
        When the PR spec is recorded and the loop advanced, with either spelling
        Then the record and the pointer are written in that same folder
        And no path that existed before is moved or removed
    Requirement: docs/specs/issue-576/bugfix.md 2.1, 2.4
    """
    _outer_state(origin, [_row(ORIGIN_PR), _row(API_PR)])
    _inner_state(origin, HOSTED_DIR, "pr-spec")
    before = _tree(origin)

    result = _record(origin, _pr_checkout(tmp_path, origin), SHORT)
    assert result["recorded"], result["findings"]
    assert _advance(origin, 20, HOSTED)["status"] == "pass"

    assert _current(origin, HOSTED_DIR) == "implementation"
    after = _tree(origin)
    assert set(before) <= set(after)
    assert set(after) - set(before) == {f"{GHE}__acme__api/pr-20/pr-spec.json"}


def test_legacy_pr_spec_record_under_the_other_folder_is_found(origin, tmp_path):
    """The reporter's own layout: the record under the short folder (the only
    spelling `graph pr-spec` accepted), the loop under the host-qualified one."""
    _outer_state(origin, [_row(ORIGIN_PR), _row(API_PR)])
    _inner_state(origin, HOSTED_DIR, "pr-spec")
    assert _record(origin, _pr_checkout(tmp_path, origin), SHORT)["recorded"]
    hosted = _spec(origin) / HOSTED_DIR / "pr-spec.json"
    short = _spec(origin) / SHORT_DIR / "pr-spec.json"
    short.parent.mkdir(parents=True)
    hosted.rename(short)

    assert _advance(origin, 20, HOSTED)["status"] == "pass"
    assert _current(origin, HOSTED_DIR) == "implementation"


def test_legacy_two_folders_for_one_pull_request_hold_the_gate_and_are_named(origin):
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: two folders for one pull request hold the gate and are both named
        Given state for acme/api#20 under the short and the host-qualified folder
        And only the short one is finished
        When the outer implementation gate runs
        Then it waits for ONE inner loop and names both folders
        And it passes once both are finished
    Requirement: docs/specs/issue-576/bugfix.md 2.2, 2.3
    """
    _outer_state(origin, [_row(API_PR)], repos=[SHORT])
    _inner_state(origin, SHORT_DIR, "complete")
    stray = _inner_state(origin, HOSTED_DIR, "implementation")

    held = await_inner_loops(_outer_ctx(origin))
    assert held.status == "wait"
    assert held.data["inner_loops"] == 1 and held.data["missing_repos"] == []
    text = held.messages[0].text
    assert "waiting for 1 inner loop(s)" in text
    assert "acme__api/pr-20" in text and f"{GHE}__acme__api/pr-20" in text
    assert "the same pull request" in text

    _inner_state(origin, HOSTED_DIR, "complete")
    assert await_inner_loops(_outer_ctx(origin)).status == "pass"
    assert stray.is_dir()


def test_legacy_origin_folder_from_pr_repo_is_the_origins_loop(origin):
    """The stray second state file 21.2.1 made for `--pr-repo <origin>`: one loop
    with pr-loops/pr-10/, and it satisfies the origin's declaration."""
    _outer_state(origin, [_row(ORIGIN_PR)], repos=["acme/hub"])
    _inner_state(origin, "pr-loops/pr-10", "complete", ORIGIN_PR)
    _inner_state(origin, "pr-loops/acme__hub/pr-10", "pr-spec", ORIGIN_PR)

    held = await_inner_loops(_outer_ctx(origin))
    assert held.status == "wait" and held.data["inner_loops"] == 1
    assert held.data["pending"] == ["pr-10"]
    assert "pr-10 and acme__hub/pr-10" in held.messages[0].text


# -- abuse cases (bugfix.md § Security considerations) -------------------------


def test_abuse_a1_a_repository_on_another_host_is_refused_and_nothing_is_written(
    origin, tmp_path
):
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: a repository on another host is refused and nothing is written
        Given a repository name whose host is not this deployment's
        When a graph verb, `graph pr-spec`, `graph repos` or the daemon is given it
        Then each refuses it, naming the value
        And no folder is created under pr-loops/
    Requirement: docs/specs/issue-576/bugfix.md A1
    """
    foreign = "evil.example/acme/api"
    _outer_state(origin, [_row(ORIGIN_PR), _row(API_PR)])
    for call in (
        lambda: _advance(origin, 20, foreign),
        lambda: core_graphs.complete(str(origin), ID, pr=20, pr_repo=foreign),
        lambda: core_graphs.check(str(origin), ID, pr=20, pr_repo=foreign),
        lambda: _record(origin, tmp_path / "nowhere", foreign),
    ):
        with pytest.raises(ValueError, match="evil.example"):
            call()
    rejected = core_graphs.repos(str(origin), ID, repositories=[foreign])
    assert rejected["declared"] == [] and rejected["rejected"]

    # github.com is another host here too, and a ref on it writes no host.
    wi = WorkItemRef.parse(WI_REF)
    for other in ("github:evil.example/acme/api#20", "github:acme/api#20"):
        pr = WorkItemRef.parse(other)
        _link().on_pr_spawn(wi, pr, str(origin), session_id="s-1", runner="tmux")
        assert _tree(origin) == []


def test_abuse_a1_the_gate_does_not_address_a_pull_request_on_another_host(origin):
    """A recorded row whose repository names another host is not read as the
    same repository here: the gate blocks on it rather than finding a record."""
    foreign = "github:evil.example/acme/api#20"
    _outer_state(origin, [_row(ORIGIN_PR), _row(foreign)])
    _inner_state(origin, SHORT_DIR, "implementation")
    (_spec(origin) / SHORT_DIR / "pr-spec.json").write_text("{}", encoding="utf-8")

    result = pr_spec_current(_outer_ctx(origin))
    assert result.status == "block"
    assert "not a usable name" in " ".join(m.text for m in result.messages)


@pytest.mark.parametrize("other", ["implementation", None])
def test_abuse_a5_an_unfinished_or_corrupt_second_folder_holds_the_gate(origin, other):
    """A5: a finished folder never outvotes an unfinished or unreadable one."""
    _outer_state(origin, [_row(API_PR)])
    _inner_state(origin, SHORT_DIR, "complete")
    hosted = _inner_state(origin, HOSTED_DIR, other or "complete")
    if other is None:
        (hosted / STATE_FILENAME).write_text("{not json", encoding="utf-8")
    assert await_inner_loops(_outer_ctx(origin)).status == "wait"


def test_one_pull_request_in_the_origin_repository_needs_no_pr_spec(origin, tmp_path):
    """
    Feature: one repository name on GitHub Enterprise
      Scenario: one pull request in the origin repository needs no PR spec
        Given a work item on ghe.example.com delivered by acme/hub#10 only
        And its recorded row spells the repository with the host
        When the `pr-spec-current` gate runs, and when `graph pr-spec` runs
        Then both read it as a single-PR work item, which needs no PR spec
      Scenario: a row on another host never relaxes the requirement
        Given the one recorded row names a repository on another host
        Then the gate does not read the work item as single-PR
    Requirement: docs/specs/issue-576/bugfix.md 1.5, A1
    """
    _outer_state(origin, [_row(ORIGIN_PR)])
    assert pr_spec_current(_outer_ctx(origin)).data["prSpec"] == "not-required"

    checkout = _init_repo(tmp_path / "pr", "acme/hub", branch="feature")
    result = core_graphs.pr_spec(
        str(origin), ID, 10, str(checkout), client=FakeGitHub()
    )
    assert result["recorded"] and result["record"]["reason"] == "single-pr"

    _outer_state(origin, [_row("github:evil.example/acme/hub#10")])
    assert pr_spec_current(_outer_ctx(origin)).status == "block"
