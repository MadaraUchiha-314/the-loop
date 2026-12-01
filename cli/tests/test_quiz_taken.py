"""The record of who replied `the-loop quiz-taken` (issue-557, task 10) — unit level."""

from __future__ import annotations

import json

import pytest

from the_loop.quiztaken import QuizTaken, QuizTakenStore, valid_login
from the_loop.workitem import QUIZ_TAKEN, WorkItemStore

ITEM = "github:octo/repo#7"
PR = "github:octo/repo#8"


@pytest.fixture
def store(tmp_path):
    return QuizTakenStore(tmp_path / "portable")


def test_store_nothing_recorded_reads_as_nobody(store):
    assert store.get(ITEM, PR) == QuizTaken()


def test_store_a_reply_needs_a_posted_quiz(store):
    """R7.8 — a reply can only be about a quiz that was posted."""
    with pytest.raises(ValueError, match="no code quiz"):
        store.add(ITEM, PR, "reviewer-a")
    assert store.get(ITEM, PR).takers == ()


def test_store_records_a_login_once(store):
    """R7.1, R7.6 — one record per person per pull request."""
    store.start_round(ITEM, PR, 1)
    assert store.add(ITEM, PR, "Reviewer-A") is True
    assert store.add(ITEM, PR, "reviewer-a") is False  # GitHub logins ignore case
    assert store.add(ITEM, PR, "@reviewer-b") is True
    record = store.get(ITEM, PR)
    assert record.logins == ["Reviewer-A", "reviewer-b"]
    assert record.has("REVIEWER-B")
    assert all(at.endswith("Z") for _, at in record.takers)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "dependabot[bot]",
        "a b",
        "x | y |",
        "<!-- the-loop:quiz-banner -->",
        "-leading",
        "trailing-",
        "double--dash",
        "a" * 40,
        "../etc",
        "@",
        "name\n| row |",
    ],
)
def test_store_refuses_anything_that_is_not_a_login(store, bad):
    """Abuse case 6 — what is not a login is refused, never sanitised."""
    assert valid_login(bad) == ""
    store.start_round(ITEM, PR, 1)
    with pytest.raises(ValueError):
        store.add(ITEM, PR, bad)
    assert store.get(ITEM, PR).takers == ()


def test_store_a_new_round_empties_the_list_and_keeps_the_comment(store):
    """R8.10 — nobody has taken a quiz that was just rewritten."""
    store.start_round(ITEM, PR, 1)
    store.add(ITEM, PR, "reviewer-a")
    store.set_comment(ITEM, PR, "9001")
    assert store.start_round(ITEM, PR, 1) is False  # the same round forgets nothing
    assert store.get(ITEM, PR).logins == ["reviewer-a"]
    assert store.start_round(ITEM, PR, 2) is True
    record = store.get(ITEM, PR)
    assert (record.round, record.takers, record.comment) == (2, (), "9001")


def test_store_keeps_each_pull_request_apart(store):
    other = "github:octo/other#3"
    store.start_round(ITEM, PR, 1)
    store.start_round(ITEM, other, 1)
    store.add(ITEM, PR, "reviewer-a")
    assert store.get(ITEM, other).takers == ()


def test_store_a_comment_id_is_a_number(store):
    store.start_round(ITEM, PR, 1)
    with pytest.raises(ValueError):
        store.set_comment(ITEM, PR, "9001/../x")
    assert store.get(ITEM, PR).comment == ""


def test_store_a_hand_edited_record_degrades_to_what_is_valid(tmp_path):
    """The file is the daemon's own, but a bad row must never reach a table."""
    root = tmp_path / "portable"
    WorkItemStore(root).write_section(
        ITEM,
        QUIZ_TAKEN,
        {
            "pullRequests": {
                PR: {
                    "round": "two",
                    "comment": "<script>",
                    "takers": [
                        {"login": "ok-login", "at": "t"},
                        {"login": "| injected |"},
                        "not-a-row",
                        {"login": "OK-LOGIN"},
                    ],
                }
            }
        },
    )
    record = QuizTakenStore(root).get(ITEM, PR)
    assert (record.round, record.logins, record.comment) == (0, ["ok-login"], "")


def test_store_clear_forgets_the_work_item(store):
    store.start_round(ITEM, PR, 1)
    store.add(ITEM, PR, "reviewer-a")
    assert store.clear(ITEM) is True
    assert store.clear(ITEM) is False
    assert store.get(ITEM, PR) == QuizTaken()


def test_store_holds_logins_and_times_and_nothing_else(store, tmp_path):
    """Abuse case 3 — the record has no field a comment's text could land in."""
    store.start_round(ITEM, PR, 1)
    store.add(ITEM, PR, "reviewer-a")
    files = [
        p for p in (tmp_path / "portable").glob("*.json") if p.name != "index.json"
    ]
    section = json.loads(files[0].read_text())[QUIZ_TAKEN]
    entry = section["pullRequests"][PR]
    assert set(entry) == {"round", "takers"}
    assert [set(row) for row in entry["takers"]] == [{"login", "at"}]
