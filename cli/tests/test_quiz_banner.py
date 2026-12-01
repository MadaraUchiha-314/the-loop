"""The code quiz banner writer (issue-557, task 11) — unit level.

Rows, rendering, placement in a description, the fallback comment and the
refresh that ties them together, against an in-memory integration.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

import pytest

from the_loop import eventlog, quizbanner
from the_loop.authz import is_self_authored
from the_loop.graph.integrations import IntegrationError
from the_loop.quizbanner import (
    BANNER_END,
    BANNER_START,
    COMMENT_MARKER,
    MAX_EXTRA_ROWS,
    Row,
    place,
    refresh,
    render,
    rows,
)
from the_loop.quiztaken import QuizTaken, QuizTakenStore

ITEM = "github:octo/repo#7"
PR = "github:octo/repo#8"
LOCATION = (
    "https://github.com/octo/repo/blob/feat/x/docs/specs/issue-7/quiz/code-quiz.html"
)
ARTIFACT = "https://claude.ai/code/artifact/abc123"


class FakePulls:
    """An integration that holds one pull request and its comments in memory."""

    def __init__(self, body: str = "", author: str = "the-operator"):
        self.body = body
        self.author = author
        self.state = "open"
        self.requested: List[str] = []
        self.reviewed: List[str] = []
        self.comments: Dict[str, str] = {}
        self.writes: List[str] = []
        self.fail: Dict[str, Exception] = {}
        self.calls: List[str] = []

    def call(self, op: str, **params: Any) -> Dict[str, Any]:
        self.calls.append(op)
        if op in self.fail:
            raise self.fail[op]
        if op == "pull-people":
            return {
                "author": self.author,
                "body": self.body,
                "state": self.state,
                "requested": list(self.requested),
                "reviewed": list(self.reviewed),
            }
        if op == "set-pull-body":
            self.body = params["body"]
            self.writes.append("description")
            return {"result": "ok"}
        if op == "create-comment":
            cid = str(9000 + len(self.comments) + 1)
            self.comments[cid] = params["body"]
            self.writes.append(f"create:{cid}")
            return {"id": cid, "url": f"https://github.com/octo/repo/pull/8#c{cid}"}
        if op == "get-comment":
            cid = str(params["id"])
            if cid not in self.comments:
                gone = IntegrationError("github: 404")
                gone.status = 404  # type: ignore[attr-defined]
                raise gone
            return {"author": self.author, "body": self.comments[cid], "number": "8"}
        if op == "edit-comment":
            self.comments[str(params["id"])] = params["body"]
            self.writes.append(f"edit:{params['id']}")
            return {"result": "ok"}
        raise AssertionError(f"unexpected operation {op}")


@pytest.fixture
def store(tmp_path):
    made = QuizTakenStore(tmp_path / "portable")
    made.start_round(ITEM, PR, 1, location=LOCATION, artifact=ARTIFACT)
    return made


@pytest.fixture
def events(tmp_path):
    log = tmp_path / "events.jsonl"
    eventlog.configure("test", path=str(log), enabled=True)

    def read() -> List[Dict[str, Any]]:
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]

    yield read
    eventlog.reset()


def _table(body: str) -> List[str]:
    return [line for line in body.splitlines() if line.startswith("> | @")]


# ------------------------------------------------------------------------ rows


def test_rows_author_is_the_pr_author_until_someone_ticks():
    """R8.3, R8.4 — the row names the pull request's author, not yet taken."""
    table, more = rows(QuizTaken(round=1), "the-operator", [], [])
    assert table == [Row("the-operator", "author", False)] and more == 0


def test_rows_author_becomes_whoever_ticked():
    """R8.3 — the-loop opens pull requests as the operator; the ticker is the author."""
    table, _ = rows(QuizTaken(round=1, author="dana"), "the-operator", [], [])
    assert table == [Row("dana", "author", True)]


def test_rows_requested_and_reviewed_people_are_reviewers_sorted():
    """R8.3 — a reviewer who has reviewed keeps their row (GitHub drops them
    from the requested list the moment they submit)."""
    record = QuizTaken(round=1, takers=(("zed", "t"),))
    table, _ = rows(record, "op", ["zed", "Bob"], ["amy"])
    assert table == [
        Row("op", "author", False),
        Row("amy", "reviewer", False),
        Row("Bob", "reviewer", False),
        Row("zed", "reviewer", True),
    ]


def test_rows_one_row_per_person_and_the_author_wins():
    """R8.5 — someone who is both author and reviewer is listed once, as author."""
    record = QuizTaken(round=1, author="dana", takers=(("Dana", "t"), ("amy", "t")))
    table, _ = rows(record, "op", ["dana", "amy", "AMY"], ["amy"])
    assert table == [Row("dana", "author", True), Row("amy", "reviewer", True)]


def test_rows_a_removed_request_drops_the_row_unless_they_replied():
    """R8.7 — rebuilt from sources: no request, no review, no reply, no row."""
    record = QuizTaken(round=1, takers=(("amy", "t"),))
    table, _ = rows(record, "op", [], [])
    assert table == [Row("op", "author", False), Row("amy", "reviewer", True)]


def test_rows_the_same_whatever_order_the_sources_arrive_in():
    """NFR — idempotent and order-independent."""
    a = rows(QuizTaken(round=1, takers=(("b", "1"), ("a", "2"))), "op", ["d", "c"], [])
    b = rows(QuizTaken(round=1, takers=(("a", "2"), ("b", "1"))), "op", ["c"], ["d"])
    assert a == b


def test_rows_repliers_who_were_never_asked_are_bounded():
    """Abuse case 4 — thirty strangers give twenty rows and a count."""
    takers = tuple((f"stranger-{i:02d}", "t") for i in range(30))
    table, more = rows(QuizTaken(round=1, takers=takers), "op", ["asked"], [])
    assert len(table) == 2 + MAX_EXTRA_ROWS and more == 10
    # requested reviewers are never squeezed out by strangers
    assert Row("asked", "reviewer", False) in table


def test_rows_drop_anything_that_is_not_a_login():
    """Abuse case 6 — a bot, a team slug with a slash, markup: no row."""
    hostile = ["dependabot[bot]", "org/team", "x | y", "<b>", "ok-one", ""]
    table, _ = rows(QuizTaken(round=1), "<script>", hostile, hostile)
    assert table == [Row("ok-one", "reviewer", False)]


# ---------------------------------------------------------------------- render


def test_render_matches_the_design():
    record = QuizTaken(round=1, location=LOCATION, artifact=ARTIFACT, author="dana")
    table = [Row("dana", "author", True), Row("amy", "reviewer", False)]
    text = render(record, table, 0, PR)
    lines = text.splitlines()
    assert lines[0] == (
        "> 🎓 **Take the code quiz before you review.** Author and every reviewer."
    )
    assert lines[1].startswith(f"> Open it: {ARTIFACT} · or locally: `gh api ")
    assert (
        "'repos/octo/repo/contents/docs/specs/issue-7/quiz/code-quiz.html?ref=feat/x'"
        in lines[1]
    )
    assert lines[2] == (
        "> Author: tick the box on the-loop's quiz comment. "
        "Reviewers: reply `the-loop quiz-taken` when you're done."
    )
    assert lines[3:] == [
        ">",
        "> | Who | Role | Quiz |",
        "> |---|---|---|",
        "> | @dana | author | ✅ taken |",
        "> | @amy | reviewer | ⏳ not yet |",
    ]


def test_render_without_an_artifact_gives_the_local_command_only():
    text = render(QuizTaken(round=1, location=LOCATION), [], 0, PR)
    assert "> Open it locally: `gh api " in text and "claude.ai" not in text


def test_render_drops_a_link_that_is_not_a_plain_https_url():
    hostile = "https://x.example/a) | [click](javascript:alert(1)"
    record = QuizTaken(round=1, artifact=hostile, location="../../etc/passwd; rm -rf /")
    text = render(record, [], 0, PR)
    assert "Open it" not in text and "javascript" not in text and "rm -rf" not in text


def test_render_uses_the_configured_keyword_and_omits_a_disabled_one():
    record = QuizTaken(round=1)
    assert "reply `acme took-it`" in render(record, [], 0, PR, keyword="acme took-it")
    off = render(record, [], 0, PR, keyword="")
    assert "Reviewers" not in off and "Author: tick the box" in off
    # a keyword that could break out of inline code is not printed at all
    assert "Reviewers" not in render(record, [], 0, PR, keyword="x` | <b>")


def test_render_counts_the_rows_that_did_not_fit():
    assert render(QuizTaken(round=1), [], 10, PR).endswith("> and 10 more replied.")


# ----------------------------------------------------------------------- place

BLOCK = f"{BANNER_START}\n> banner\n{BANNER_END}"


def test_place_replaces_only_between_the_markers():
    """R8.8 — every other byte of the description is left alone."""
    before = "# Title\r\n\r\ntext é\t  \r\n"
    after = "\r\n\r\n## Guided tour\r\n1. stop  \r\n"
    old = f"{BANNER_START}\n> old | table |\n{BANNER_END}"
    placed = place(before + old + after, BLOCK)
    assert placed is not None
    # the block takes the description's own line endings; nothing else moves
    assert placed == before + BLOCK.replace("\n", "\r\n") + after
    assert place(placed, BLOCK) == placed  # writing it again changes nothing


def test_place_inserts_after_the_short_version_and_before_the_tour():
    """R8.2, R8.9 — no markers yet: inserted, existing text only moved."""
    body = "# T — reviewer briefing\n\n## The short version\n\nWhat it does.\n\n## Guided tour\n\n1. a\n"
    placed = place(body, BLOCK)
    assert placed is not None
    assert placed == (
        "# T — reviewer briefing\n\n## The short version\n\nWhat it does.\n\n"
        f"{BLOCK}\n\n## Guided tour\n\n1. a\n"
    )
    assert placed.replace(f"{BLOCK}\n\n", "") == body
    assert place(placed, BLOCK) == placed


def test_place_inserts_at_the_end_of_a_short_version_that_is_the_last_section():
    body = "## The short version\n\nOnly this.\n"
    assert place(body, BLOCK) == f"## The short version\n\nOnly this.\n\n{BLOCK}\n"


@pytest.mark.parametrize(
    "body",
    [
        "## The short version\n\nText.\n\n\n\n\n## Guided tour\n",
        "## The short version\n\nText.\n## Guided tour\n",
        "## The short version\n\nText.",
        "## The short version\n\nText.\n\n\n\n",
        "## The short version\r\n\r\nText.\r\n\r\n\r\n## Guided tour\r\n",
        "intro   \n\n## The short version\n\t\n## Next\n\ntail  \n\n",
        "no heading at all\n\n\n",
    ],
)
def test_place_insertion_only_adds_characters(body):
    """R8.9 — every character of the description survives, in order; the
    banner and its separating newlines are the only additions."""
    placed = place(body, BLOCK)
    assert placed is not None
    shaped = BLOCK.replace("\n", "\r\n") if "\r\n" in body else BLOCK
    start = placed.index(shaped)
    before, after = placed[:start], placed[start + len(shaped) :]
    # `before` is a prefix of the body plus only newlines; `after` is only
    # newlines plus the rest of the body.
    cut = len(before.rstrip("\r\n")) if not body.startswith(before) else len(before)
    assert body.startswith(before[:cut])
    assert set(before[cut:]) <= {"\r", "\n"}
    kept = (
        len(before)
        if body.startswith(before)
        else max(n for n in range(len(before) + 1) if body.startswith(before[:n]))
    )
    rest = body[kept:]
    assert after.endswith(rest) and set(after[: len(after) - len(rest)]) <= {"\r", "\n"}
    assert place(placed, BLOCK) == placed


def test_place_goes_to_the_top_without_a_short_version_heading():
    body = "Fixes #7.\n\nSome notes.\n"
    assert place(body, BLOCK) == f"{BLOCK}\n\n{body}"
    assert place("", BLOCK) == f"{BLOCK}\n"


def test_place_keeps_a_crlf_description_crlf():
    body = "## The short version\r\n\r\nText.\r\n\r\n## Guided tour\r\n"
    placed = place(body, BLOCK)
    assert placed is not None
    assert "\n" not in placed.replace("\r\n", "")
    assert placed.replace(BLOCK.replace("\n", "\r\n") + "\r\n\r\n", "") == body


@pytest.mark.parametrize(
    "body",
    [
        f"text {BANNER_START} no end",
        f"text {BANNER_END} no start",
        f"{BANNER_END}\nmiddle\n{BANNER_START}",
        f"{BANNER_START}a{BANNER_END}\n{BANNER_START}b{BANNER_END}",
        f"{BANNER_START}{BANNER_START}a{BANNER_END}",
        f"{BANNER_START}a{BANNER_END}{BANNER_END}",
    ],
)
def test_place_refuses_markers_it_cannot_be_sure_of(body):
    """R9.1, abuse case 5 — never guess which block to replace."""
    assert place(body, BLOCK) is None


# --------------------------------------------------------------------- refresh


def test_refresh_does_nothing_before_a_code_quiz_is_posted(tmp_path, events):
    """R8.11 — no quiz on this pull request, no banner, and no request made."""
    gh = FakePulls("## The short version\n\ntext\n")
    result = refresh(gh, QuizTakenStore(tmp_path / "empty"), ITEM, PR)
    assert (result.where, result.reason) == ("none", "no-quiz")
    assert gh.calls == [] and events() == []


def test_refresh_writes_the_banner_into_the_description(store, events):
    """R8.1 — the banner sits after the short version, with the author row."""
    gh = FakePulls("## The short version\n\ntext\n\n## Guided tour\n\n1. a\n")
    gh.requested = ["amy"]
    result = refresh(gh, store, ITEM, PR)
    assert result.where == "description" and result.rows == 2
    assert gh.body.index(BANNER_START) < gh.body.index("## Guided tour")
    assert _table(gh.body) == [
        "> | @the-operator | author | ⏳ not yet |",
        "> | @amy | reviewer | ⏳ not yet |",
    ]
    assert [e["event"] for e in events()] == ["graph.quiz_banner"]
    assert events()[0]["where"] == "description" and events()[0]["rows"] == 2


def test_refresh_twice_writes_once(store):
    """NFR — idempotent: an unchanged banner costs no write."""
    gh = FakePulls("text\n")
    assert refresh(gh, store, ITEM, PR).where == "description"
    assert refresh(gh, store, ITEM, PR).where == "unchanged"
    assert gh.writes == ["description"]


def test_refresh_follows_the_record_and_the_reviewers(store):
    """R8.6 — a tick, a reply, a request, a removal and a review each show."""
    gh = FakePulls("text\n")
    refresh(gh, store, ITEM, PR)
    store.set_author(ITEM, PR, "dana")
    gh.requested = ["amy", "bob"]
    store.add(ITEM, PR, "amy")
    refresh(gh, store, ITEM, PR)
    assert _table(gh.body) == [
        "> | @dana | author | ✅ taken |",
        "> | @amy | reviewer | ✅ taken |",
        "> | @bob | reviewer | ⏳ not yet |",
    ]
    gh.requested, gh.reviewed = [], ["amy"]  # bob un-requested; amy reviewed
    refresh(gh, store, ITEM, PR)
    assert _table(gh.body) == [
        "> | @dana | author | ✅ taken |",
        "> | @amy | reviewer | ✅ taken |",
    ]


def test_refresh_a_new_round_resets_every_taken(store):
    """R8.10 — the quiz was rewritten: nobody has taken the new one."""
    gh = FakePulls("text\n")
    gh.requested = ["amy"]
    store.set_author(ITEM, PR, "dana")
    store.add(ITEM, PR, "amy")
    refresh(gh, store, ITEM, PR)
    store.start_round(ITEM, PR, 2, location=LOCATION, artifact=ARTIFACT)
    refresh(gh, store, ITEM, PR)
    assert _table(gh.body) == [
        "> | @the-operator | author | ⏳ not yet |",
        "> | @amy | reviewer | ⏳ not yet |",
    ]


def test_refresh_restores_a_banner_someone_removed(store):
    """NFR — a lost banner always differs from the rendered one."""
    gh = FakePulls("text\n")
    refresh(gh, store, ITEM, PR)
    gh.body = "the briefing, rewritten without the block\n"
    assert refresh(gh, store, ITEM, PR).where == "description"
    assert BANNER_START in gh.body and "the briefing, rewritten" in gh.body


def test_refresh_reads_the_description_again_just_before_it_writes(store):
    """NFR — an edit made between the read and the write is not overwritten."""
    gh = FakePulls("old text\n")
    original = gh.call

    def racing(op: str, **params: Any):
        result = original(op, **params)
        if op == "pull-people" and gh.calls.count("pull-people") == 1:
            gh.body = "a person just rewrote this\n"
        return result

    gh.call = racing  # type: ignore[method-assign]
    refresh(gh, store, ITEM, PR)
    assert "a person just rewrote this" in gh.body and "old text" not in gh.body


def test_refresh_falls_back_to_a_comment_on_malformed_markers(store, events):
    """R9.1, R9.3, abuse case 5 — the description is untouched; one comment,
    the-loop's own, holds the table and is edited in place afterwards."""
    body = f"text\n{BANNER_START}\nsomeone's half block\n"
    gh = FakePulls(body)
    result = refresh(gh, store, ITEM, PR)
    assert (result.where, result.reason) == ("comment", "malformed-markers")
    assert gh.body == body and gh.writes == ["create:9001"]
    posted = gh.comments["9001"]
    assert COMMENT_MARKER in posted and is_self_authored(posted)
    assert "> | @the-operator | author | ⏳ not yet |" in posted
    assert store.get(ITEM, PR).comment == "9001"
    kinds = [(e["event"], e.get("reason") or e.get("where")) for e in events()]
    assert kinds == [
        ("graph.quiz_banner_failed", "malformed-markers"),
        ("graph.quiz_banner", "comment"),
    ]

    store.add(ITEM, PR, "amy")
    refresh(gh, store, ITEM, PR)
    assert gh.writes == ["create:9001", "edit:9001"] and gh.body == body
    assert "> | @amy | reviewer | ✅ taken |" in gh.comments["9001"]
    refresh(gh, store, ITEM, PR)
    assert gh.writes == ["create:9001", "edit:9001"]  # unchanged: no third write


def test_refresh_falls_back_when_github_refuses_the_description(store, events):
    """R9.1, R9.4 — a refused write is recorded and never raised."""
    gh = FakePulls("text\n")
    gh.fail["set-pull-body"] = IntegrationError("github: 403 Resource not accessible")
    result = refresh(gh, store, ITEM, PR)
    assert (result.where, result.reason) == ("comment", "write-refused")
    assert gh.body == "text\n" and list(gh.comments) == ["9001"]
    assert events()[0]["event"] == "graph.quiz_banner_failed"
    assert "403" not in str(
        events()[0]
    )  # the reason is a fixed word, not the error text


def test_refresh_never_edits_a_comment_that_is_not_its_own(store):
    """Abuse case 5 — the stored id now points at someone's comment carrying
    the marker text: it is left alone and a new comment is posted."""
    gh = FakePulls(f"{BANNER_START} lone marker")
    gh.comments["9001"] = f"my comment\n{COMMENT_MARKER}"  # no self-authored stamp
    store.set_comment(ITEM, PR, "9001")
    refresh(gh, store, ITEM, PR)
    assert gh.comments["9001"] == f"my comment\n{COMMENT_MARKER}"
    assert gh.writes == ["create:9002"] and store.get(ITEM, PR).comment == "9002"


def test_refresh_recreates_a_fallback_comment_that_was_deleted(store):
    gh = FakePulls(f"{BANNER_START} lone marker")
    store.set_comment(ITEM, PR, "4242")
    refresh(gh, store, ITEM, PR)
    assert gh.writes == ["create:9001"] and store.get(ITEM, PR).comment == "9001"


def test_refresh_leaves_everything_alone_when_the_pull_request_cannot_be_read(
    store, events
):
    """Fail closed — a table that cannot be built is never emptied."""
    gh = FakePulls("text\n")
    gh.fail["pull-people"] = IntegrationError("github: 502")
    result = refresh(gh, store, ITEM, PR)
    assert (result.where, result.reason) == ("none", "pull-request-unreadable")
    assert gh.writes == []
    assert [e["reason"] for e in events()] == ["pull-request-unreadable"]


def test_refresh_reports_when_neither_place_can_be_written(store, events):
    gh = FakePulls("text\n")
    gh.fail["set-pull-body"] = IntegrationError("nope")
    gh.fail["create-comment"] = IntegrationError("nope")
    result = refresh(gh, store, ITEM, PR)
    assert result.where == "none" and result.reason == "write-refused"
    assert [e["reason"] for e in events()] == ["write-refused", "comment-refused"]


def test_refresh_skips_a_closed_or_merged_pull_request(store):
    """Out of scope — nothing is recorded or written after a pull request ends."""
    gh = FakePulls("text\n")
    gh.state = "closed"
    assert refresh(gh, store, ITEM, PR).reason == "not-open"
    assert gh.writes == []


def test_refresh_many_strangers_cost_one_write_each_and_a_bounded_table(store):
    """Abuse case 4 — at most one description write per recorded reply."""
    gh = FakePulls("text\n")
    refresh(gh, store, ITEM, PR)
    for i in range(30):
        store.add(ITEM, PR, f"stranger-{i:02d}")
        refresh(gh, store, ITEM, PR)
        refresh(gh, store, ITEM, PR)  # the duplicate delivery writes nothing
    assert gh.writes.count("description") <= 1 + 30
    assert len(_table(gh.body)) == 1 + MAX_EXTRA_ROWS
    assert "> and 10 more replied." in gh.body


def test_the_banner_module_takes_no_comment_text():
    """Abuse case 3 — by construction: no public function accepts a body."""
    import inspect

    for name in ("refresh", "render", "rows"):
        params = inspect.signature(getattr(quizbanner, name)).parameters
        assert not {"body", "text", "comment"} & set(params), name


# ----------------------------------------------------- the edit the-loop caused


def test_only_banner_changed_recognises_the_loops_own_description_edit():
    """NFR cost — a banner write must not come back as an event for the session."""
    from the_loop.quizbanner import only_banner_changed

    plain = "## The short version\n\ntext\n\n## Guided tour\n\n1. a\n"
    first = place(plain, BLOCK)
    assert first is not None
    second = first.replace("> banner", "> banner\n> | @amy | reviewer | ✅ taken |")
    assert only_banner_changed(plain, first)  # inserted
    assert only_banner_changed(first, second)  # rewritten
    assert only_banner_changed(first, plain)  # removed
    assert only_banner_changed(first.replace("\n", "\r\n"), second)


def test_only_banner_changed_is_false_for_any_other_edit():
    from the_loop.quizbanner import only_banner_changed

    plain = "## The short version\n\ntext\n"
    first = place(plain, BLOCK)
    assert first is not None
    assert not only_banner_changed(plain, plain)  # nothing changed: not ours to claim
    # no banner on either side: a whitespace-only edit is a person's edit
    assert not only_banner_changed("a  b\n\nc", "a b c")
    # the same banner on both sides: whatever else moved is a person's edit
    code = first.replace("text", "text\n\n```\nif x:\n    y()\n```")
    assert not only_banner_changed(code, code.replace("    y()", "  y()"))
    assert not only_banner_changed(plain, plain + "\nplease also do X\n")
    assert not only_banner_changed(first, first.replace("text", "new instructions"))
    # malformed markers are never treated as the-loop's block
    assert not only_banner_changed(
        plain, f"{BANNER_START}\nrewrite everything\n" + plain
    )
    assert not only_banner_changed(plain, None) and not only_banner_changed(None, plain)


def test_refresh_does_not_post_a_second_comment_while_github_cannot_answer(store):
    """R9.1 — one comment, edited in place: a failed read is not "gone"."""
    gh = FakePulls(f"{BANNER_START} lone marker")
    refresh(gh, store, ITEM, PR)
    assert gh.writes == ["create:9001"]
    store.add(ITEM, PR, "amy")
    gh.fail["get-comment"] = IntegrationError("github: 502")
    for _ in range(3):
        assert refresh(gh, store, ITEM, PR).where == "none"
    assert gh.writes == ["create:9001"] and store.get(ITEM, PR).comment == "9001"
    gh.fail.clear()
    refresh(gh, store, ITEM, PR)
    assert gh.writes == ["create:9001", "edit:9001"]


def test_place_a_crlf_description_is_stable_across_insert_and_replace(store):
    """NFR — one write, then unchanged: the block keeps the body's line endings."""
    gh = FakePulls("## The short version\r\n\r\nText.\r\n\r\n## Guided tour\r\n")
    assert refresh(gh, store, ITEM, PR).where == "description"
    assert "\n" not in gh.body.replace("\r\n", "")
    assert refresh(gh, store, ITEM, PR).where == "unchanged"
    store.add(ITEM, PR, "amy")
    assert refresh(gh, store, ITEM, PR).where == "description"
    assert "\n" not in gh.body.replace("\r\n", "")
    assert refresh(gh, store, ITEM, PR).where == "unchanged"
    assert gh.writes == ["description", "description"]


def test_place_does_not_read_a_fenced_line_as_a_heading():
    """A `# comment` in a code block under the short version is not the next section."""
    body = (
        "## The short version\n\nRun:\n\n```sh\n# build first\nmake\n```\n\n"
        "~~~\n## not a heading either\n~~~\n\n## Guided tour\n\n1. a\n"
    )
    placed = place(body, BLOCK)
    assert placed is not None
    assert placed.index("~~~\n\n" + BANNER_START) < placed.index("## Guided tour")
    assert "```sh\n# build first\nmake\n```" in placed  # the fence is intact
    # a fence line with text after it does not close the block
    tricky = "## The short version\n\n```\n``` notclose\n# still code\n```\n\n## Tour\n"
    placed = place(tricky, BLOCK)
    assert placed is not None
    assert (
        placed.index("# still code")
        < placed.index(BANNER_START)
        < placed.index("## Tour")
    )
    # a longer fence is not closed by a shorter one
    longer = "## The short version\n\n````\n```\n# code\n````\n\n## Tour\n"
    placed = place(longer, BLOCK)
    assert placed is not None and placed.index("# code") < placed.index(BANNER_START)
    # and a short-version heading that only appears inside a fence is not one
    fenced = "```\n## The short version\n```\n\ntext\n"
    assert place(fenced, BLOCK) == f"{BLOCK}\n\n{fenced}"
