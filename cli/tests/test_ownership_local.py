"""The local ownership record and the per-item lock (issue-566, task 3).

Two things one machine keeps about a work item it may no longer own:

* its **standing** — `owner`, `saved` or `stood-down` — with what it last read
  from the lease, in a section of the item's machine-local session record; and
* one **lock** per work item that the daemon and a CLI process share, so an
  operation the daemon admitted before `checkpoint save` finishes before the
  item is marked saved, and none is admitted after.

The properties pinned here are the ones the guard and the verbs lean on: the
record survives a restart (R5.6) and the registry's own writes, a record written
before this change reads as "unknown" rather than failing (R5.4, R7.6), nothing
reaches `portable/` (decision-046), and the lock excludes another process and
says so with a typed error instead of waiting for ever.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from the_loop import ownership_local
from the_loop.ownership_local import (
    ItemLockTimeout,
    OwnershipRecord,
    item_lock,
)
from the_loop.sessions import Session, SessionRegistry, WorkItemRef
from the_loop.state import StateLayout

REF = "github:octo/repo#15"
OTHER = "github:octo/repo#16"


def _local(tmp_path: Path) -> Path:
    return tmp_path / "local"


def _session(ref: str = REF) -> Session:
    return Session(
        work_item=WorkItemRef.parse(ref),
        harness="claude",
        harness_session_id="s-1",
        cwd="/work/issue-15",
    )


def _file(tmp_path: Path, ref: str = REF) -> Path:
    return _local(tmp_path) / f"{WorkItemRef.parse(ref).slug}.json"


# -- the record ----------------------------------------------------------------


def test_a_record_round_trips_every_field(tmp_path):
    record = OwnershipRecord(
        standing="stood-down",
        owner="desktop",
        lease_state="working",
        comment_id="IC_kwDOabc",
        checked_at="2026-12-07T18:02:11Z",
        changed_at="2026-12-07T18:00:00Z",
    )
    ownership_local.save(_local(tmp_path), REF, record)
    assert ownership_local.load(_local(tmp_path), REF) == record


def test_a_missing_file_reads_as_unknown(tmp_path):
    record = ownership_local.load(_local(tmp_path), REF)
    assert record.standing == "unknown"
    assert not record.known
    assert ownership_local.standing(_local(tmp_path), REF) == "unknown"


def test_a_record_written_before_this_change_reads_as_unknown(tmp_path):
    # An item started before issue-566: a session record with no section.
    registry = SessionRegistry(_local(tmp_path))
    registry.register(_session())
    assert "ownership" not in json.loads(_file(tmp_path).read_text())
    assert ownership_local.load(registry, REF) == OwnershipRecord()
    assert ownership_local.standing(registry, REF) == "unknown"


@pytest.mark.parametrize(
    "content",
    ["{not json", "[]", '{"ownership": "saved"}', '{"ownership": {"standing": "x"}}'],
)
def test_a_mangled_file_or_section_reads_as_unknown(tmp_path, content):
    _local(tmp_path).mkdir(parents=True)
    _file(tmp_path).write_text(content)
    assert ownership_local.standing(_local(tmp_path), REF) == "unknown"


def test_the_standing_survives_a_restart(tmp_path):
    # R5.6 — the standing is a file: a second process reads what the first wrote.
    ownership_local.mark_saved(_local(tmp_path), REF, now="2026-12-07T18:00:00Z")
    out = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from the_loop import ownership_local as o; "
            "r = o.load(sys.argv[1], sys.argv[2]); "
            "print(r.standing, r.changed_at)",
            str(_local(tmp_path)),
            REF,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.split() == ["saved", "2026-12-07T18:00:00Z"]


def test_an_unknown_standing_cannot_be_saved(tmp_path):
    with pytest.raises(ValueError):
        ownership_local.save(_local(tmp_path), REF, OwnershipRecord())
    with pytest.raises(ValueError):
        ownership_local.save(
            _local(tmp_path), REF, OwnershipRecord(standing="borrowed")
        )


# -- the helpers ---------------------------------------------------------------


def test_mark_saved_stamps_when_the_standing_changed(tmp_path):
    local = _local(tmp_path)
    ownership_local.mark_owner(local, REF, owner="laptop", now="2026-12-07T10:00:00Z")
    saved = ownership_local.mark_saved(
        local,
        REF,
        lease_state="saved",
        comment_id="42",
        now="2026-12-07T18:00:00Z",
    )
    assert saved.standing == "saved"
    assert saved.owner == "laptop"  # a fact not given is kept
    assert saved.lease_state == "saved"
    assert saved.comment_id == "42"
    assert saved.changed_at == "2026-12-07T18:00:00Z"  # "saved <time>", R5.4
    assert saved.checked_at == "2026-12-07T18:00:00Z"
    assert ownership_local.load(local, REF) == saved


def test_confirming_a_standing_moves_the_check_time_only(tmp_path):
    local = _local(tmp_path)
    ownership_local.mark_owner(local, REF, owner="laptop", now="2026-12-07T10:00:00Z")
    again = ownership_local.mark_owner(
        local, REF, owner="laptop", now="2026-12-07T11:00:00Z"
    )
    assert again.changed_at == "2026-12-07T10:00:00Z"
    assert again.checked_at == "2026-12-07T11:00:00Z"


def test_mark_stood_down_names_the_other_owner(tmp_path):
    local = _local(tmp_path)
    ownership_local.mark_owner(local, REF, owner="laptop", now="2026-12-07T10:00:00Z")
    record = ownership_local.mark_stood_down(
        local,
        REF,
        owner="desktop",
        lease_state="working",
        comment_id="42",
        now="2026-12-07T12:00:00Z",
    )
    assert (record.standing, record.owner) == ("stood-down", "desktop")
    assert record.changed_at == "2026-12-07T12:00:00Z"
    assert ownership_local.standing(local, REF) == "stood-down"


def test_record_check_keeps_the_standing(tmp_path):
    local = _local(tmp_path)
    ownership_local.mark_saved(local, REF, owner="laptop", now="2026-12-07T10:00:00Z")
    record = ownership_local.record_check(
        local,
        REF,
        owner="laptop",
        lease_state="saved",
        comment_id="42",
        now="2026-12-07T13:00:00Z",
    )
    assert record.standing == "saved"
    assert record.changed_at == "2026-12-07T10:00:00Z"
    assert record.checked_at == "2026-12-07T13:00:00Z"
    assert record.comment_id == "42"


def test_record_check_on_an_unknown_item_writes_nothing(tmp_path):
    record = ownership_local.record_check(_local(tmp_path), REF, owner="laptop")
    assert record.standing == "unknown"
    assert not _file(tmp_path).exists()


def test_clear_returns_the_item_to_unknown(tmp_path):
    local = _local(tmp_path)
    ownership_local.mark_saved(local, REF)
    assert ownership_local.clear(local, REF) is True
    assert ownership_local.standing(local, REF) == "unknown"
    assert not _file(tmp_path).exists()  # nothing else was in it
    assert ownership_local.clear(local, REF) is False


# -- living in the session record ----------------------------------------------


def test_the_section_survives_the_registry_s_own_writes(tmp_path):
    registry = SessionRegistry(_local(tmp_path))
    registry.register(_session())
    ownership_local.mark_saved(registry, REF, now="2026-12-07T18:00:00Z")
    # Every one of these rewrites the whole file from a Session object.
    registry.pause(REF)
    registry.touch(REF, delivery_id="d-1")
    registry.resume(REF)
    registry.close(REF)
    registry.register(_session(), force=True)
    assert ownership_local.standing(registry, REF) == "saved"
    replaced = registry.find_by_work_item(REF)
    assert replaced is not None and replaced.recent_deliveries == []


def test_writing_the_section_leaves_the_sessions_alone(tmp_path):
    registry = SessionRegistry(_local(tmp_path))
    registry.register(_session())
    before = json.loads(_file(tmp_path).read_text())
    ownership_local.mark_owner(registry, REF, owner="laptop")
    after = json.loads(_file(tmp_path).read_text())
    assert after.pop("ownership")["standing"] == "owner"
    assert after == before


def test_a_standing_with_no_session_is_not_a_session(tmp_path):
    # `resume` on a machine that has never run the item marks it before any
    # session exists. That file must not read as a live session — the duplicate
    # guard would refuse the very spawn `resume` is about to make.
    registry = SessionRegistry(_local(tmp_path))
    ownership_local.mark_owner(registry, REF, owner="laptop")
    assert registry.find_by_work_item(REF) is None
    assert registry.find_by_work_item(REF, include_closed=True) is None
    assert registry.list_sessions() == []
    registry.register(_session())
    assert registry.find_by_work_item(REF) is not None
    assert ownership_local.standing(registry, REF) == "owner"


def test_forgetting_the_record_forgets_the_standing(tmp_path):
    registry = SessionRegistry(_local(tmp_path))
    registry.register(_session())
    ownership_local.mark_saved(registry, REF)
    registry.forget(REF)
    assert ownership_local.standing(registry, REF) == "unknown"


def test_nothing_is_written_to_portable(tmp_path):
    config = {"state": {"root": str(tmp_path)}}
    layout = StateLayout(root=str(tmp_path))
    ownership_local.mark_saved(config, REF)
    with item_lock(config, REF, timeout=1):
        pass
    assert ownership_local.standing(config, REF) == "saved"
    assert Path(layout.local_dir, f"{WorkItemRef.parse(REF).slug}.json").is_file()
    assert not Path(layout.portable_dir).exists()


def test_a_config_s_registry_dir_wins_over_the_layout(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    config = {
        "state": {"root": str(tmp_path)},
        "routing": {"registryDir": str(elsewhere)},
    }
    ownership_local.mark_saved(config, REF)
    assert ownership_local.standing(elsewhere, REF) == "saved"
    assert ownership_local.local_dir(config) == elsewhere


# -- the lock ------------------------------------------------------------------

_HOLD = textwrap.dedent(
    """
    import sys
    from the_loop.ownership_local import item_lock

    with item_lock(sys.argv[1], sys.argv[2], timeout=5):
        print("held", flush=True)
        sys.stdin.readline()
    """
)


def _holder(tmp_path: Path, ref: str = REF) -> subprocess.Popen:
    process = subprocess.Popen(
        [sys.executable, "-c", _HOLD, str(_local(tmp_path)), ref],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    assert process.stdout.readline().strip() == "held"
    return process


def _let_go(process: subprocess.Popen) -> None:
    process.communicate("\n", timeout=10)


def test_the_lock_excludes_another_process(tmp_path):
    holder = _holder(tmp_path)
    try:
        with pytest.raises(ItemLockTimeout) as caught:
            with item_lock(_local(tmp_path), REF, timeout=0.2):
                pytest.fail("took a lock another process holds")
        assert caught.value.ref == REF
        assert caught.value.timeout == 0.2
        assert REF in str(caught.value)
        assert isinstance(caught.value, TimeoutError)
    finally:
        _let_go(holder)
    with item_lock(_local(tmp_path), REF, timeout=5):
        pass  # free again once the holder has gone


def test_the_lock_is_per_work_item(tmp_path):
    holder = _holder(tmp_path)
    try:
        with item_lock(_local(tmp_path), OTHER, timeout=0.2):
            pass
    finally:
        _let_go(holder)


def test_a_holder_that_dies_releases_the_lock(tmp_path):
    holder = _holder(tmp_path)
    holder.kill()
    holder.wait(timeout=10)
    with item_lock(_local(tmp_path), REF, timeout=5):
        pass


def test_a_waiter_gets_the_lock_when_the_holder_lets_go(tmp_path):
    holder = _holder(tmp_path)
    threading.Timer(0.3, _let_go, args=(holder,)).start()
    with item_lock(_local(tmp_path), REF, timeout=10):
        pass


def test_the_lock_is_reentrant_in_one_thread(tmp_path):
    local = _local(tmp_path)
    with item_lock(local, REF, timeout=0.2):
        with item_lock(local, REF, timeout=0):
            # The helpers take it too, so a guarded caller may call them.
            ownership_local.mark_saved(local, REF)
        # Still held after the inner exit: another thread cannot have it.
        assert _try_in_thread(local) == "timeout"
    assert _try_in_thread(local) == "taken"


def test_the_lock_excludes_another_thread(tmp_path):
    local = _local(tmp_path)
    with item_lock(local, REF, timeout=1):
        assert _try_in_thread(local) == "timeout"


def test_a_zero_timeout_tries_once(tmp_path):
    with item_lock(_local(tmp_path), REF, timeout=0):
        pass


def test_the_lock_is_released_when_the_body_raises(tmp_path):
    local = _local(tmp_path)
    with pytest.raises(RuntimeError):
        with item_lock(local, REF, timeout=1):
            raise RuntimeError("boom")
    assert _try_in_thread(local) == "taken"


def test_the_lock_file_is_not_a_session_record(tmp_path):
    registry = SessionRegistry(_local(tmp_path))
    with item_lock(registry, REF, timeout=1):
        assert registry.list_sessions() == []
    assert ownership_local.standing(registry, REF) == "unknown"


def _try_in_thread(local: Path, ref: str = REF) -> str:
    result = []

    def attempt() -> None:
        try:
            with item_lock(local, ref, timeout=0.1):
                result.append("taken")
        except ItemLockTimeout:
            result.append("timeout")

    thread = threading.Thread(target=attempt)
    thread.start()
    thread.join(timeout=10)
    return result[0]
