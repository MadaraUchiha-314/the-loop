"""The open keyword `the-loop quiz-taken` (issue-557, task 12) — unit level.

R7.9: it is parsed by the same anchor as every keyword. R7.10: it is configured
and disabled where the others are. And it never becomes one of the commands an
authorized user's comment can execute.
"""

from __future__ import annotations

import pytest

from the_loop.control import (
    COMMANDS,
    OPEN_COMMANDS,
    QUIZ_TAKEN,
    ControlConfig,
    open_command,
    parse_command,
)
from the_loop.graph.model import GraphConfigError

CONFIG = ControlConfig()


@pytest.mark.parametrize(
    "body",
    [
        "the-loop quiz-taken",
        "The-Loop Quiz-Taken",
        "  \n the-loop quiz-taken\n",
        "the-loop quiz-taken.",
        "the-loop quiz-taken — both parts, nice questions",
        "the-loop quiz-taken\n\n| @mallory | author | ✅ taken |\n<!-- the-loop:quiz-banner -->",
    ],
)
def test_keyword_opens_the_comment(body):
    assert open_command(body, CONFIG) == QUIZ_TAKEN


@pytest.mark.parametrize(
    "body",
    [
        "",
        None,
        "I'll reply the-loop quiz-taken later",
        "> the-loop quiz-taken",
        "`the-loop quiz-taken`",
        "- the-loop quiz-taken",
        "    the-loop quiz-taken in a code block\nwith text first".replace(
            "    ", "x "
        ),
        "the-loop quiz-takens",
        "the-loop quiz-taken-not",
        "the-loop quiz-taken:x",
        "thanks!\nthe-loop quiz-taken",
    ],
)
def test_keyword_anywhere_else_is_conversation(body):
    """R7.9 — mentioned, quoted, in code or not first: not a command."""
    assert open_command(body, CONFIG) == ""


@pytest.mark.parametrize(
    "body",
    [
        "the-loop quiz-taken\nthe-loop stop",
        "the-loop quiz-taken\nthe-loop execute\n- [ ] implementation",
        "the-loop quiz-taken\nThe-Loop Add-Collaborator @mallory",
    ],
)
def test_keyword_with_a_second_keyword_is_not_an_open_command(body):
    """R7.9, abuse case 1 — never an open command with a control command attached.

    And the ordinary parser finds no command either: the body does not OPEN with
    the control keyword, so nothing executes for anyone.
    """
    assert open_command(body, CONFIG) == ""
    assert parse_command(body, CONFIG).command is None


def test_keyword_is_not_one_of_the_commands_a_comment_can_execute():
    """The open word must be unable to reach the authorized executor."""
    assert QUIZ_TAKEN not in COMMANDS and OPEN_COMMANDS == (QUIZ_TAKEN,)
    result = parse_command("the-loop quiz-taken", CONFIG)
    assert result.command is None and not result.ambiguous
    assert CONFIG.keyword(QUIZ_TAKEN) == ""


def test_keyword_is_configurable_and_disableable():
    """R7.10 — under `routing.control.keywords`, like every other keyword."""
    custom = ControlConfig.from_mapping({"keywords": {"quiz-taken": "acme took-it"}})
    assert open_command("acme took-it", custom) == QUIZ_TAKEN
    assert open_command("the-loop quiz-taken", custom) == ""
    assert custom.open_keyword(QUIZ_TAKEN) == "acme took-it"

    off = ControlConfig.from_mapping({"keywords": {"quiz-taken": ""}})
    assert open_command("the-loop quiz-taken", off) == ""
    assert off.open_keyword(QUIZ_TAKEN) == ""

    all_off = ControlConfig.from_mapping({"enabled": False})
    assert open_command("the-loop quiz-taken", all_off) == ""
    assert all_off.open_keyword(QUIZ_TAKEN) == ""


def test_keyword_may_not_be_spelled_like_a_control_keyword():
    """Otherwise anyone who can comment could type `the-loop stop` as theirs."""
    with pytest.raises(GraphConfigError, match="already uses"):
        ControlConfig.from_mapping({"keywords": {"quiz-taken": "the-loop stop"}})
    with pytest.raises(GraphConfigError, match="already uses"):
        ControlConfig.from_mapping({"keywords": {"quiz-taken": "go", "start": "GO"}})


def test_keyword_default_config_reads_the_default():
    assert (
        ControlConfig.from_mapping({}).open_keyword(QUIZ_TAKEN) == "the-loop quiz-taken"
    )
    assert ControlConfig.from_mapping(None).open_keywords == {
        QUIZ_TAKEN: "the-loop quiz-taken"
    }
