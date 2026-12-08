"""The session verbs and `sessions list` on a saved or stood-down item (issue-566).

A work item this instance saved, or stood down from, is silent here until
``checkpoint resume`` runs on this instance. The operator verbs that would make
its session act again — ``resume``, ``start``, ``restart``, ``reply`` — refuse
and name that verb; ``pause``, ``stop`` and ``cleanup`` do not, because they are
how an operator removes such an item's sessions. ``sessions list`` says which
items are held, and why.

Spec: docs/specs/issue-566/requirements.md R5.4, R5.5, R7.6 · design.md § CLI
"Existing verbs" · tasks.md task 12.
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from the_loop import ownership_local
from the_loop.api.facade import CoreFacade
from the_loop.api.routes import API_PREFIX, build_router
from the_loop.cli_config import ConfigHolder
from the_loop.control import PAUSE, RESUME, START
from the_loop.core import sessions as core_sessions
from the_loop.runner import TmuxResult
from the_loop.sessions.registry import Session, SessionRegistry
from the_loop.state import layout_from_config
from the_loop.workitem import WorkItemRef

REF = "github:octo/repo#15"
OTHER = "github:octo/repo#16"
PR_REF = "github:octo/repo#17"
SAVED_AT = "2026-12-07T18:02:11Z"
WAY_BACK = f"the-loop checkpoint resume {REF}"


@pytest.fixture
def config(tmp_path, monkeypatch):
    env_file = tmp_path / "the-loop.env"
    env_file.write_text("HTTPS_PROXY=http://proxy\n", encoding="utf-8")
    monkeypatch.setattr(
        core_sessions.cli_config,
        "default_cli_config_path",
        lambda: tmp_path / "cli-config.yaml",
    )
    return {
        "state": {"root": str(tmp_path / ".the-loop")},
        "instance": {"name": "laptop"},
        "env": {"file": str(env_file), "sessionPassthrough": ["HTTPS_PROXY"]},
    }


@pytest.fixture
def registry(config):
    return SessionRegistry(layout_from_config(config).local_dir)


def register(registry, ref=REF):
    item = WorkItemRef.parse(ref)
    return registry.register(
        Session(
            work_item=item,
            harness="claude",
            harness_session_id=f"0f1c2d3e-0000-4000-8000-0000000000{item.number}",
            cwd="/work",
            tmux_target=f"loop-{item.slug}",
        )
    )


def save(registry, ref=REF):
    """What ``checkpoint save`` leaves: the standing, and the sessions paused."""
    ownership_local.mark_saved(registry, ref, owner="laptop", now=SAVED_AT)
    registry.pause(WorkItemRef.parse(ref))


def stand_down(registry, ref=REF, owner="desktop"):
    ownership_local.mark_stood_down(registry, ref, owner=owner, now=SAVED_AT)
    registry.pause(WorkItemRef.parse(ref))


HOLDS = {"saved": save, "stood-down": stand_down}
REASONS = {"saved": SAVED_AT, "stood-down": "desktop"}


class Runner:
    """A tmux double: every pane is live and comes back on the declared values."""

    def __init__(self, *args, **kwargs):
        self.respawned = []
        self.delivered = []

    def live_pane_pids(self, target):
        return [1]

    def live_pane_pids_by_session(self):
        return {}

    def respawn_in(self, target, adapter, prompt, cwd, session_id, work_item=""):
        self.respawned.append(target)
        return TmuxResult(ok=True, exit_code=0)

    def survived(self, target, delay):
        return True

    def deliver(self, session, prompt, timeout=None):
        self.delivered.append(session.work_item.ref)
        return TmuxResult(ok=True)


@pytest.fixture
def runner(monkeypatch):
    double = Runner()
    monkeypatch.setattr(core_sessions, "TmuxRunner", lambda *a, **k: double)
    monkeypatch.setattr(
        core_sessions.envstate,
        "environ_matches_declared",
        lambda declared, pid: ("fresh", []),
    )
    return double


@pytest.fixture
def no_dispatcher(monkeypatch):
    """A refused verb must not get as far as building the daemon's dispatcher."""

    def fail(*args, **kwargs):
        raise AssertionError("a refused verb built a dispatcher")

    monkeypatch.setattr(core_sessions, "_dispatcher_for", fail)


def control(config, verb, ref=REF):
    return core_sessions.control_session(ref, verb, comment=False, config=config)


def restart(config, **kwargs):
    return core_sessions.restart_sessions(config=config, **kwargs)


def record_bytes(registry, ref=REF):
    slug = WorkItemRef.parse(ref).slug
    return (registry.root / f"{slug}.json").read_bytes()


# -- resume, start ---------------------------------------------------------------


@pytest.mark.parametrize("standing", ["saved", "stood-down"])
@pytest.mark.parametrize("verb", [RESUME, START])
def test_resume_and_start_refuse_a_held_item(
    config, registry, no_dispatcher, standing, verb
):
    register(registry)
    HOLDS[standing](registry)
    before = record_bytes(registry)

    with pytest.raises(core_sessions.OwnershipRefusal) as refusal:
        control(config, verb)

    message = str(refusal.value)
    assert WAY_BACK in message
    assert REASONS[standing] in message
    assert refusal.value.standing == standing
    # A ValueError: the API answers 400 and the CLI exits non-zero.
    assert isinstance(refusal.value, ValueError)
    assert record_bytes(registry) == before
    assert registry.find_by_work_item(WorkItemRef.parse(REF)).is_paused
    assert core_sessions._control_store(config).get(WorkItemRef.parse(REF)) is None


def test_start_refuses_a_held_item_that_has_no_session_left(
    config, registry, no_dispatcher
):
    """Closing a saved item's sessions does not hand the item back (R7.7)."""
    ownership_local.mark_stood_down(registry, REF, owner="desktop", now=SAVED_AT)
    with pytest.raises(core_sessions.OwnershipRefusal, match="desktop"):
        control(config, START)
    assert registry.find_by_work_item(WorkItemRef.parse(REF)) is None


def test_a_refused_verb_is_recorded_as_rejected(config, registry, monkeypatch):
    register(registry)
    save(registry)
    events = []
    monkeypatch.setattr(
        core_sessions.eventlog,
        "emit",
        lambda event, level="info", **fields: events.append((event, fields)),
    )
    with pytest.raises(core_sessions.OwnershipRefusal):
        control(config, RESUME)
    assert [(name, fields["reason"]) for name, fields in events] == [
        ("control.rejected", "saved")
    ]


def test_a_pull_request_ref_is_held_with_its_work_item(config, registry, no_dispatcher):
    register(registry)
    registry.save_endpoint(
        REF,
        Session(
            work_item=WorkItemRef.parse(PR_REF),
            harness="claude",
            harness_session_id="conv-17",
            cwd="/work",
            tmux_target="loop-pr-17",
        ),
    )
    save(registry)
    with pytest.raises(core_sessions.OwnershipRefusal, match="checkpoint resume"):
        control(config, RESUME, ref=PR_REF)


@pytest.mark.parametrize("standing", ["saved", "stood-down"])
def test_pause_is_not_refused_for_a_held_item(config, registry, standing):
    """Pause answers a held item as it answers any item that is already paused."""
    register(registry)
    register(registry, OTHER)
    registry.pause(WorkItemRef.parse(OTHER))
    HOLDS[standing](registry)

    held = control(config, PAUSE)
    plain = control(config, PAUSE, ref=OTHER)

    assert (held["effect"], held["exitCode"]) == (plain["effect"], plain["exitCode"])
    assert WAY_BACK not in held["output"]
    assert ownership_local.standing(registry, REF) == standing
    assert registry.find_by_work_item(WorkItemRef.parse(REF)).is_paused


@pytest.mark.parametrize("verb", ["stop", "cleanup"])
def test_stop_and_cleanup_still_reach_a_held_item(config, registry, monkeypatch, verb):
    register(registry)
    save(registry)
    reached = []

    def apply(verb, work_item, *args):
        reached.append((verb, work_item.ref))
        return ("done", 0)

    monkeypatch.setattr(core_sessions, "_apply", apply)
    assert control(config, verb)["exitCode"] == 0
    assert reached == [(verb, REF)]


# -- reply -----------------------------------------------------------------------


@pytest.mark.parametrize("standing", ["saved", "stood-down"])
def test_reply_refuses_a_held_item_and_delivers_nothing(
    config, registry, runner, standing
):
    register(registry)
    HOLDS[standing](registry)
    with pytest.raises(core_sessions.OwnershipRefusal) as refusal:
        core_sessions.reply_session(REF, "Use OAuth.", comment=False, config=config)
    assert WAY_BACK in str(refusal.value)
    assert REASONS[standing] in str(refusal.value)
    assert runner.delivered == []


def test_reply_names_the_hold_even_when_the_session_was_not_paused(
    config, registry, runner
):
    """The standing decides, not the pause that normally comes with it."""
    register(registry)
    ownership_local.mark_saved(registry, REF, owner="laptop", now=SAVED_AT)
    with pytest.raises(core_sessions.OwnershipRefusal):
        core_sessions.reply_session(REF, "Use OAuth.", comment=False, config=config)
    assert runner.delivered == []


# -- restart ---------------------------------------------------------------------


@pytest.mark.parametrize("standing", ["saved", "stood-down"])
def test_restart_refuses_a_named_held_item(config, registry, runner, standing):
    register(registry)
    HOLDS[standing](registry)
    result = restart(config, refs=[REF])
    assert result["exitCode"] == 1
    (row,) = result["sessions"]
    assert row["outcome"] == "refused"
    assert WAY_BACK in row["detail"] and REASONS[standing] in row["detail"]
    assert runner.respawned == []
    text = "\n".join(m["text"] for m in result["messages"])
    assert WAY_BACK in text


def test_restart_all_skips_held_items_and_restarts_the_rest(config, registry, runner):
    register(registry)
    register(registry, OTHER)
    save(registry)
    result = restart(config, all_sessions=True)
    rows = {row["ref"]: row for row in result["sessions"]}
    assert rows[REF]["outcome"] == "skipped"
    assert WAY_BACK in rows[REF]["detail"] and SAVED_AT in rows[REF]["detail"]
    assert rows[OTHER]["outcome"] == "restarted"
    assert result["exitCode"] == 0
    assert runner.respawned == [f"loop-{WorkItemRef.parse(OTHER).slug}"]


def test_restart_all_skips_a_held_item_whose_session_still_runs(
    config, registry, runner
):
    register(registry)
    ownership_local.mark_stood_down(registry, REF, owner="desktop", now=SAVED_AT)
    result = restart(config, all_sessions=True)
    (row,) = result["sessions"]
    assert row["outcome"] == "skipped" and "desktop" in row["detail"]
    assert runner.respawned == []
    assert result["exitCode"] == 0


def test_restart_dry_run_says_a_named_held_item_would_be_refused(
    config, registry, runner
):
    register(registry)
    save(registry)
    result = restart(config, refs=[REF], dry_run=True)
    assert result["sessions"][0]["outcome"] == "refused"
    assert result["exitCode"] == 1


# -- unchanged for every other item ----------------------------------------------


@pytest.mark.parametrize("standing", ["unknown", "owner"])
def test_resume_is_unchanged_for_an_item_that_is_not_held(config, registry, standing):
    register(registry)
    if standing == "owner":
        ownership_local.mark_owner(registry, REF, owner="laptop")
    registry.pause(WorkItemRef.parse(REF))
    result = control(config, RESUME)
    assert (result["effect"], result["exitCode"]) == ("resumed", 0)
    assert [m["text"] for m in result["messages"]] == [f"resumed session for {REF}"]
    assert not registry.find_by_work_item(WorkItemRef.parse(REF)).is_paused
    recorded = core_sessions._control_store(config).get(WorkItemRef.parse(REF))
    assert recorded is not None and recorded.command == RESUME


@pytest.mark.parametrize("standing", ["unknown", "owner"])
def test_restart_is_unchanged_for_an_item_that_is_not_held(
    config, registry, runner, standing
):
    register(registry)
    if standing == "owner":
        ownership_local.mark_owner(registry, REF, owner="laptop")
    for selection in ({"refs": [REF]}, {"all_sessions": True}):
        result = restart(config, **selection)
        assert result["exitCode"] == 0
        assert result["sessions"] == [
            {
                "ref": REF,
                "tmuxTarget": f"loop-{WorkItemRef.parse(REF).slug}",
                "outcome": "restarted",
                "detail": "",
                "stale": [],
            }
        ]
    assert len(runner.respawned) == 2


def test_reply_is_unchanged_for_an_item_that_is_not_held(config, registry, runner):
    register(registry)
    ownership_local.mark_owner(registry, REF, owner="laptop")
    result = core_sessions.reply_session(
        REF, "Use OAuth.", comment=False, config=config
    )
    assert result["delivered"] is True
    assert runner.delivered == [REF]


# -- sessions list ---------------------------------------------------------------


def test_list_reports_a_saved_item_with_the_time_of_the_save(config, registry):
    register(registry)
    save(registry)
    (row,) = core_sessions.list_sessions(config=config)
    assert row["ownership"] == {
        "standing": "saved",
        "owner": "laptop",
        "since": SAVED_AT,
    }


def test_list_reports_a_stood_down_item_with_its_owner(config, registry):
    register(registry)
    stand_down(registry)
    (row,) = core_sessions.list_sessions(config=config)
    assert row["ownership"] == {
        "standing": "stood-down",
        "owner": "desktop",
        "since": SAVED_AT,
    }
    assert core_sessions.get_session(REF, config=config)["ownership"]["owner"] == (
        "desktop"
    )


@pytest.mark.parametrize("standing", ["unknown", "owner"])
def test_list_adds_nothing_for_an_item_that_is_not_held(config, registry, standing):
    register(registry)
    if standing == "owner":
        ownership_local.mark_owner(registry, REF, owner="laptop")
    (row,) = core_sessions.list_sessions(config=config)
    assert "ownership" not in row


def run_cli(argv):
    from the_loop.cli import main

    return main(argv)


def test_the_table_gains_an_ownership_column_only_when_an_item_is_held(
    registry, capsys
):
    register(registry)
    register(registry, OTHER)
    listing = ["sessions", "list", "--registry-dir", str(registry.root)]

    assert run_cli(listing) == 0
    plain = capsys.readouterr().out
    assert "Ownership" not in plain

    save(registry)
    stand_down(registry, OTHER)
    assert run_cli(listing) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].rstrip().endswith("Ownership")
    by_ref = {line.split()[0]: line for line in lines[1:]}
    assert by_ref[REF].rstrip().endswith(f"saved {SAVED_AT}")
    assert by_ref[OTHER].rstrip().endswith("owned by desktop")

    assert run_cli(listing + ["--format", "json"]) == 0
    rows = {row["ref"]: row for row in json.loads(capsys.readouterr().out)}
    assert rows[REF]["ownership"]["standing"] == "saved"
    assert rows[OTHER]["ownership"]["owner"] == "desktop"


def test_the_table_shows_a_dash_for_an_item_that_is_not_held(registry, capsys):
    register(registry)
    register(registry, OTHER)
    save(registry)
    assert run_cli(["sessions", "list", "--registry-dir", str(registry.root)]) == 0
    by_ref = {
        line.split()[0]: line for line in capsys.readouterr().out.splitlines()[1:]
    }
    assert by_ref[OTHER].rstrip().endswith("-")


# -- the CLI verb and the API route ----------------------------------------------


def test_the_cli_verb_exits_non_zero_and_says_why(registry, capsys):
    register(registry)
    save(registry)
    code = run_cli(
        [
            "sessions",
            "resume",
            "--work-item",
            REF,
            "--no-comment",
            "--registry-dir",
            str(registry.root),
        ]
    )
    captured = capsys.readouterr()
    assert code != 0
    assert WAY_BACK in captured.err and SAVED_AT in captured.err
    assert registry.find_by_work_item(WorkItemRef.parse(REF)).is_paused


@pytest.mark.parametrize(
    "path, body",
    [
        ("/sessions/control", {"ref": REF, "verb": "resume", "comment": False}),
        ("/sessions/control", {"ref": REF, "verb": "start", "comment": False}),
        ("/sessions/reply", {"ref": REF, "text": "Use OAuth.", "comment": False}),
    ],
)
def test_the_api_answers_400_with_the_reason(
    config, registry, runner, no_dispatcher, tmp_path, path, body
):
    register(registry)
    stand_down(registry)
    holder = ConfigHolder(config, tmp_path / "cli-config.yaml")
    app = FastAPI()
    app.include_router(build_router(holder, facade=CoreFacade(holder)))
    response = TestClient(app).post(f"{API_PREFIX}{path}", json=body)
    assert response.status_code == 400, response.text
    assert WAY_BACK in response.json()["detail"]
    assert "desktop" in response.json()["detail"]
    assert runner.delivered == []
