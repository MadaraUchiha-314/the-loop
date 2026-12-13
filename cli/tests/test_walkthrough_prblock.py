"""The walkthrough block in a pull request description (issue-568 T11; R4.3, R7.3, R7.5).

First the block and where it goes (pure). Then the core operation that writes
it, over the fake GitHub client. The verb is in test_walkthrough_link.py.
"""

import pytest

from ghfakes import FakeGitHubClient, http_error
from the_loop.core import github_ops, sessions as core_sessions
from the_loop.sessions.registry import Session, SessionRegistry
from the_loop.state import layout_from_config
from the_loop.walkthrough import prblock
from the_loop.workitem import WorkItemRef

REF = "github:octo/repo#5"
PR = "github:octo/repo#12"
PAGE = "docs/specs/issue-5/walkthrough/walkthrough.html"
URL = "https://claude.ai/artifact/AbC123"


def block(card="Adds a cart total.", url=URL, effort=None):
    return prblock.render(number=12, page=PAGE, url=url, card=card, effort=effort)


# -- the block ------------------------------------------------------------------


def test_the_block_is_pinned():
    assert block(effort={"score": 2, "reason": "One small module."}) == (
        "<!-- the-loop:code-walkthrough -->\n"
        "> **Code walkthrough:** [open the walkthrough](https://claude.ai/artifact/AbC123)\n"
        ">\n"
        "> Adds a cart total.\n"
        ">\n"
        "> **Review effort:** 2 of 5. One small module.\n"
        ">\n"
        "> The page is committed at"
        " `docs/specs/issue-5/walkthrough/walkthrough.html`. To open it from the"
        " branch: `gh pr checkout 12`, then open that file in a browser.\n"
        "<!-- /the-loop:code-walkthrough -->"
    )


def test_without_an_artifact_the_block_names_the_committed_page_only():
    text = block(url="")
    assert "claude.ai" not in text and "](" not in text
    assert "> **Code walkthrough**\n" in text and PAGE in text


def test_without_a_card_or_a_score_those_lines_are_left_out():
    text = block(card="", effort=None)
    assert "Review effort" not in text and text.count("\n>\n") == 1


@pytest.mark.parametrize(
    "card, kept",
    [
        ("ping @octocat now", "ping @​octocat now"),
        ("a <!-- the-loop:code-walkthrough --> b", "a  b"),
        ("line one\n\n# heading\n- item", "line one # heading - item"),
        ("x" * 900, "x" * 599 + "…"),
        # Removing a marker must not leave the pieces of a new one.
        (
            "a <!<!---- /the-loop:code-walkthrough ---->--> b",
            "a  /the-loop:code-walkthrough -- b",
        ),
        ("open <!<!---- and the rest", "open  and the rest"),
    ],
)
def test_abuse_the_card_cannot_mention_break_out_or_grow(card, kept):
    text = block(card=card)
    assert f"> {kept}\n" in text
    assert text.count(prblock.START) == 1 and text.count(prblock.END) == 1


@pytest.mark.parametrize(
    "url",
    [
        "http://claude.ai/artifact/x",
        "https://user:pw@claude.ai/x",
        "https://claude.ai/x?token=1",
        "https://claude.ai/x) [y](https://evil.example",
        "javascript:alert(1)",
        "https://" + "a" * 400,
        "",
    ],
)
def test_abuse_a_link_that_is_not_a_plain_https_address_is_refused(url):
    with pytest.raises(ValueError):
        prblock.clean_url(url)


def test_a_plain_https_address_is_kept():
    assert prblock.clean_url(f"  {URL}\n") == URL


# -- where it goes ---------------------------------------------------------------


def test_the_block_goes_to_the_top_and_nothing_else_changes():
    body = "## The short version\n\nWords.\n"
    placed = prblock.place(body, block())
    assert placed == block() + "\n\n" + body


def test_an_empty_description_becomes_the_block():
    assert prblock.place("", block()) == block() + "\n"


def test_a_second_write_replaces_the_block_in_place():
    body = "Intro.\n\n" + block() + "\n\nRest.\n"
    again = block(card="New words.")
    assert prblock.place(body, again) == "Intro.\n\n" + again + "\n\nRest.\n"
    assert prblock.place(body, block()) == body


def test_the_block_takes_the_descriptions_line_endings():
    placed = prblock.place("a\r\nb\r\n", block())
    assert placed is not None and "\n" not in placed.replace("\r\n", "")


@pytest.mark.parametrize(
    "body",
    [
        prblock.START + "\nx",
        "x\n" + prblock.END,
        prblock.END + "\n" + prblock.START,
        block() + "\n" + block(),
    ],
)
def test_markers_that_are_not_one_pair_are_not_ours_to_edit(body):
    assert prblock.place(body, block()) is None


def test_only_the_block_changing_is_the_loops_own_edit():
    before = "Words.\n"
    after = prblock.place(before, block())
    assert after is not None
    assert prblock.only_block_changed(before, after)
    assert prblock.only_block_changed(after, prblock.place(after, block(card="b")))
    assert not prblock.only_block_changed(after, after)
    assert not prblock.only_block_changed(before, after + "A person's words.\n")
    assert not prblock.only_block_changed(None, after)
    assert not prblock.only_block_changed(before, prblock.START + " broken")


# -- the core operation ------------------------------------------------------------


def _config(tmp_path):
    return {"state": {"root": str(tmp_path / ".the-loop")}}


def _register_pr(tmp_path):
    SessionRegistry(layout_from_config(_config(tmp_path)).local_dir).register(
        Session(
            work_item=WorkItemRef.parse(REF),
            harness="claude",
            harness_session_id="s",
            cwd=str(tmp_path),
        )
    )
    assert core_sessions.link_pull_request(REF, PR, config=_config(tmp_path))["linked"]


def _pull(fake, body="Words.\n"):
    fake.pulls[("octo", "repo", 12)] = {"number": 12, "state": "open", "body": body}


def _words(result):
    return " ".join(m["text"] for m in result["messages"])


def test_the_block_is_written_to_a_registered_work_items_pull_request(tmp_path):
    _register_pr(tmp_path)
    fake = FakeGitHubClient()
    _pull(fake)
    result = github_ops.set_walkthrough_block(
        "12", REF, block(), _config(tmp_path), client=fake
    )
    assert result["exitCode"] == 0 and result["changed"] is True
    assert result["pullRequest"] == PR
    assert fake.pulls[("octo", "repo", 12)]["body"] == block() + "\n\nWords.\n"


def test_the_same_block_twice_writes_once(tmp_path):
    _register_pr(tmp_path)
    fake = FakeGitHubClient()
    _pull(fake)
    github_ops.set_walkthrough_block("12", REF, block(), _config(tmp_path), client=fake)
    result = github_ops.set_walkthrough_block(
        "12", REF, block(), _config(tmp_path), client=fake
    )
    assert result["exitCode"] == 0 and result["changed"] is False
    assert fake.calls_to.count("update_pull_body") == 1


def test_abuse_an_unowned_pull_request_is_not_read_or_written(tmp_path):
    fake = FakeGitHubClient()
    _pull(fake)
    result = github_ops.set_walkthrough_block(
        PR, "", block(), _config(tmp_path), client=fake
    )
    assert result["exitCode"] == 1 and fake.calls_to == []
    assert fake.pulls[("octo", "repo", 12)]["body"] == "Words.\n"


@pytest.mark.parametrize(
    "text",
    [
        "no markers at all",
        "{start}\nx",
        "{start}\na\n{end}\ntrailing words",
        "leading words\n{start}\na\n{end}",
        "{start}\na\n{end}\n{start}\nb\n{end}",
        "{start}\n" + "x" * 9000 + "\n{end}",
    ],
)
def test_abuse_text_that_is_not_exactly_one_block_is_refused(tmp_path, text):
    _register_pr(tmp_path)
    fake = FakeGitHubClient()
    _pull(fake)
    text = text.format(start=prblock.START, end=prblock.END)
    with pytest.raises(ValueError):
        github_ops.set_walkthrough_block(
            "12", REF, text, _config(tmp_path), client=fake
        )
    assert fake.calls_to == []


def test_a_description_with_broken_markers_is_left_alone(tmp_path):
    _register_pr(tmp_path)
    fake = FakeGitHubClient()
    _pull(fake, body=prblock.START + "\nsomebody's words\n")
    result = github_ops.set_walkthrough_block(
        "12", REF, block(), _config(tmp_path), client=fake
    )
    assert result["exitCode"] == 1 and result["changed"] is False
    assert "update_pull_body" not in fake.calls_to
    assert "the-loop comment" in _words(result)


@pytest.mark.parametrize("method", ["get_pull", "update_pull_body"])
def test_a_refusal_by_github_is_exit_1(tmp_path, method):
    _register_pr(tmp_path)
    fake = FakeGitHubClient(
        fail_on={method: http_error(403, "Resource not accessible")}
    )
    _pull(fake)
    result = github_ops.set_walkthrough_block(
        "12", REF, block(), _config(tmp_path), client=fake
    )
    assert result["exitCode"] == 1 and result["changed"] is False
    assert "403" in _words(result)
