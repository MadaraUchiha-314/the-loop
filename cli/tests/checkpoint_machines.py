"""Whole "machines" for the ``checkpoint save`` / ``resume`` tests (issue-566).

:func:`checkpoint_instances.make_instance` builds an instance's state root,
registry and checkouts. ``resume`` also starts sessions, so a :class:`Machine`
adds what that needs: a tmux double that records every start, paste and kill
(:class:`HeldTmux`), a dispatcher over it with a real :class:`Workspace` that
clones the shared bare remote, and a GitHub double for pull-request state.

Nothing here reaches the network and nothing starts tmux or a harness.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from checkpoint_fakes import FakeLeaseProvider
from checkpoint_instances import Instance, commit_file, git, make_instance
from conftest import FakeTmux, StubInteractiveAdapter
from ghfakes import FakeGitHubClient

from the_loop.control import ControlConfig
from the_loop.core import checkpoint
from the_loop.graphlink import GraphLinkConfig
from the_loop.instance import InstanceConfig
from the_loop.runner import SESSION_ABSENT, SESSION_LIVE, TmuxResult
from the_loop.sessions import WorkItemRef
from the_loop.trust import TrustConfig
from the_loop.webhook.dispatcher import Dispatcher, RoutingConfig
from the_loop.workspace import Workspace

__all__ = [
    "HeldTmux",
    "Machine",
    "ModelAdapter",
    "make_machine",
    "map_origin",
    "write_state",
]


def map_origin(monkeypatch: Any, remote: Path, repository: str = "octo/repo") -> None:
    """Make git reach ``https://github.com/<repository>.git`` at the bare
    ``remote``: what a :class:`Workspace` clones for a GitHub work item."""
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{remote.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", f"https://github.com/{repository}.git")


class ModelAdapter(StubInteractiveAdapter):
    """The stub harness, able to be handed a model as Claude Code is."""

    model_flag = "--model"


class HeldTmux(FakeTmux):
    """tmux, answered from a table, recording what ``resume`` does to it.

    ``states`` maps a target to its state (absent when missing). ``spawns`` is
    the inherited ``(ref, prompt, cwd, resume)`` list; ``pastes`` is every
    ``(target, text)`` typed into a session; ``killed`` every target ended.
    ``fail_spawn`` names the refs whose harness cannot be started, and
    ``unresumable`` the refs whose conversation does not survive a resume.
    """

    def __init__(self) -> None:
        super().__init__()
        self.states: Dict[str, str] = {}
        self.pastes: List[Tuple[str, str]] = []
        self.killed: List[str] = []
        self.fail_spawn: set = set()
        self.unresumable: set = set()
        self._resumed: Dict[str, str] = {}

    def session_state(self, target):  # pyright: ignore[reportIncompatibleMethodOverride]
        return self.states.get(target, SESSION_ABSENT)

    def has_live_session(self, target):  # pyright: ignore[reportIncompatibleMethodOverride]
        return self.session_state(target) == SESSION_LIVE

    def spawn(
        self, work_item, adapter, prompt, cwd, session_id, timeout=None, resume=False
    ):
        if work_item.ref in self.fail_spawn:
            self.spawns.append((work_item.ref, prompt, cwd, resume))
            return TmuxResult(ok=False, error="tmux new-session exited 1: no server")
        target = self.target_for(work_item)
        if resume:
            self._resumed[target] = work_item.ref
        self.states[target] = SESSION_LIVE
        return super().spawn(
            work_item, adapter, prompt, cwd, session_id, timeout=timeout, resume=resume
        )

    def survived(self, target, delay, sleeper=None):  # pyright: ignore[reportIncompatibleMethodOverride]
        if self._resumed.get(target) in self.unresumable:
            self.states.pop(target, None)
            return False
        return True

    def deliver_to(self, target, prompt, timeout=None):
        self.pastes.append((target, prompt))
        return TmuxResult(ok=True)

    def deliver(self, session, prompt, timeout=None):
        return self.deliver_to(session.tmux_target, prompt, timeout)

    def kill_target(self, target, timeout=None):
        self.killed.append(target)
        self.states.pop(target, None)
        return TmuxResult(ok=True)

    def pasted_into(self, target: str) -> List[str]:
        return [text for where, text in self.pastes if where == target]


@dataclass
class Machine:
    """One instance with everything ``save`` and ``resume`` are handed."""

    instance: Instance
    tmux: HeldTmux
    dispatcher: Dispatcher
    github: FakeGitHubClient

    def __getattr__(self, name: str) -> Any:
        return getattr(self.instance, name)

    def target(self, ref: str) -> str:
        return self.tmux.target_for(WorkItemRef.parse(ref))

    def save(self, ref: str, **kwargs: Any) -> "checkpoint.SaveReport":
        kwargs.setdefault("turn_running", lambda _ref: False)
        return checkpoint.save(
            ref,
            config=self.instance.config,
            store=self.instance.store,
            registry=self.instance.registry,
            runner=self.tmux,
            **kwargs,
        )

    def resume(self, ref: str, **kwargs: Any) -> "checkpoint.ResumeReport":
        return checkpoint.resume(
            ref,
            config=self.instance.config,
            store=self.instance.store,
            registry=self.instance.registry,
            dispatcher=self.dispatcher,
            github=self.github,
            **kwargs,
        )

    def open_pull_request(self, ref: str, branch: str, state: str = "open") -> None:
        item = WorkItemRef.parse(ref)
        self.github.pulls[(item.owner, item.repo, item.number)] = {
            "number": item.number,
            "state": state,
            "merged": state == "merged",
            "head": {"ref": branch},
        }


def make_machine(
    tmp_path: Path,
    name: str,
    remote: Path,
    provider: FakeLeaseProvider,
    *,
    scope: Optional[Dict[str, Any]] = None,
    cli: Optional[Dict[str, Any]] = None,
    spawn_on_unmatched: str = "labeled",
    graph: bool = True,
) -> Machine:
    """The machine called ``name``. ``scope`` is its ``instance.scope`` block
    (``mode``, ``workItems``) and ``cli`` adds to its CLI config document.
    ``graph=False`` leaves the process graph out of its dispatcher."""
    made = make_instance(tmp_path, name, remote, provider)
    if scope:
        made.config["instance"]["scope"] = dict(scope)
    made.config.update(cli or {})
    tmux = HeldTmux()
    made.runner = tmux  # type: ignore[assignment]
    block = made.config["instance"].get("scope") or {}
    dispatcher = Dispatcher(
        registry=made.registry,
        adapters={"claude": ModelAdapter()},
        comment_lister=lambda _ref: [],
        config=RoutingConfig(
            registry_dir=str(made.registry.root),
            portable_dir=str(made.root / "state" / "portable"),
            control=ControlConfig(require_start_command=False),
            harness_trust=TrustConfig(enabled=False),
            spawn_on_unmatched=spawn_on_unmatched,
            graph=GraphLinkConfig(enabled=graph),
            instance=InstanceConfig(
                name=name,
                mode=block.get("mode", "open"),
                declared=tuple(block.get("workItems", ())),
            ),
        ),
        tmux_runner=tmux,
        workspace=Workspace(made.root / "ws", strategy="clone"),
        lease_stores=made.store,
        cli_config=made.config,
    )
    return Machine(made, tmux, dispatcher, FakeGitHubClient())


def write_state(
    checkout: Path, spec_id: str, state: Dict[str, Any], message: str = "state"
) -> str:
    """Commit ``docs/specs/<spec_id>/work-item-state.json`` in ``checkout`` and
    push it: the pushed state file ``resume`` reads."""
    sha = commit_file(
        checkout,
        f"docs/specs/{spec_id}/work-item-state.json",
        json.dumps({"workItem": spec_id, **state}, indent=2) + "\n",
        message,
    )
    git(checkout, "push", "-q", "origin", "HEAD")
    return sha
