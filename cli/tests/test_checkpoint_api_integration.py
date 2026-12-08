"""The ``checkpoint`` verbs over the HTTP API, as MCP tools and through the CLI's
routing (issue-566, T2).

Feature: Save a work item on one machine and resume it on another
Requirement: docs/specs/issue-566/requirements.md — Requirement 10

Each "machine" is a state root, a registry, a tmux double and a dispatcher
(:mod:`checkpoint_machines`); two of them share one ticket and one git remote.
The applications are the real ones. Only the collaborators the verbs would
build from the CLI config are replaced (:mod:`checkpoint_service`).
"""

from __future__ import annotations

import json
import types

import pytest
from checkpoint_fakes import FakeLeaseProvider
from checkpoint_instances import commit_file, git, isolate_git, make_remote
from checkpoint_machines import make_machine, map_origin
from checkpoint_service import audit_of, record_events, serving, wire
from fastapi.testclient import TestClient
from test_mcp_integration import BASE_URL, McpClient

from the_loop import cli
from the_loop.commands import checkpoint as checkpoint_command
from the_loop.core import checkpoint
from the_loop.ownership import STATE_SAVED, STATE_WORKING
from the_loop.runner import SESSION_LIVE

REF = "github:octo/repo#15"
OTHER_REF = "github:octo/repo#16"
BRANCH = "the-loop/issue-15"
OTHER_BRANCH = "the-loop/issue-16"
API = "/api/v1/checkpoint"


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch, tmp_path):
    isolate_git(monkeypatch, tmp_path)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Two machines, ``laptop`` and ``desktop``, on one ticket and one remote."""
    remote = make_remote(tmp_path)
    map_origin(monkeypatch, remote)
    provider = FakeLeaseProvider()
    wiring = wire(monkeypatch)
    return types.SimpleNamespace(
        wiring=wiring,
        provider=provider,
        remote=remote,
        laptop=wiring.add(make_machine(tmp_path, "laptop", remote, provider)),
        desktop=wiring.add(make_machine(tmp_path, "desktop", remote, provider)),
        events=record_events(monkeypatch),
    )


def working(machine, ref=REF, branch=BRANCH):
    """``machine`` works ``ref``: a checkout with unfinished work and a session."""
    work = machine.checkout(branch)
    commit_file(work, "done.py", "print('done')\n", "a commit never pushed")
    (work / "README.md").write_text("seed, changed\n", encoding="utf-8")
    (work / "new.txt").write_text("half an idea\n", encoding="utf-8")
    machine.start(ref, work)
    return work


def lease(machine, ref=REF):
    read = machine.store.read(ref, full=True)
    return read.owner, read.state


def run_cli(monkeypatch, capsys, machine, *argv):
    """``the-loop checkpoint <argv>`` on ``machine``: ``(exit code, stdout)``."""
    monkeypatch.setattr(checkpoint_command, "_cli_config", lambda: machine.config)
    capsys.readouterr()
    code = cli.main(["checkpoint", *argv])
    return code, capsys.readouterr().out


def test_save_and_resume_over_the_http_api_give_the_result_of_the_cli_verbs(
    world, monkeypatch, capsys
):
    """
    Scenario: save and resume over the HTTP API give the result of the CLI verbs
      Given instance "laptop" works the item in a checkout with unfinished work
      When `checkpointSave` is called on the service of "laptop"
      Then the answer is 200 and names the repository, the branch, the pushed
        head, the checkpoint commit and the untracked path that was added
      And the ownership comment says the item is saved by "laptop"
      And the CLI verb, run again there, prints that same result
      When `checkpointShow` is called on the service of "desktop"
      Then it returns the document that `checkpoint show --json` prints there
      When `checkpointResume` is called on the service of "desktop"
      Then the answer is 200 and has one row per session, with a new
        conversation at a checkpoint commit
      And the ownership comment names "desktop" as working
      When `checkpointResume` is called on "laptop" without a take-over
      Then the answer is 409, names the item and the reason, and reports no
        success, and the ownership comment is unchanged
      When it is called again with a take-over
      Then the answer is 200 and says that unpushed work cannot be recovered
      And a request with a ref and `all`, or with neither, is answered 400

    Requirement: R10.1, R10.4, R10.5, R10.6.
    """
    laptop, desktop = world.laptop, world.desktop
    work = working(laptop)
    on_laptop = world.wiring.client(laptop)
    on_desktop = world.wiring.client(desktop)

    # When: save over the API on the laptop.
    response = on_laptop.post(f"{API}/save", json={"workItem": REF, "waitSeconds": 5})

    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["ok"] is True and [one["workItem"] for one in saved["items"]] == [REF]
    [item] = saved["items"]
    head = git(work, "rev-parse", "HEAD")
    assert (item["outcome"], item["instance"]) == ("saved", "laptop")
    [row] = item["checkouts"]
    assert (row["repository"], row["branch"], row["pushedHead"]) == (
        "octo/repo",
        BRANCH,
        head,
    )
    assert row["checkpointCommit"] is True and row["untrackedAdded"] == ["new.txt"]
    assert git(world.remote, "rev-parse", f"refs/heads/{BRANCH}") == head
    assert lease(laptop) == ("laptop", STATE_SAVED)
    assert laptop.registry.find_by_work_item(REF).is_paused
    # The route returns every key the verb's own report has (R10.4).
    assert set(item) == set(checkpoint.SaveReport(REF, "laptop", "saved").to_dict())

    # The CLI verb, on the same state, prints what the API answers.
    again = on_laptop.post(f"{API}/save", json={"workItem": REF}).json()
    code, printed = run_cli(monkeypatch, capsys, laptop, "save", REF)
    assert code == 0 and again["ok"] is True
    assert again["items"][0]["alreadySaved"] is True
    assert printed.rstrip("\n") == checkpoint.render_save(again["items"][0])

    # When: show over the API on the desktop.
    shown = on_desktop.get(API, params={"workItem": REF})
    code, printed = run_cli(monkeypatch, capsys, desktop, "show", REF, "--json")
    assert shown.status_code == 200 and code == 0
    assert shown.json() == json.loads(printed)
    assert shown.json()["lease"]["owner"] == "laptop"
    assert shown.json()["resume"]["decision"] == "proceed"

    # When: resume over the API on the desktop.
    response = on_desktop.post(f"{API}/resume", json={"workItem": REF})

    assert response.status_code == 200, response.text
    [item] = response.json()["items"]
    assert (item["outcome"], item["instance"]) == ("resumed", "desktop")
    assert item["takeOver"] is False and item["previousOwner"] == "laptop"
    [session] = item["sessions"]
    assert session["ref"] == REF and session["action"] == "new"
    assert session["newConversation"] is True
    assert session["headIsCheckpoint"] is True
    assert item["checkouts"][0]["head"] == head
    assert lease(desktop) == ("desktop", STATE_WORKING)
    assert desktop.tmux.session_state(desktop.target(REF)) == SESSION_LIVE

    # When: the laptop asks for it back without a take-over.
    spawned = list(laptop.tmux.spawns)
    refused = on_laptop.post(f"{API}/resume", json={"workItem": REF})

    assert refused.status_code == 409
    body = refused.json()
    assert body["ok"] is False
    [item] = body["items"]
    assert item["workItem"] == REF and item["ok"] is False
    assert item["outcome"] == "refused" and item["reason"] and item["detail"]
    assert "desktop" in item["detail"]
    assert REF in body["detail"] and item["detail"] in body["detail"]
    assert lease(laptop) == ("desktop", STATE_WORKING)
    assert laptop.tmux.spawns == spawned
    # The CLI verb says the same, and exits non-zero.
    code, printed = run_cli(monkeypatch, capsys, laptop, "resume", REF)
    assert code == 1 and printed.rstrip("\n") == checkpoint.render_resume(item)

    # When: with a take-over.
    taken = on_laptop.post(f"{API}/resume", json={"workItem": REF, "takeOver": True})

    assert taken.status_code == 200, taken.text
    [item] = taken.json()["items"]
    assert item["takeOver"] is True and item["unrecoverable"] is True
    assert item["previousOwner"] == "desktop"
    assert lease(laptop) == ("laptop", STATE_WORKING)

    # Usage errors change nothing and are the caller's mistake.
    writes = world.provider.writes
    for verb in ("save", "resume"):
        both = on_laptop.post(f"{API}/{verb}", json={"workItem": REF, "all": True})
        neither = on_laptop.post(f"{API}/{verb}", json={})
        malformed = on_laptop.post(f"{API}/{verb}", json={"workItem": "nope"})
        assert [both.status_code, neither.status_code, malformed.status_code] == [
            400,
            400,
            400,
        ]
    assert on_laptop.get(API, params={"workItem": "nope"}).status_code == 400
    assert (
        on_laptop.post(f"{API}/save", json={"all": True, "waitSeconds": -1}).status_code
        == 422
    )
    assert world.provider.writes == writes


def test_all_over_the_http_api_reports_each_item_and_fails_when_one_does(world):
    """
    Scenario: one failing item under `all` does not stop the rest
      Given "laptop" works two items, and the checkout of one is not on a branch
      When `checkpointSave` is called with `all`
      Then the answer is 409 and has one entry per item
      And the item that could be saved is saved, and says so
      And the other names its checkout and the reason, and is not saved
      And on an instance with no item, `all` is answered 200 with no items

    Requirement: R10.1, R10.5; R1.6, R1.7.
    """
    laptop = world.laptop
    working(laptop)
    other = working(laptop, OTHER_REF, OTHER_BRANCH)
    git(other, "checkout", "-q", "--detach")
    on_laptop = world.wiring.client(laptop)

    response = on_laptop.post(f"{API}/save", json={"all": True})

    assert response.status_code == 409
    body = response.json()
    by_ref = {item["workItem"]: item for item in body["items"]}
    assert sorted(by_ref) == [REF, OTHER_REF] and body["ok"] is False
    assert by_ref[REF]["ok"] is True and by_ref[REF]["outcome"] == "saved"
    failed = by_ref[OTHER_REF]
    assert failed["ok"] is False and failed["outcome"] == "failed"
    [row] = failed["checkouts"]
    assert row["ok"] is False and row["path"] == str(other)
    assert row["reason"] == "not-on-branch" and row["error"]
    assert OTHER_REF in body["detail"] and REF + ":" not in body["detail"]
    assert lease(laptop, REF) == ("laptop", STATE_SAVED)
    assert lease(laptop, OTHER_REF)[1] != STATE_SAVED

    empty = world.wiring.client(world.desktop).post(f"{API}/save", json={"all": True})
    assert empty.status_code == 200 and empty.json() == {"items": [], "ok": True}


def test_a_manager_sends_the_operation_to_the_instance_it_is_for(world, tmp_path):
    """
    Scenario: on a manager, each operation takes the instance to act on
      Given a manager with the members "laptop" and "desktop"
      And "laptop" works the item
      When `checkpointSave` for the item is called on the manager
      Then it runs on "laptop", the instance that holds the item
      When `checkpointResume` is called on the manager with `instance: desktop`
      Then it runs on "desktop"
      When `checkpointResume` is called for "laptop" without a take-over
      Then the manager answers 409 with the member's whole document

    Requirement: R10.8.
    """
    from test_manager_integration import Dispatcher

    laptop, desktop = world.laptop, world.desktop
    work = working(laptop)
    transport = Dispatcher()
    urls = {"laptop": "http://laptop:4114", "desktop": "http://desktop:4114"}
    transport.clients[urls["laptop"]] = world.wiring.client(laptop)
    transport.clients[urls["desktop"]] = world.wiring.client(desktop)
    config = {
        "state": {"root": str(tmp_path / "hq")},
        "service": {"hostIngresses": False},
        "instance": {
            "name": "hq",
            "role": "manager",
            "manager": {
                "instances": [
                    {"name": name, "url": url} for name, url in sorted(urls.items())
                ]
            },
        },
    }
    from the_loop.api.app import create_app

    app = create_app(config)
    app.state.facade.fleet._transport = transport
    manager = TestClient(app)

    saved = manager.post(f"{API}/save", json={"workItem": REF})

    assert saved.status_code == 200, saved.text
    assert saved.json()["items"][0]["instance"] == "laptop"
    assert lease(laptop) == ("laptop", STATE_SAVED)

    shown = manager.get(API, params={"workItem": REF, "instance": "desktop"})
    assert shown.status_code == 200 and shown.json()["instance"] == "desktop"

    resumed = manager.post(
        f"{API}/resume", json={"workItem": REF, "instance": "desktop"}
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["items"][0]["instance"] == "desktop"
    assert lease(desktop) == ("desktop", STATE_WORKING)
    assert (
        git(work, "rev-parse", "HEAD")
        == resumed.json()["items"][0]["checkouts"][0]["head"]
    )

    refused = manager.post(
        f"{API}/resume", json={"workItem": REF, "instance": "laptop"}
    )
    assert refused.status_code == 409
    [item] = refused.json()["items"]
    assert item["workItem"] == REF and item["outcome"] == "refused"
    assert item["instance"] == "laptop" and "desktop" in item["detail"]
    assert lease(desktop) == ("desktop", STATE_WORKING)
    # The audit record of the manager names the member it sent each one to.
    sent = [
        (one["path"], one["instance"], one["status"])
        for one in audit_of(world.events, "api.request")
        if one["instance"] in urls and one["method"] == "POST"
    ]
    assert (f"{API}/resume", "laptop", 409) in sent
    assert (f"{API}/save", "laptop", 200) in sent


def _tool(mcp, name, **arguments):
    """Call one MCP tool: ``(is error, the text of its result)``."""
    result = mcp.request("tools/call", {"name": name, "arguments": arguments})["result"]
    text = "".join(part.get("text", "") for part in result.get("content") or [])
    return bool(result.get("isError")), text


def _document(text):
    """The JSON document a tool result carries, in a result or in an error."""
    return json.loads(text[text.index("{") :])


def test_the_mcp_tools_save_show_and_resume_and_refuse_a_take_over(world):
    """
    Scenario: the MCP tools save, show and resume, and refuse a take-over
      Given instance "laptop" works the item in a checkout with unfinished work
      When the `checkpoint_save` tool is called on "laptop"
      Then the item is saved, and the result names the pushed head
      When the `checkpoint_show` tool is called on "desktop"
      Then it returns the document of `checkpoint show`
      When the `checkpoint_resume` tool is called on "desktop"
      Then the item is resumed there, with one row per session
      And the `checkpoint_resume` tool has no take-over input
      When it is called on "laptop", which no longer holds the item
      Then the call is an error that names the item and the reason
      When it is called there with a take-over argument
      Then the call is refused, and the item is not taken

    Requirement: R10.2, R10.3, R10.4, R10.5; abuse case 9.
    """
    laptop, desktop = world.laptop, world.desktop
    work = working(laptop)
    with (
        TestClient(world.wiring.app(laptop), base_url=BASE_URL) as one,
        TestClient(world.wiring.app(desktop), base_url=BASE_URL) as two,
    ):
        on_laptop, on_desktop = McpClient(one), McpClient(two)
        tools = {
            tool["name"]: tool
            for tool in on_laptop.request("tools/list")["result"]["tools"]
        }
        assert {"checkpoint_save", "checkpoint_resume", "checkpoint_show"} <= set(tools)
        inputs = set(tools["checkpoint_resume"]["inputSchema"]["properties"])
        assert inputs == {"work_item", "all_items", "instance"}
        assert "instance" in tools["checkpoint_save"]["inputSchema"]["properties"]
        assert "instance" in tools["checkpoint_show"]["inputSchema"]["properties"]

        failed, text = _tool(on_laptop, "checkpoint_save", work_item=REF)

        assert not failed, text
        [item] = _document(text)["items"]
        assert item["outcome"] == "saved"
        assert item["checkouts"][0]["pushedHead"] == git(work, "rev-parse", "HEAD")
        assert lease(laptop) == ("laptop", STATE_SAVED)

        failed, text = _tool(on_desktop, "checkpoint_show", work_item=REF)
        assert not failed, text
        assert _document(text) == checkpoint.show_item(REF, config=desktop.config)

        failed, text = _tool(on_desktop, "checkpoint_resume", work_item=REF)
        assert not failed, text
        [item] = _document(text)["items"]
        assert item["outcome"] == "resumed" and len(item["sessions"]) == 1
        assert lease(desktop) == ("desktop", STATE_WORKING)

        # The laptop no longer holds the item: a plain resume fails, and says so.
        failed, text = _tool(on_laptop, "checkpoint_resume", work_item=REF)
        assert failed
        [item] = _document(text)["items"]
        assert item["workItem"] == REF and item["outcome"] == "refused"
        assert "desktop" in item["detail"]

        # A take-over argument is refused before the tool runs.
        asked = len(world.wiring.resumes)
        for name in ("take_over", "takeOver"):
            failed, text = _tool(
                on_laptop, "checkpoint_resume", work_item=REF, **{name: True}
            )
            assert failed and name in text and "checkpoint_resume" in text
        assert len(world.wiring.resumes) == asked
        assert all(not take_over for _ref, take_over in world.wiring.resumes)
        assert lease(laptop) == ("desktop", STATE_WORKING)
        assert laptop.registry.find_by_work_item(REF).is_paused


@pytest.mark.routed
def test_the_cli_verb_runs_through_a_running_service_and_in_process_without_one(
    world, monkeypatch, capsys
):
    """
    Scenario: the CLI verb runs through a running service and in-process without one
      Given instance "laptop" works the item, and its service is running
      When `the-loop checkpoint save` runs on "laptop"
      Then the service ran the verb, and the item is saved
      Given "desktop" resumed the item
      When `save`, `resume` and `show` run on "laptop" through the service
      And the service stops, and the same commands run again
      Then each command prints the same text and exits with the same code on
        both paths: 1 for the refused `save` and `resume`, 0 for `show`
      And a usage error exits 2 on both paths and reaches no service

    Requirement: R10.7.
    """
    laptop, desktop = world.laptop, world.desktop
    working(laptop)

    def run(*argv):
        return run_cli(monkeypatch, capsys, laptop, *argv)

    def served():
        return [
            one["path"]
            for one in audit_of(world.events, "api.request")
            if one["path"].startswith(API)
        ]

    # The same commands, on the same state, on each path. None of them changes
    # anything once "desktop" holds the item, so the two runs can be compared.
    compared = {
        "save": ("save", REF),
        "resume": ("resume", REF),
        "show": ("show", REF),
        "json": ("show", REF, "--json"),
        "usage": ("resume", REF, "--all"),
    }
    with serving(world.wiring, laptop):
        code, printed = run("save", REF, "--wait", "5s")
        assert code == 0 and "saved" in printed
        assert served() == [f"{API}/save"]
        assert lease(laptop) == ("laptop", STATE_SAVED)
        code, again = run("save", "--all")
        assert code == 0 and "already" in again
        assert served() == [f"{API}/save"] * 2

        assert desktop.resume(REF).ok
        through = {name: run(*argv) for name, argv in compared.items()}
        # Each verb went through the service; the usage error never left the CLI.
        assert served()[2:] == [f"{API}/save", f"{API}/resume", API, API]

    count = len(served())
    in_process = {name: run(*argv) for name, argv in compared.items()}

    # With no service nothing more was served, and the verbs still ran.
    assert len(served()) == count
    assert in_process == through
    assert through["save"][0] == 1 and "desktop" in through["save"][1]
    assert through["resume"][0] == 1 and "desktop" in through["resume"][1]
    assert through["show"][0] == 0 and "desktop" in through["show"][1]
    assert json.loads(through["json"][1])["lease"]["owner"] == "desktop"
    assert through["usage"] == (2, "")
    assert lease(laptop) == ("desktop", STATE_WORKING)
