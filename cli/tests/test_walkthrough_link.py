"""`the-loop walkthrough link` (issue-568 T11; R4.3, R7.3, R7.5, R8.3).

The verb records the artifact link in the evidence record and sends the block
to the pull request description. What GitHub is asked is test_walkthrough_prblock's;
here the service is a recorder.
"""

import json

import pytest

from the_loop.cli import main
from the_loop.walkthrough import notes as notes_mod
from the_loop.walkthrough import prblock
from walkthrough_support import commit, make_repo, read_model

SPEC = "docs/specs/issue-1"
PAGE = f"{SPEC}/walkthrough/walkthrough.html"
URL = "https://claude.ai/artifact/AbC123"
BASE = {"app.py": "def f():\n    return 1\n", f"{SPEC}/requirements.md": "# r\n"}
HEAD = {"app.py": "def f():\n    return 2\n"}


class Service:
    """Stands in for the routed call: records what the verb would send."""

    def __init__(self, answer=None):
        self.posts = []
        self.answer = answer or {
            "exitCode": 0,
            "changed": True,
            "messages": [{"level": "info", "text": "Wrote the walkthrough block."}],
        }

    def post(self, path, body):
        self.posts.append((path, body))
        return self.answer

    def routed(self, remote, local):
        return remote(self)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    repo, _, _ = make_repo(tmp_path, BASE, HEAD)
    (repo / SPEC / "work-item-state.json").write_text(
        json.dumps(
            {
                "workItem": "issue-1",
                "pullRequests": [
                    {
                        "ref": "github:octo/repo#7",
                        "number": 7,
                        "repository": "octo/repo",
                        "state": "open",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("THE_LOOP_WORK_ITEM", "github:octo/repo#1")
    return repo


@pytest.fixture
def service(monkeypatch):
    service = Service()
    monkeypatch.setattr(
        "the_loop.commands.walkthrough_cmd.harness_routed", service.routed
    )
    return service


def _build(repo):
    argv = ["walkthrough", "build", "issue-1", "--pr", "7", "--repo", str(repo)]
    argv += ["--base", "main"]
    assert main(argv) == 1
    out = repo / SPEC / "walkthrough"
    data = notes_mod.empty_notes()
    data["briefing"] = {
        "card": "Doubles the result of f.",
        "effort": {"score": 1, "reason": "One line."},
    }
    data["explanations"] = {
        i: {"hash": h, "text": "why"}
        for i, h in notes_mod.required(read_model(out / "pr-7.model.json"))
    }
    (out / "pr-7.notes.json").write_text(json.dumps(data), encoding="utf-8")
    assert main(argv) == 0
    commit(repo, {}, "page")


def _link(repo, *flags):
    return main(["walkthrough", "link", "issue-1", "--repo", str(repo), *flags])


def _evidence(repo):
    return (repo / SPEC / "evidence" / "code-walkthrough.md").read_text("utf-8")


def test_the_link_is_recorded_and_the_block_is_sent(repo, service, capsys):
    """
    Feature: the code walkthrough is linked from the pull request description
    Requirement: docs/specs/issue-568/requirements.md#R7.5, #R4.3
    Scenario: The link verb puts the card, the score and the link at the top of the description
        Given a built walkthrough whose briefing has a card and a score
        When `the-loop walkthrough link` runs with the artifact's address
        Then the address is in the evidence record
        And the block sent for the description holds the link, the card and the score
    """
    _build(repo)
    assert _link(repo, "--url", URL) == 0
    assert f"| `{PAGE}` | {URL} |" in _evidence(repo)
    ((path, body),) = service.posts
    assert path == "/pull-requests/walkthrough-block"
    assert body["ref"] == "github:octo/repo#7"
    assert body["workItem"] == "github:octo/repo#1"
    assert body["block"] == prblock.render(
        number=7,
        page=PAGE,
        url=URL,
        card="Doubles the result of f.",
        effort={"score": 1, "reason": "One line."},
    )
    out = capsys.readouterr().out
    assert "Wrote the walkthrough block." in out and "code-walkthrough.md" in out


def test_without_an_artifact_the_block_names_the_committed_page_only(repo, service):
    """R7.3: a session with no artifact tool still links the page."""
    _build(repo)
    assert _link(repo) == 0
    ((_, body),) = service.posts
    assert "](" not in body["block"] and PAGE in body["block"]
    assert f"| `{PAGE}` | — |" in _evidence(repo)


def test_a_link_on_record_is_kept_by_a_later_run_and_by_a_rebuild(repo, service):
    _build(repo)
    assert _link(repo, "--url", URL) == 0
    commit(repo, {"app.py": "def f():\n    return 3\n"}, "more")
    argv = ["walkthrough", "build", "issue-1", "--pr", "7", "--repo", str(repo)]
    main(argv + ["--base", "main"])
    assert URL in _evidence(repo)
    assert _link(repo) == 0
    assert URL in service.posts[-1][1]["block"]


@pytest.mark.parametrize(
    "url", ["http://claude.ai/x", "https://claude.ai/x?t=1", "javascript:alert(1)"]
)
def test_abuse_a_bad_link_is_refused_and_nothing_is_written_or_sent(
    repo, service, url, capsys
):
    _build(repo)
    before = _evidence(repo)
    assert _link(repo, "--url", url) == 2
    assert _evidence(repo) == before and service.posts == []
    assert "plain https address" in capsys.readouterr().err


def test_a_work_item_with_no_built_walkthrough_is_refused(repo, service, capsys):
    assert _link(repo, "--url", URL) == 2
    assert service.posts == []
    assert "the-loop walkthrough build issue-1" in capsys.readouterr().err


def test_a_description_that_cannot_be_written_is_exit_1_and_the_link_stays_recorded(
    repo, monkeypatch, capsys
):
    _build(repo)
    refused = Service(
        {
            "exitCode": 1,
            "changed": False,
            "messages": [{"level": "error", "text": "left alone"}],
        }
    )
    monkeypatch.setattr(
        "the_loop.commands.walkthrough_cmd.harness_routed", refused.routed
    )
    assert _link(repo, "--url", URL) == 1
    assert URL in _evidence(repo)
    captured = capsys.readouterr()
    assert "left alone" in captured.out + captured.err


def test_a_service_that_cannot_write_it_hands_the_block_back(repo, monkeypatch, capsys):
    """Version skew: a running service older than this CLI has no such route."""
    from the_loop.client import ApiError

    _build(repo)

    def routed(remote, local):
        raise ApiError(404, "Not Found")

    monkeypatch.setattr("the_loop.commands.walkthrough_cmd.harness_routed", routed)
    assert _link(repo, "--url", URL) == 1
    captured = capsys.readouterr()
    assert "Not Found" in captured.err and "the-loop comment" in captured.err
    assert prblock.START in captured.out and URL in captured.out
    assert URL in _evidence(repo)
