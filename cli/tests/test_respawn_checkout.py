"""Unit tests: the trust step refuses a directory that does not exist (issue-564, R3).

Before the fix, a respawn into a deleted checkout wrote a trust entry for the
missing path and reported it as ``workspace.trusted`` — the record that hid the
failure. The tmux runner's own guard (R4) is tested in ``test_tmux_runner.py``.
"""

import pytest

from conftest import FakeTmux
from the_loop import eventlog
from the_loop.sessions import SessionRegistry, WorkItemRef
from the_loop.trust import TrustResult
from the_loop.webhook.dispatcher import Dispatcher, RoutingConfig

REF = WorkItemRef.parse("github:octo/repo#15")


class RecordingAdapter:
    name = "claude"
    binary = "claude"

    def __init__(self):
        self.prepared = []

    def prepare_environment(self, cwd, root):
        self.prepared.append(cwd)
        return TrustResult(ok=True, applied=[f"trusted {cwd}"])


@pytest.fixture
def events(monkeypatch):
    seen = []
    monkeypatch.setattr(
        eventlog, "emit", lambda name, *a, **fields: seen.append((name, fields))
    )
    return seen


def make_dispatcher(tmp_path):
    return Dispatcher(
        registry=SessionRegistry(tmp_path / "sessions"),
        adapters={},
        config=RoutingConfig(portable_dir=str(tmp_path / "portable")),
        tmux_runner=FakeTmux(),
    )


def test_trust_is_not_written_or_reported_for_a_missing_directory(tmp_path, events):
    adapter = RecordingAdapter()
    dispatcher = make_dispatcher(tmp_path)
    missing = tmp_path / "gone"

    dispatcher._prepare_environment(adapter, REF, str(missing))  # type: ignore[arg-type]

    assert adapter.prepared == []
    assert [name for name, _ in events] == ["workspace.trust_failed"]
    assert "does not exist" in events[0][1]["error"]
    assert events[0][1]["cwd"] == str(missing)


def test_trust_for_an_existing_directory_is_unchanged(tmp_path, events):
    adapter = RecordingAdapter()
    dispatcher = make_dispatcher(tmp_path)

    dispatcher._prepare_environment(adapter, REF, str(tmp_path))  # type: ignore[arg-type]

    assert adapter.prepared == [str(tmp_path)]
    assert [name for name, _ in events] == ["workspace.trusted"]
