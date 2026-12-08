"""The ``checkpoint`` verbs behind a service, for the tests (issue-566).

The routes, the MCP tools and the CLI reach the verbs through
``core.checkpoint.save_items`` / ``resume_items`` / ``show_item``, which build
their collaborators from the CLI config: the ticket, tmux, the dispatcher. A
test has doubles for those, on a :class:`checkpoint_machines.Machine`.
:func:`wire` replaces the three verbs with ones that hand each call the doubles
of the machine whose config the call carries, so everything above the verb —
the argument rules, the selection, the facade, the transport, the rendering —
runs as it does in production.

:func:`serving` runs a machine's application on a real loopback port, so the
CLI's own HTTP client can reach it.
"""

from __future__ import annotations

import contextlib
import socket
import threading
import time
from typing import Any, Dict, Iterator, List, Tuple

from checkpoint_machines import Machine
from fastapi.testclient import TestClient

from the_loop import client, eventlog
from the_loop.api.app import create_app
from the_loop.core import checkpoint

__all__ = ["Wiring", "audit_of", "record_events", "serving", "wire"]


class Wiring:
    """Which machine answers for which config, and the verbs that ask."""

    def __init__(self) -> None:
        self._machines: Dict[str, Machine] = {}
        self._save = checkpoint.save
        self._resume = checkpoint.resume
        self._show = checkpoint.show
        #: Every ``resume`` a surface asked for: ``(ref, take_over)``.
        self.resumes: List[Tuple[str, bool]] = []

    def add(self, machine: Machine) -> Machine:
        self._machines[machine.config["state"]["root"]] = machine
        return machine

    def _of(self, config: Any) -> Machine:
        return self._machines[config["state"]["root"]]

    def save(self, ref: str, *, config: Any = None, **kwargs: Any):
        one = self._of(config)
        kwargs.setdefault("turn_running", lambda _ref: False)
        kwargs.setdefault("store", one.store)
        kwargs.setdefault("registry", one.registry)
        kwargs.setdefault("runner", one.tmux)
        return self._save(ref, config=config, **kwargs)

    def resume(self, ref: str, *, config: Any = None, **kwargs: Any):
        one = self._of(config)
        self.resumes.append((ref, bool(kwargs.get("take_over"))))
        kwargs.setdefault("store", one.store)
        kwargs.setdefault("registry", one.registry)
        kwargs.setdefault("dispatcher", one.dispatcher)
        kwargs.setdefault("github", one.github)
        return self._resume(ref, config=config, **kwargs)

    def show(self, ref: str, *, config: Any = None, **kwargs: Any):
        one = self._of(config)
        kwargs.setdefault("store", one.store)
        kwargs.setdefault("registry", one.registry)
        kwargs.setdefault("runner", one.tmux)
        return self._show(ref, config=config, **kwargs)

    def app(self, machine: Machine, **service: Any):
        """``machine``'s application: a worker that hosts no ingress."""
        machine.config["service"] = {"hostIngresses": False, **service}
        return create_app(machine.config)

    def client(self, machine: Machine) -> TestClient:
        return TestClient(self.app(machine))


def wire(monkeypatch: Any) -> Wiring:
    wiring = Wiring()
    monkeypatch.setattr(checkpoint, "save", wiring.save)
    monkeypatch.setattr(checkpoint, "resume", wiring.resume)
    monkeypatch.setattr(checkpoint, "show", wiring.show)
    return wiring


def record_events(monkeypatch: Any) -> List[Tuple[str, Dict[str, Any]]]:
    """Every event emitted from here on, as ``(type, fields)``, in order."""
    seen: List[Tuple[str, Dict[str, Any]]] = []
    real = eventlog.emit

    def record(event_type: str, *args: Any, **fields: Any):
        seen.append((event_type, fields))
        return real(event_type, *args, **fields)

    monkeypatch.setattr(eventlog, "emit", record)
    return seen


def audit_of(events: List[Tuple[str, Dict[str, Any]]], kind: str) -> List[Dict]:
    """The audit records of ``kind`` (``api.request`` or ``mcp.call``)."""
    return [fields for name, fields in events if name == kind]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def serving(wiring: Wiring, machine: Machine) -> Iterator[int]:
    """Run ``machine``'s service on a loopback port until the block ends.

    The port is written into the machine's config, which is the config the CLI
    is handed, so the CLI's client finds this service and no other.
    """
    import uvicorn

    port = _free_port()
    app = wiring.app(machine, port=port, mcp={"enabled": False})
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not client.healthy(machine.config, timeout=0.5):
            assert time.monotonic() < deadline, "the test service did not start"
            time.sleep(0.05)
        yield port
    finally:
        server.should_exit = True
        thread.join(timeout=15)
